"""works.py: identity merge, freshness skip, projection, embeddings."""

from datetime import UTC, datetime, timedelta

import pytest
from bibliocanon.model import EntityKind
from bibliocanon.record import WorkFacts
from sqlalchemy import select

from journal_browser.models import MapperProject, MapperProjectPaper, MapperWork
from journal_browser.services.mapper import requestlog, works

from .helpers import FakeCanon, fused_work, make_canon_factory, oa_work


@pytest.fixture(autouse=True)
def _clean_log():
    requestlog.reset()
    yield
    requestlog.reset()


async def test_lookup_merges_two_ids_to_one_row(db, monkeypatch) -> None:
    """Same paper via DOI and OpenAlex id: canon returns one fused work;
    exactly one mapper_works row exists and both ids point at it."""
    fake = FakeCanon([fused_work()])
    monkeypatch.setattr(works, "make_canon", make_canon_factory(fake))
    monkeypatch.setattr(works.mapper_clients, "openalex", _no_client)
    out = await works.lookup(db, ["10.1234/mapper-test", "W1234567890"], tier="light")
    assert len(out) == 2
    assert out["10.1234/mapper-test"] == out["W1234567890"]
    rows = (await db.execute(select(MapperWork))).scalars().all()
    assert len(rows) == 1
    row = rows[0]
    assert row.doi == "10.1234/mapper-test"
    assert row.openalex_id == "W1234567890"
    assert row.title == "A mapper test work"
    assert row.year == 2023
    assert row.cited_by.get("openalex") == 42
    assert "openalex" in row.sources
    assert row.referenced_openalex_ids == ["W999000001"]
    assert row.per_source["openalex"]["abstract"] is True
    assert row.per_source["openalex"]["cited_by"] == 42
    assert fake.asked  # the canon was actually consulted


async def test_preexisting_rows_merge_into_one(db, monkeypatch) -> None:
    """Rows holding doi and openalex id separately collapse into the
    oldest row; project papers re-point to it."""
    db.add(MapperProject(id="p-merge", name="M"))
    stale = datetime.now(UTC) - timedelta(days=60)
    row_a = MapperWork(
        canonical_id="c-a",
        doi="10.1234/mapper-test",
        title="old a",
        tier="light",
        fetched_at=stale,
    )
    row_b = MapperWork(
        canonical_id="c-b",
        openalex_id="W1234567890",
        title="old b",
        tier="light",
        fetched_at=stale,
    )
    db.add_all([row_a, row_b])
    await db.flush()
    paper = MapperProjectPaper(project_id="p-merge", work_id=row_b.id, state="core", round=1)
    db.add(paper)
    await db.commit()
    keep_id = sorted([row_a.id, row_b.id])[0]

    fake = FakeCanon([fused_work()])
    monkeypatch.setattr(works, "make_canon", make_canon_factory(fake))
    monkeypatch.setattr(works.mapper_clients, "openalex", _no_client)
    out = await works.lookup(db, ["10.1234/mapper-test", "W1234567890"], tier="light")

    rows = (await db.execute(select(MapperWork))).scalars().all()
    assert [r.id for r in rows] == [keep_id]
    assert out["10.1234/mapper-test"] == keep_id
    assert out["W1234567890"] == keep_id
    paper = await db.get(MapperProjectPaper, ("p-merge", keep_id))
    assert paper is not None and paper.state == "core"


async def test_fresh_light_row_skips_refetch(db, monkeypatch) -> None:
    row = MapperWork(
        canonical_id="c-fresh",
        openalex_id="W1234567890",
        title="fresh",
        tier="light",
        fetched_at=datetime.now(UTC),
    )
    db.add(row)
    await db.commit()
    fake = FakeCanon([])
    monkeypatch.setattr(works, "make_canon", make_canon_factory(fake))
    out = await works.lookup(db, ["W1234567890"], tier="light")
    assert out == {"W1234567890": row.id}
    assert fake.asked == []  # fresh: no ask


async def test_light_row_still_refetched_for_full_tier(db, monkeypatch) -> None:
    row = MapperWork(
        canonical_id="c-t",
        openalex_id="W1234567890",
        title="light only",
        tier="light",
        fetched_at=datetime.now(UTC),
    )
    db.add(row)
    await db.commit()
    fake = FakeCanon([fused_work()])
    monkeypatch.setattr(works, "make_canon", make_canon_factory(fake))
    monkeypatch.setattr(works.mapper_clients, "openalex", _no_client)
    await works.lookup(db, ["W1234567890"], tier="full")
    assert fake.asked  # light does not cover full


async def test_lookup_tolerates_failed_resolutions(db, monkeypatch) -> None:
    fake = FakeCanon([])  # every id comes back with failures, no entity
    monkeypatch.setattr(works, "make_canon", make_canon_factory(fake))
    monkeypatch.setattr(works.mapper_clients, "openalex", _no_client)
    out = await works.lookup(db, ["10.1234/unknown-work"], tier="light")
    assert out == {}


async def test_lookup_skips_unparseable_ids(db, monkeypatch) -> None:
    fake = FakeCanon([fused_work()])
    monkeypatch.setattr(works, "make_canon", make_canon_factory(fake))
    monkeypatch.setattr(works.mapper_clients, "openalex", _no_client)
    out = await works.lookup(db, ["not an id at all", "W1234567890"], tier="light")
    assert set(out) == {"W1234567890"}


async def test_upsert_openalex_projects_search_results(db) -> None:
    out = await works.upsert_openalex(db, [oa_work(), oa_work(id="W222", doi="10.2345/other")])
    assert set(out) == {"W1234567890", "W222"}
    rows = (await db.execute(select(MapperWork))).scalars().all()
    assert len(rows) == 2
    stored = works.canon_store()
    records = stored.records_by_keys(
        [
            (
                "openalex",
                EntityKind.WORK,
                "W1234567890",
            )
        ]
    )
    assert records
    facts = records[0].facts
    assert isinstance(facts, WorkFacts)
    assert facts.title == "A mapper test work"


async def test_ensure_embeddings_hashes_and_stores(db, monkeypatch) -> None:
    row = MapperWork(canonical_id="c-e", title="t", abstract="a", tier="light")
    db.add(row)
    await db.commit()

    async def fake_embed(texts):
        return [[0.5] * 384 for _ in texts]

    monkeypatch.setattr(works, "embed_texts", fake_embed)
    await works.ensure_embeddings(db, [row.id])
    await db.refresh(row)
    assert row.embedding is not None
    assert len(row.embedding) == 384
    assert row.embedding_text_hash
    second = works._text_hash(works._passage_of(row))
    assert row.embedding_text_hash == second
    # Unchanged text: no re-embed.
    calls = []

    async def counting_embed(texts):
        calls.append(texts)
        return [[0.5] * 384 for _ in texts]

    monkeypatch.setattr(works, "embed_texts", counting_embed)
    await works.ensure_embeddings(db, [row.id])
    assert calls == []


def test_tier_sources_europepmc_setting() -> None:
    assert works.tier_sources("light") == ["openalex"]
    assert works.tier_sources("full") == ["openalex", "crossref", "openaire", "datacite"]
    assert works.tier_sources("full", {"europepmc": True})[-1] == "europepmc"
    assert works.tier_sources("light", {"europepmc": True}) == ["openalex"]


async def _no_client(*_a, **_k):  # pragma: no cover - seam stub
    return None
