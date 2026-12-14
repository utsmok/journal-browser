"""Tests for harvest.preprints arXiv/bioRxiv filtering, sentinel rows, and retries."""

from types import SimpleNamespace

import bibliofabric.arxiv as bf_arxiv
import bibliofabric.rxiv as bf_rxiv
from bibliofabric.exceptions import NotFoundError, RateLimitError
from pydantic import BaseModel
from sqlalchemy import select

from conftest import requires_db
from journal_browser.harvest.preprints import (
    ARXIV,
    RXIV,
    _arxiv_pass,
    _rxiv_pass,
    _ti_query,
    _works_for_arxiv,
)
from journal_browser.models import HarvestRun, Work, WorkIdentity


class _ArxivEntry(BaseModel):
    arxiv_id: str
    title: str
    doi: str | None = None


class _RxivLink(BaseModel):
    published_doi: str | None = None
    published_journal: str | None = None


def test_ti_query_normalizes_whitespace_and_quotes():
    assert _ti_query('  A "Quoted"\n  Title\tHere ') == 'ti:"A Quoted Title Here"'
    assert _ti_query("Singleword") == "ti:Singleword"
    assert _ti_query('   ""  \n\t ') is None
    assert _ti_query(None) is None


@requires_db
async def test_works_for_arxiv_respects_data_window_start_and_blank_title(db, institution_factory):
    inst = await institution_factory(code="ut", data_window_start=2020)
    run = HarvestRun(
        source="pure",
        entity_type="works",
        status="completed",
        institution_id=inst.id,
        config_fingerprint="test",
    )
    db.add(run)
    await db.flush()
    db.add_all(
        [
            Work(
                institution_id=inst.id,
                pure_uuid="w-old",
                title="Older paper",
                norm_title="older paper",
                year=2018,
                work_type="article",
                first_seen_run=run.id,
                last_seen_run=run.id,
            ),
            Work(
                institution_id=inst.id,
                pure_uuid="w-blank",
                title="   ",
                norm_title="",
                year=2024,
                work_type="article",
                first_seen_run=run.id,
                last_seen_run=run.id,
            ),
            Work(
                institution_id=inst.id,
                pure_uuid="w-in",
                title="Recent paper",
                norm_title="recent paper",
                year=2024,
                work_type="article",
                first_seen_run=run.id,
                last_seen_run=run.id,
            ),
        ]
    )
    await db.commit()
    rows = list((await db.execute(_works_for_arxiv(db, inst.id, None))).scalars().all())
    assert [w.pure_uuid for w in rows] == ["w-in"]


@requires_db
async def test_arxiv_pass_marks_not_found_and_duplicate_sentinels(
    db, institution_factory, monkeypatch
):
    inst = await institution_factory(code="ut", data_window_start=2020)
    run = HarvestRun(
        source="pure",
        entity_type="works",
        status="completed",
        institution_id=inst.id,
        config_fingerprint="test",
    )
    db.add(run)
    await db.flush()
    db.add_all(
        [
            Work(
                institution_id=inst.id,
                pure_uuid="w-404",
                title="Missing from arXiv",
                norm_title="missing from arxiv",
                year=2024,
                work_type="preprint",
                first_seen_run=run.id,
                last_seen_run=run.id,
            ),
            Work(
                institution_id=inst.id,
                pure_uuid="w-dup-1",
                title="Shared Quantum Sensing Paper",
                norm_title="shared quantum sensing paper",
                year=2024,
                work_type="preprint",
                first_seen_run=run.id,
                last_seen_run=run.id,
            ),
            Work(
                institution_id=inst.id,
                pure_uuid="w-dup-2",
                title="Shared Quantum Sensing Paper",
                norm_title="shared quantum sensing paper",
                year=2024,
                work_type="preprint",
                first_seen_run=run.id,
                last_seen_run=run.id,
            ),
        ]
    )
    await db.commit()

    class _FakeArxivClient:
        def __init__(self, **_kwargs):
            self.query = SimpleNamespace(search=self._search)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def _search(self, *, query: str, page_size: int):
            if "Missing" in query:
                raise NotFoundError("not found")
            return [_ArxivEntry(arxiv_id="2401.00001", title="Shared Quantum Sensing Paper")]

    monkeypatch.setattr(bf_arxiv, "ArxivClient", _FakeArxivClient)
    stats = await _arxiv_pass(db, inst.id, None)
    assert stats["search_misses"] == 1
    assert stats["matched"] == 1
    assert stats["already_linked"] == 1

    identities = {
        row.work_id: row
        for row in (
            await db.execute(
                select(WorkIdentity).where(
                    WorkIdentity.institution_id == inst.id, WorkIdentity.source == ARXIV
                )
            )
        ).scalars()
    }
    assert identities["w-404"].status == "missing"
    assert identities["w-404"].source_pk == "none:w-404"
    # Second duplicate must also be stamped missing so subsequent runs skip it.
    assert {identities["w-dup-1"].status, identities["w-dup-2"].status} == {
        "candidate",
        "missing",
    }
    remaining = list((await db.execute(_works_for_arxiv(db, inst.id, None))).scalars().all())
    assert remaining == []


@requires_db
async def test_arxiv_pass_stops_cleanly_on_persistent_rate_limit(
    db, institution_factory, monkeypatch
):
    inst = await institution_factory(code="ut", data_window_start=2020)
    run = HarvestRun(
        source="pure",
        entity_type="works",
        status="completed",
        institution_id=inst.id,
        config_fingerprint="test",
    )
    db.add(run)
    await db.flush()
    db.add(
        Work(
            institution_id=inst.id,
            pure_uuid="w-rl",
            title="Rate Limited Title",
            norm_title="rate limited title",
            year=2024,
            work_type="article",
            first_seen_run=run.id,
            last_seen_run=run.id,
        )
    )
    await db.commit()

    async def _always_rate_limit(_call, *, stats, what):
        raise RateLimitError("429", retry_after=1.0)

    class _FakeArxivClient:
        def __init__(self, **_kwargs):
            self.query = SimpleNamespace(search=None)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

    monkeypatch.setattr(bf_arxiv, "ArxivClient", _FakeArxivClient)
    monkeypatch.setattr("journal_browser.harvest.preprints._retry_rate_limited", _always_rate_limit)
    stats = await _arxiv_pass(db, inst.id, None)
    assert stats["rate_limited_stop"] == 1


@requires_db
async def test_rxiv_pass_confirms_and_commits_chunks(db, institution_factory, monkeypatch):
    inst = await institution_factory(code="ut", data_window_start=2020)
    run = HarvestRun(
        source="pure",
        entity_type="works",
        status="completed",
        institution_id=inst.id,
        config_fingerprint="test",
    )
    db.add(run)
    await db.flush()
    for idx in range(26):
        db.add(
            Work(
                institution_id=inst.id,
                pure_uuid=f"w-rx-{idx}",
                doi_normalized=f"10.1101/2024.01.01.{idx:04d}",
                title=f"Rxiv paper {idx}",
                norm_title=f"rxiv paper {idx}",
                year=2024,
                work_type="preprint",
                first_seen_run=run.id,
                last_seen_run=run.id,
            )
        )
    await db.commit()

    class _FakeRxivClient:
        def __init__(self):
            self.published = SimpleNamespace(by_doi=self._by_doi)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def _by_doi(self, doi: str, server: str = "biorxiv"):
            return [_RxivLink(published_doi="10.1000/pub", published_journal="Nature")]

    monkeypatch.setattr(bf_rxiv, "RxivClient", _FakeRxivClient)
    stats = await _rxiv_pass(db, inst.id, None)
    assert stats["confirmed"] == 26
    count = len(
        (
            await db.execute(
                select(WorkIdentity).where(
                    WorkIdentity.institution_id == inst.id, WorkIdentity.source == RXIV
                )
            )
        )
        .scalars()
        .all()
    )
    assert count == 26
