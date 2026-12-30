"""The semantic search's in-memory corpus (services/search/semantic_index.py):
what it loads, how it ranks, and how it follows the harvest epoch."""

from datetime import UTC, datetime, timedelta

import numpy as np
import pytest
from sqlalchemy import select

from conftest import journal_factory, requires_db
from journal_browser.models import CacheEpoch, Journal, JournalFlags
from journal_browser.services.search import semantic_index
from journal_browser.services.search.query import base_query

DIM = 384


def _vec(i: int) -> list[float]:
    """Unit basis vector: distance 0 to itself, 1 (orthogonal) to the others."""
    return [1.0 if j == i else 0.0 for j in range(DIM)]


def _corpus() -> semantic_index.Corpus:
    """Five publications: two journals with the same vector, one near
    them, one orthogonal and one without a vector (a zero embedding). The
    first and the fourth are not journals."""
    near = [0.5**0.5 if j in (0, 1) else 0.0 for j in range(DIM)]
    vectors = np.array([_vec(0), _vec(0), near, _vec(2), [0.0] * DIM], dtype=np.float32)
    journals = np.array([False, True, True, False, True])
    has_works = np.array([True, False, True, True, True])
    deal_covered = np.array([False, True, False, True, True])
    diamond = np.array([False, False, True, False, True])
    return semantic_index.Corpus(
        np.array([s.encode() for s in "abcde"]),
        vectors,
        journals,
        has_works,
        deal_covered,
        diamond,
    )


def test_rank_orders_by_distance_then_issn_and_stops_at_the_cap():
    corpus = _corpus()
    issns, distances = corpus.rank(_vec(0), 0.32, 10)
    # Equal distances fall back to issn_l; the orthogonal journal and the
    # zero embedding sit at distance 1 and stay out.
    assert issns == ["a", "b", "c"]
    assert distances == pytest.approx([0.0, 0.0, 1 - 0.5**0.5])
    assert corpus.rank(_vec(0), 0.32, 2)[0] == ["a", "b"]


def test_rank_ignores_the_query_magnitude_and_rejects_a_zero_query():
    corpus = _corpus()
    scaled = [5.0 * v for v in _vec(0)]
    assert corpus.rank(scaled, 0.32, 10) == corpus.rank(_vec(0), 0.32, 10)
    assert corpus.rank([0.0] * DIM, 0.32, 10) == ([], [])


def test_rank_drops_other_publication_types_before_the_cap():
    """The recommender's pool is the nearest journals: a conference
    proceedings nearer than a journal does not use up a place."""
    corpus = _corpus()
    assert corpus.rank(_vec(0), 0.32, 2)[0] == ["a", "b"]
    assert corpus.rank(_vec(0), 0.32, 2, journals_only=True)[0] == ["b", "c"]


def test_rank_cuts_filters_excludes_and_breaks_ties():
    """rank_cuts scores all named cuts from one matvec, excludes zero-norm
    rows and exclude_issns, and breaks ties by (distance ASC, issn_l ASC)."""
    corpus = _corpus()
    ranked = corpus.rank_cuts(
        _vec(0),
        {
            "all": ("all", 10),
            "institution": ("institution", 10),
            "deals": ("deals", 10),
            "diamond": ("diamond", 10),
            "diamond_or_deals": ("diamond_or_deals", 10),
        },
    )
    # Row 'e' is a zero-norm vector and is excluded from every cut even though
    # all three boolean masks are True on it.
    assert [issn for issn, _ in ranked["all"]] == ["a", "b", "c", "d"]
    assert [issn for issn, _ in ranked["institution"]] == ["a", "c", "d"]
    assert [issn for issn, _ in ranked["deals"]] == ["b", "d"]
    assert [issn for issn, _ in ranked["diamond"]] == ["c"]
    assert [issn for issn, _ in ranked["diamond_or_deals"]] == ["b", "c", "d"]
    assert [dist for _, dist in ranked["all"]] == pytest.approx([0.0, 0.0, 1 - 0.5**0.5, 1.0])

    # exclude_issns removes specified ISSNs before limits apply.
    excluded = corpus.rank_cuts(
        _vec(0),
        {"all": ("all", 2), "deals": ("deals", 5)},
        exclude_issns=("a", "b"),
    )
    assert [issn for issn, _ in excluded["all"]] == ["c", "d"]
    assert [issn for issn, _ in excluded["deals"]] == ["d"]

    # Zero query vector returns empty lists for every cut.
    assert corpus.rank_cuts([0.0] * DIM, {"all": ("all", 5), "deals": ("deals", 5)}) == {
        "all": [],
        "deals": [],
    }


def test_rank_cuts_excludes_space_padded_s12_issns():
    """COPY BINARY pads ISSN-Ls to S12 with trailing spaces; exclude_issns
    must match them cleanly."""
    vectors = np.array([_vec(0), _vec(0), _vec(1)], dtype=np.float32)
    corpus = semantic_index.Corpus(
        np.array([b"1111-1111   ", b"2222-2222   ", b"3333-3333   "], dtype="S12"),
        vectors,
        np.array([True, True, True]),
        np.array([True, True, False]),
        np.array([True, False, True]),
        np.array([False, True, False]),
    )
    ranked = corpus.rank_cuts(
        _vec(0),
        {"all": ("all", 5), "institution": ("institution", 5)},
        exclude_issns=("1111-1111",),
    )
    assert [issn for issn, _ in ranked["all"]] == ["2222-2222", "3333-3333"]
    assert [issn for issn, _ in ranked["institution"]] == ["2222-2222"]


def test_save_and_load_file_round_trips_boolean_masks_and_rejects_old_schema(tmp_path):
    """_save_file/_load_file persist has_works, deal_covered, and diamond;
    an older .npy file lacking those fields misses cleanly."""
    corpus = _corpus()
    path = tmp_path / "corpus.npy"
    semantic_index._save_file(path, corpus)
    loaded = semantic_index._load_file(path)
    assert loaded is not None
    assert loaded.issns.tolist() == corpus.issns.tolist()
    assert np.array_equal(loaded.rows, corpus.rows)
    assert np.array_equal(loaded.journals, corpus.journals)
    assert np.array_equal(loaded.has_works, corpus.has_works)
    assert np.array_equal(loaded.deal_covered, corpus.deal_covered)
    assert np.array_equal(loaded.diamond, corpus.diamond)

    # Pre-mask .npy schema with matching vector dimension must be rejected.
    legacy = np.zeros(2, dtype=[("issn", "S12"), ("journal", "?"), ("vector", "<f4", (DIM,))])
    legacy_path = tmp_path / "legacy.npy"
    np.save(legacy_path, legacy)
    assert semantic_index._load_file(legacy_path) is None


@requires_db
async def test_corpus_is_the_scope_with_embeddings(db, institution_factory):
    """The corpus holds the journals base_query passes for the institution
    that have an embedding: not the journal without flags, the one without
    a vector, or another institution's. A conference proceedings in the
    scope is in the corpus too, flagged as not a journal."""
    inst = await institution_factory(code="ut")
    other = await institution_factory(code="other")
    in_scope = {"aaaa-0001": _vec(0), "aaaa-0002": _vec(1), "aaaa-0004": _vec(3)}
    # aaaa-0003 is in the scope without a vector, bbbb-0001 has no flags
    # for the institution, cccc-0001 belongs to the other one.
    journals = {**in_scope, "aaaa-0003": None, "bbbb-0001": _vec(0), "cccc-0001": _vec(2)}
    for issn, vec in journals.items():
        kind = {"type": "conference"} if issn == "aaaa-0004" else {}
        db.add(journal_factory(issn, embedding=vec, **kind))
        if issn != "bbbb-0001":
            db.add(
                JournalFlags(
                    institution_id=other.id if issn == "cccc-0001" else inst.id,
                    issn_l=issn,
                    works_count=10,
                    works_window_plus=10,
                )
            )
    await db.commit()

    corpus = await semantic_index.get_corpus(db, institution_id=inst.id, active=True, vouched=True)
    scope = base_query(institution_id=inst.id, active=True, vouched=True).subquery()
    passing = set(await db.scalars(select(scope.c.issn_l)))
    embedded = set(
        await db.scalars(
            select(Journal.issn_l).where(
                Journal.embedding.is_not(None), Journal.issn_l.in_(passing)
            )
        )
    )
    assert embedded == set(in_scope)
    assert sorted(s.decode().rstrip() for s in corpus.issns) == sorted(in_scope)
    assert corpus.rows.shape == (len(in_scope), DIM)
    assert np.allclose(np.linalg.norm(corpus.rows, axis=1), 1.0)
    flags = dict(
        zip((s.decode().rstrip() for s in corpus.issns), corpus.journals.tolist(), strict=True)
    )
    assert flags == {"aaaa-0001": True, "aaaa-0002": True, "aaaa-0004": False}
    has_works = dict(
        zip((s.decode().rstrip() for s in corpus.issns), corpus.has_works.tolist(), strict=True)
    )
    assert has_works == {"aaaa-0001": True, "aaaa-0002": True, "aaaa-0004": True}
    assert not any(corpus.deal_covered.tolist())
    assert not any(corpus.diamond.tolist())


@requires_db
async def test_corpus_rebuilds_on_epoch_bump_and_serves_the_previous_meanwhile(
    db, institution_factory
):
    inst = await institution_factory(code="ut")
    db.add(journal_factory("aaaa-0001", embedding=_vec(0)))
    db.add(
        JournalFlags(
            institution_id=inst.id, issn_l="aaaa-0001", works_count=10, works_window_plus=10
        )
    )
    if await db.scalar(select(CacheEpoch.id).where(CacheEpoch.id == 1)) is None:
        db.add(CacheEpoch(id=1))
    await db.commit()

    async def current() -> semantic_index.Corpus:
        return await semantic_index.get_corpus(
            db, institution_id=inst.id, active=True, vouched=True
        )

    first = await current()
    # The epoch bump of a harvest wave: the previous corpus answers at
    # once while the new one builds.
    row = (await db.scalars(select(CacheEpoch))).one()
    row.bumped_at = datetime.now(UTC) + timedelta(seconds=1)
    await db.commit()
    assert await current() is first
    await semantic_index.settle()
    rebuilt = await current()
    assert rebuilt is not first


@requires_db
async def test_corpus_is_kept_in_a_file_and_loaded_after_a_reset(
    db, institution_factory, monkeypatch
):
    """The first build writes the corpus under landing_dir/cache/corpus,
    and the next start (a reset) loads it from there: Postgres is not
    asked for the embeddings again, and the loaded corpus ranks like the
    first."""
    inst = await institution_factory(code="ut")
    db.add(journal_factory("aaaa-0001", embedding=_vec(0)))
    db.add(journal_factory("aaaa-0002", embedding=_vec(1)))
    for issn in ("aaaa-0001", "aaaa-0002"):
        db.add(
            JournalFlags(institution_id=inst.id, issn_l=issn, works_count=10, works_window_plus=10)
        )
    await db.commit()
    copies = 0
    real_copy = semantic_index._copy

    async def counting_copy(session, *args):
        nonlocal copies
        copies += 1
        return await real_copy(session, *args)

    monkeypatch.setattr(semantic_index, "_copy", counting_copy)

    async def current() -> semantic_index.Corpus:
        return await semantic_index.get_corpus(
            db, institution_id=inst.id, active=True, vouched=True
        )

    first = await current()
    assert copies == 1
    directory = semantic_index._directory
    assert directory is not None and any(directory.glob("*.npy"))
    await semantic_index.reset()
    second = await current()
    assert copies == 1
    assert second is not first
    assert second.issns.tolist() == first.issns.tolist()
    assert np.array_equal(second.rows, first.rows)
    assert np.array_equal(second.has_works, first.has_works)
    assert np.array_equal(second.deal_covered, first.deal_covered)
    assert np.array_equal(second.diamond, first.diamond)
    assert second.rank(_vec(1), 0.5, 10)[0] == ["aaaa-0002"]


def test_kept_file_of_another_model_is_not_loaded(tmp_path):
    other_model = np.zeros(2, dtype=[("issn", "S12"), ("journal", "?"), ("vector", "<f4", (3,))])
    path = tmp_path / "other.npy"
    np.save(path, other_model)
    assert semantic_index._load_file(path) is None
    assert semantic_index._load_file(tmp_path / "missing.npy") is None


def test_parse_empty_payload_returns_empty_corpus():
    empty_binary = semantic_index.COPY_SIGNATURE + b"\x00" * 8 + semantic_index.COPY_TRAILER
    for payload in (b"", empty_binary):
        corpus = semantic_index._parse(payload)
        assert len(corpus.issns) == 0
        assert corpus.rank(_vec(0), 0.32, 10) == ([], [])


async def test_clear_kept_removes_files_before_directory_initialized(monkeypatch, tmp_path):
    from journal_browser.config import get_settings

    monkeypatch.setattr(get_settings(), "landing_dir", str(tmp_path))
    monkeypatch.setattr(semantic_index, "_directory", None)
    corpus_dir = tmp_path / "cache" / "corpus"
    corpus_dir.mkdir(parents=True)
    (corpus_dir / "1.11.abc.npy").write_bytes(b"x")
    (corpus_dir / "1.11.abc.npy.123.tmp").write_bytes(b"y")

    await semantic_index.clear_kept()
    assert list(corpus_dir.iterdir()) == []
