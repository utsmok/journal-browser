"""Cited-works harvest tests: the payload projection on trimmed fixture
payloads, and the five harvest steps against a fake OpenAlex client.
Everything asserts on rows read back from the database."""

import importlib.util
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import pytest
from bibliofabric.exceptions import NotFoundError
from bibliofabric.openalex import OpenAlexClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker

from conftest import journal_factory, requires_db
from journal_browser.config import get_settings
from journal_browser.harvest import cited_works
from journal_browser.ingest import content_hash
from journal_browser.models import (
    CitedReferenceFact,
    CitedWork,
    CitingWorkRef,
    Deal,
    DealInstitution,
    DealJournal,
    HarvestRun,
    Institution,
    Journal,
    SourceRecord,
    Work,
    WorkIdentity,
    WorkReference,
)
from journal_browser.models.cited import NO_PUBLISHER_ID

FIXTURES = Path(__file__).parent / "fixtures" / "cited_works"

# The job module (jobs/ is no package): its flag wiring is under test.
_job_spec = importlib.util.spec_from_file_location(
    "harvest_cited_works_job",
    Path(__file__).resolve().parents[1] / "jobs" / "harvest_cited_works.py",
)
assert _job_spec is not None and _job_spec.loader is not None
job_mod = importlib.util.module_from_spec(_job_spec)
_job_spec.loader.exec_module(job_mod)


def _fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


class _FakeWorks:
    """client.works stand-in with the real get() and batch_get() signatures.
    batch_get() answers, keyed by id, the ids of `listed` that have a
    payload, as the list endpoint answers the ids it knows; the rest look
    missing to a caller."""

    def __init__(
        self,
        payloads: dict[str, Any],
        errors: dict[str, Exception] | None = None,
        listed: set[str] | None = None,
    ) -> None:
        self.payloads = payloads
        self.errors = errors or {}
        self.listed = set(payloads) if listed is None else listed
        self.calls: list[str] = []
        self.batch_calls: list[list[str]] = []

    async def get(self, w_id: str, *, select: list[str] | None = None) -> Any:
        self.calls.append(w_id)
        if w_id in self.errors:
            raise self.errors[w_id]
        return self.payloads[w_id]

    async def batch_get(
        self,
        ids: list[str],
        *,
        field: str = "id",
        select=None,
        batch_size: int | None = None,
        concurrency: int | None = None,
        on_error: str = "raise",
        failures=None,
        params=None,
    ) -> dict[str, Any]:
        size = min(batch_size or 100, 100)
        chunks = [ids[i : i + size] for i in range(0, len(ids), size)]
        self.batch_calls.extend(chunks)
        return {i: self.payloads[i] for chunk in chunks for i in chunk if i in self.listed}


class _FakeClient:
    def __init__(
        self,
        payloads: dict[str, Any],
        errors: dict[str, Exception] | None = None,
        listed: set[str] | None = None,
    ) -> None:
        self.works = _FakeWorks(payloads, errors, listed)


# ── Projection (pure) ──────────────────────────────────────────────────


def test_cited_work_row_journal_article():
    row = cited_works.cited_work_row(_fixture("journal_article.json"))

    assert row["doi_normalized"] == "10.7717/peerj.4375"
    assert row["title"].startswith("The state of OA")
    assert row["work_type"] == "article"
    assert row["publication_year"] == 2018
    assert row["publication_date"] == "2018-02-13"
    # Lineage: self first, root last; the root is the top publisher.
    assert row["publisher_lineage"] == ["P4310320104", "P4310320547", "P4310320449"]
    assert row["publisher_lineage_names"] == ["PeerJ, Inc.", "Taylor & Francis", "Informa"]
    assert row["top_publisher_id"] == "P4310320449"
    assert row["top_publisher_name"] == "Informa"
    assert row["source_id"] == "S1983995261"
    assert row["source_name"] == "PeerJ"
    assert row["source_type"] == "journal"
    assert row["source_issn_l"] == "2167-8359"
    assert (row["source_is_oa"], row["source_in_doaj"]) is not None
    assert row["host_org_id"] == "P4310320104"
    # OA fields and the licence set: distinct, sorted over all locations.
    assert row["is_oa"] is True
    assert row["oa_status"] == "gold"
    assert row["oa_url"] == "https://doi.org/10.7717/peerj.4375"
    assert row["any_repository_has_fulltext"] is True
    assert row["best_oa_host"] == "publisher"
    assert row["best_oa_license"] == "cc-by"
    assert row["primary_license"] == "cc-by"
    assert row["licenses"] == ["cc-by"]
    assert row["apc_list_usd"] == 1395
    assert row["cited_by_count"] == 1784
    assert row["primary_topic_id"] == "T13607"
    assert row["subfield"] == "Library and Information Sciences"
    assert row["field"] == "Social Sciences"
    assert row["domain"] == "Social Sciences"
    assert row["parent_w_id"] is None


def test_cited_work_row_missing_source_and_unknown_status():
    payload = _fixture("closed_no_source.json")
    # An oa_status outside the vocabulary canonicalizes to closed.
    payload["open_access"]["oa_status"] = "some_future_status"
    row = cited_works.cited_work_row(payload)

    assert row["oa_status"] == "closed"
    assert row["is_oa"] is False
    assert row["source_id"] is None
    assert row["source_name"] is None
    assert row["source_issn_l"] is None
    assert row["title"] is None  # blank display name
    assert row["publisher_lineage"] is None
    assert row["top_publisher_id"] is None
    assert row["top_publisher_name"] is None
    assert row["best_oa_host"] is None  # no best OA location
    assert row["licenses"] is None
    assert row["apc_list_usd"] is None
    assert row["primary_topic_id"] is None
    assert row["publication_year"] is None


def test_cited_work_row_chapter_points_at_book_and_repository_copy():
    row = cited_works.cited_work_row(_fixture("chapter_green.json"))

    assert row["parent_w_id"] == "W4240924310"
    assert row["work_type"] == "book-chapter"
    assert row["is_paratext"] is True
    assert row["best_oa_host"] == "repository"
    assert row["oa_status"] == "green"
    assert row["best_oa_version"] == "acceptedVersion"
    assert row["best_oa_license"] == "cc-by-nc-nd"
    assert row["licenses"] == ["cc-by-nc-nd"]
    # A host without a served lineage is its own root.
    assert row["publisher_lineage"] is None  # ebook platform has no lineage fields
    assert row["top_publisher_id"] is None


def test_cited_work_row_host_without_lineage_becomes_its_own_root():
    payload = _fixture("closed_no_source.json")
    payload["primary_location"]["source"] = {
        "id": "https://openalex.org/S1",
        "display_name": "A hosted source",
        "type": "journal",
        "host_organization": "https://openalex.org/P9",
        "host_organization_name": "Lone Publisher",
    }
    row = cited_works.cited_work_row(payload)

    assert row["publisher_lineage"] == ["P9"]
    assert row["publisher_lineage_names"] == ["Lone Publisher"]
    assert row["top_publisher_id"] == "P9"
    assert row["top_publisher_name"] == "Lone Publisher"


def test_cited_work_row_repository_preprint_is_no_publisher():
    """A repository as the primary source means no publisher: the work
    joins the shared no-publisher bundle, its imprint level holds the
    repository, and the raw lineage stays stored."""
    row = cited_works.cited_work_row(_fixture("arxiv_preprint.json"))

    assert row["top_publisher_id"] == NO_PUBLISHER_ID
    assert row["top_publisher_name"] is None
    assert row["host_org_id"] == "S4306400194"
    # The bundle row's display name comes from the kept source columns.
    assert row["source_id"] == "S4306400194"
    assert row["source_name"] == "arXiv (Cornell University)"
    assert row["source_type"] == "repository"
    assert row["publisher_lineage"] == ["I4402554005"]
    assert row["publisher_lineage_names"] == ["Cornell University"]
    # Free to read: the OA columns stay projected for the bundle's split.
    assert (row["is_oa"], row["oa_status"]) == (True, "green")


def test_cited_work_row_institution_root_journal_is_no_publisher():
    """A journal whose lineage root is an institution id (a university
    press channel) is no publisher either, but an unknown row (no lineage
    at all) stays unknown."""
    row = cited_works.cited_work_row(_fixture("institution_journal.json"))

    assert row["top_publisher_id"] == NO_PUBLISHER_ID
    assert row["top_publisher_name"] is None
    assert row["host_org_id"] == "S999001"
    assert row["source_name"] == "University Press Journal"
    assert row["publisher_lineage"] == ["I999000001"]
    assert (row["is_oa"], row["oa_status"]) == (False, "closed")

    # The repository rule wins before the lineage: with the served lineage
    # stripped, the host (an institution) becomes its own I-root and the
    # work is still no publisher.
    payload = _fixture("arxiv_preprint.json")
    payload["primary_location"]["source"]["host_organization_lineage"] = []
    payload["primary_location"]["source"]["host_organization_lineage_names"] = []
    row = cited_works.cited_work_row(payload)
    assert row["top_publisher_id"] == NO_PUBLISHER_ID
    assert row["publisher_lineage"] == ["I4402554005"]


# ── Shared DB seed data ────────────────────────────────────────────────


async def _make_work(
    db,
    inst: Institution,
    pure_uuid: str,
    *,
    year: int = 2023,
    work_type: str = "article",
    retired_at: datetime | None = None,
) -> None:
    run = HarvestRun(
        source="pure",
        entity_type="works",
        institution_id=inst.id,
        status="completed",
        config_fingerprint="test",
    )
    db.add(run)
    await db.flush()
    db.add(
        Work(
            institution_id=inst.id,
            pure_uuid=pure_uuid,
            title=f"Work {pure_uuid}",
            norm_title=f"work {pure_uuid}",
            year=year,
            work_type=work_type,
            retired_at=retired_at,
            first_seen_run=run.id,
            last_seen_run=run.id,
        )
    )
    await db.flush()


async def _identify(db, inst: Institution, pure_uuid: str, source_pk: str) -> None:
    db.add(
        WorkIdentity(
            institution_id=inst.id,
            source="openalex",
            source_pk=source_pk,
            work_id=pure_uuid,
            matched_by="doi",
            status="confirmed",
        )
    )
    await db.flush()


async def _citing_rows(db, inst_id: int) -> list[CitingWorkRef]:
    rows = await db.execute(
        select(CitingWorkRef)
        .order_by(CitingWorkRef.pure_uuid, CitingWorkRef.w_id)
        .execution_options(populate_existing=True)
    )
    return [row for row in rows.scalars().all() if row.institution_id == inst_id]


# ── seed ───────────────────────────────────────────────────────────────


@requires_db
async def test_seed_idempotent_refresh_and_removal(db, institution_factory):
    ut = await institution_factory(code="ut")
    await _make_work(db, ut, "w1", year=2022, work_type="article")
    await _make_work(db, ut, "w2", year=2019)  # below the window
    await _make_work(db, ut, "w3", year=2024, work_type="chapter")
    await _identify(db, ut, "w1", "https://openalex.org/W1")
    await _identify(db, ut, "w3", "W3")  # bare form works too
    await _identify(db, ut, "w2", "https://openalex.org/W2")

    stats = await cited_works.seed(db, ut, 2020)
    await db.commit()

    assert stats["seeded"] == 2  # w2 is out of the window
    rows = {row.w_id: row for row in await _citing_rows(db, ut.id)}
    assert set(rows) == {"W1", "W3"}
    assert rows["W1"].citing_year == 2022
    assert rows["W1"].citing_work_type == "article"
    assert rows["W3"].status == "pending"

    # Idempotent: nothing new, nothing rewritten.
    stats = await cited_works.seed(db, ut, 2020)
    await db.commit()
    assert stats["seeded"] == 0 and stats["refreshed"] == 0 and stats["removed_refs"] == 0

    # Refresh copies changed works columns.
    work = await db.get(Work, (ut.id, "w1"))
    work.year = 2023
    work.work_type = "review"
    await cited_works.seed(db, ut, 2020)
    await db.commit()
    row = (await _citing_rows(db, ut.id))[0]
    assert (row.citing_year, row.citing_work_type) == (2023, "review")

    # Retiring a work removes its rows; edges go with it.
    db.add(WorkReference(institution_id=ut.id, pure_uuid="w1", cited_w_id="W10"))
    await db.commit()
    work = await db.get(Work, (ut.id, "w1"))
    work.retired_at = datetime.now(UTC)
    stats = await cited_works.seed(db, ut, 2020)
    await db.commit()
    assert stats["removed_refs"] == 1 and stats["removed_edges"] == 1
    rows = await _citing_rows(db, ut.id)
    assert [row.w_id for row in rows] == ["W3"]  # only the retired work loses its row
    assert (
        await db.execute(select(WorkReference).execution_options(populate_existing=True))
    ).scalars().all() == []


# ── references ─────────────────────────────────────────────────────────


@requires_db
async def test_references_merges_queues_and_marks_misses(db, institution_factory):
    ut = await institution_factory(code="ut")
    # w1 carries two W-ids; w2 has an old edge set that a total failure
    # must not touch; w3 404s; w4 errors transiently.
    for uuid in ("w1", "w2", "w3", "w4"):
        await _make_work(db, ut, uuid, year=2022)
    await _identify(db, ut, "w1", "https://openalex.org/W1")
    await _identify(db, ut, "w1", "https://openalex.org/W2")
    await _identify(db, ut, "w2", "https://openalex.org/W5")
    await _identify(db, ut, "w3", "https://openalex.org/W3")
    await _identify(db, ut, "w4", "https://openalex.org/W4")
    await cited_works.seed(db, ut, 2020)
    db.add(WorkReference(institution_id=ut.id, pure_uuid="w2", cited_w_id="W999"))
    await db.commit()

    client = _FakeClient(
        payloads={
            "W1": {
                "id": "https://openalex.org/W1",
                "referenced_works": [
                    "https://openalex.org/W10",
                    "https://openalex.org/W11",
                    "https://openalex.org/W10",
                ],
                "referenced_works_count": 3,
            },
            # Same Pure work: W11 merges, W10 dedupes across both W-ids.
            "W2": {
                "id": "https://openalex.org/W2",
                "referenced_works": ["https://openalex.org/W11"],
                "referenced_works_count": 1,
            },
        },
        errors={
            "W3": NotFoundError("404"),
            "W4": RuntimeError("boom"),
            "W5": RuntimeError("boom"),
        },
    )
    stats = await cited_works.references(db, ut, cast(OpenAlexClient, client))
    await db.commit()

    rows = {row.w_id: row for row in await _citing_rows(db, ut.id)}
    assert rows["W1"].status == "ok" and rows["W1"].refs_count == 3
    assert rows["W2"].status == "ok" and rows["W2"].refs_count == 1
    assert rows["W3"].status == "not_found"
    assert rows["W4"].status == "failed"
    edges = {
        row.cited_w_id
        for row in (
            await db.execute(select(WorkReference).execution_options(populate_existing=True))
        )
        .scalars()
        .all()
    }
    assert edges == {"W10", "W11", "W999"}  # w2's old edge survives its failure
    cited_ids = {
        row.w_id: row.status for row in (await db.execute(select(CitedWork))).scalars().all()
    }
    assert cited_ids == {"W10": "pending", "W11": "pending"}
    assert stats["edges"] == 2 and stats["new_cited"] == 2

    # Second run: ok rows are inside the TTL, not_found rows are never due,
    # failed rows retry — w2's edges stay, w1's edges are rewritten
    # identically.
    stats = await cited_works.references(db, ut, cast(OpenAlexClient, client))
    await db.commit()
    assert stats["works_due"] == 2  # W4 and W5 (the failed work)
    assert client.works.calls.count("W1") == 1  # fresh ok rows not re-fetched


# ── cited ──────────────────────────────────────────────────────────────


@requires_db
async def test_cited_fetches_stamps_and_stores_payload(db, institution_factory):
    ut = await institution_factory(code="ut")
    db.add(Journal(issn_l="2167-8359", openalex_id="S1983995261", title="PeerJ"))
    payload = _fixture("journal_article.json")
    db.add(CitedWork(w_id="W2741809807", status="pending"))
    db.add(CitedWork(w_id="W404", status="pending"))
    db.add(CitedWork(w_id="Werr", status="pending"))
    await db.commit()

    client = _FakeClient(
        payloads={"W2741809807": payload},
        errors={
            "W404": NotFoundError("404"),
            "Werr": RuntimeError("boom"),
        },
    )
    stats: dict[str, Any] = {}
    run_stats = await cited_works.cited(db, cast(OpenAlexClient, client), stats, None, ut)
    await db.commit()

    assert run_stats["batches"] == 1 and run_stats["ok"] == 1
    row = await db.get(CitedWork, "W2741809807")
    assert row.status == "ok"
    assert row.attempts == 0 and row.fetched_at is not None
    assert row.doi_normalized == "10.7717/peerj.4375"
    assert row.top_publisher_id == "P4310320449"
    # journal_issn_l resolved through the journals table, not the payload.
    assert row.journal_issn_l == "2167-8359"
    assert row.oa_status == "gold"
    assert (await db.get(CitedWork, "W404")).status == "not_found"
    assert (await db.get(CitedWork, "W404")).fetched_at is not None
    failed = await db.get(CitedWork, "Werr")
    assert failed.status == "failed" and failed.attempts == 1
    assert failed.fetched_at is None

    # The payload landed in source_records under the cited_work entity.
    records = (
        (await db.execute(select(SourceRecord).where(SourceRecord.entity_type == "cited_work")))
        .scalars()
        .all()
    )
    assert len(records) == 1
    assert records[0].source_pk == "W2741809807"
    assert set(records[0].payload) <= set(cited_works.CITED_SELECT)

    # A rerun fetches nothing: ok/not_found are inside their TTL and the
    # failed row gave up at the attempt cap.
    failed.attempts = cited_works.MAX_ATTEMPTS
    await db.commit()
    client.works.calls.clear()
    run_stats = await cited_works.cited(db, cast(OpenAlexClient, client), stats, None, ut)
    await db.commit()
    assert run_stats["fetched"] == 0 and client.works.calls == []

    # A failed row inside the attempt cap retries; when it is the whole
    # batch and it fails again, the step raises and the claim transaction
    # rolls back, so the attempt count stays.
    failed.attempts = cited_works.MAX_ATTEMPTS - 1
    await db.commit()
    client.works.calls.clear()
    with pytest.raises(RuntimeError, match="cited_works cited"):
        await cited_works.cited(db, cast(OpenAlexClient, client), stats, None, ut)
    assert client.works.calls == ["Werr"]
    assert (await db.get(CitedWork, "Werr")).attempts == cited_works.MAX_ATTEMPTS - 1


@requires_db
async def test_cited_skips_rows_locked_by_another_transaction(db, db_engine, institution_factory):
    ut = await institution_factory(code="ut")
    payload = _fixture("closed_no_source.json")
    payload["id"] = "https://openalex.org/W10"
    db.add(CitedWork(w_id="W10", status="pending"))
    db.add(CitedWork(w_id="W11", status="pending"))
    await db.commit()

    client = _FakeClient(payloads={"W10": payload, "W11": payload})
    maker = async_sessionmaker(db_engine, expire_on_commit=False)
    async with maker() as locker:
        # Another worker claims W10 and holds its row lock.
        await locker.execute(text("SELECT w_id FROM cited_works WHERE w_id = 'W10' FOR UPDATE"))
        stats: dict[str, Any] = {}
        run_stats = await cited_works.cited(db, cast(OpenAlexClient, client), stats, None, ut)
        await db.commit()
    assert run_stats["fetched"] == 1
    assert client.works.calls == ["W11"]
    assert (await db.get(CitedWork, "W10")).status == "pending"
    assert (await db.get(CitedWork, "W11")).status == "ok"


@requires_db
async def test_cited_resolved_w_id_for_merged_works(db, institution_factory):
    ut = await institution_factory(code="ut")
    payload = _fixture("closed_no_source.json")
    payload["id"] = "https://openalex.org/W9999"
    db.add(CitedWork(w_id="W1111", status="pending"))
    await db.commit()

    client = _FakeClient(payloads={"W1111": payload})
    await cited_works.cited(db, cast(OpenAlexClient, client), {}, None, ut)
    await db.commit()
    row = await db.get(CitedWork, "W1111")
    assert row.status == "ok" and row.resolved_w_id == "W9999"

    # The facts projection copies the merged id for the unit=cited counts.
    await _make_work(db, ut, "w1", year=2023)
    await _identify(db, ut, "w1", "https://openalex.org/W1111")
    await cited_works.seed(db, ut, 2020)
    db.add(WorkReference(institution_id=ut.id, pure_uuid="w1", cited_w_id="W1111"))
    await db.commit()
    await cited_works.project(db, ut)
    fact = (await db.execute(select(CitedReferenceFact))).scalars().one()
    assert fact.resolved_w_id == "W9999"


# ── publishers ─────────────────────────────────────────────────────────


@requires_db
async def test_publishers_caches_lineage_ids(db, monkeypatch):
    from journal_browser.models import OpenalexPublisher

    db.add(
        CitedWork(
            w_id="W10",
            status="ok",
            publisher_lineage=["P1", "P2"],
            top_publisher_id="P2",
        )
    )
    db.add(
        CitedWork(
            w_id="W11",
            status="ok",
            publisher_lineage=["I9"],  # institutions are not publisher ids
            top_publisher_id="I9",
        )
    )
    await db.commit()

    fetched: list[str] = []

    async def fake_cache_publishers(session, client, p_ids, stats=None):
        fetched.extend(p_ids)
        for pid in p_ids:
            session.add(
                OpenalexPublisher(
                    openalex_id=pid,
                    display_name=f"Publisher {pid}",
                    lineage=[pid],
                    canonical_id=pid,
                    canonical_name=f"Publisher {pid}",
                )
            )
        return {"fetched": len(p_ids), "failed": 0}

    monkeypatch.setattr(cited_works, "cache_publishers", fake_cache_publishers)
    stats = await cited_works.publishers(db, cast(OpenAlexClient, _FakeClient({})), {})
    await db.commit()
    assert fetched == ["P1", "P2"]  # P ids only, sorted
    assert stats == {"fetched": 2, "failed": 0}


# ── project ────────────────────────────────────────────────────────────


async def _add_fact_inputs(
    db,
    ut: Institution,
    *,
    cited_w_id: str,
    journal_issn_l: str | None,
    pub_year: int | None,
    top_publisher_id: str | None = None,
) -> None:
    db.add(
        CitedWork(
            w_id=cited_w_id,
            status="ok",
            publication_year=pub_year,
            work_type="article",
            language="en",
            source_id="S1",
            source_type="journal",
            journal_issn_l=journal_issn_l,
            top_publisher_id=top_publisher_id,
            top_publisher_name=f"Publisher {top_publisher_id}" if top_publisher_id else None,
            is_oa=False,
            oa_status="closed",
        )
    )


@requires_db
async def test_project_facts(db, institution_factory):
    ut = await institution_factory(code="ut")
    citing = "w1"
    await _make_work(db, ut, citing, year=2023, work_type="article")
    await _identify(db, ut, citing, "https://openalex.org/W1")
    await cited_works.seed(db, ut, 2020)
    await db.commit()
    await _add_fact_inputs(
        db,
        ut,
        cited_w_id="W10",
        journal_issn_l="1111-1111",
        pub_year=2020,
        top_publisher_id="P2",
    )
    await _add_fact_inputs(db, ut, cited_w_id="W11", journal_issn_l="2222-2222", pub_year=2019)
    # W1 is already the confirmed identity of the citing work w1, so this
    # is UT citing its own work: cited_is_own without extra rows.
    await _add_fact_inputs(db, ut, cited_w_id="W1", journal_issn_l=None, pub_year=2023)
    db.add_all(
        [
            WorkReference(institution_id=ut.id, pure_uuid=citing, cited_w_id="W10"),
            WorkReference(institution_id=ut.id, pure_uuid=citing, cited_w_id="W11"),
            WorkReference(institution_id=ut.id, pure_uuid=citing, cited_w_id="W1"),
        ]
    )
    # Two current deals list 1111-1111 for UT; the later end_year wins.
    # One deal lists 2222-2222 but excludes the journal.
    deal_old = Deal(status="current", start_year=2020, end_year=2025)
    deal_new = Deal(status="current", start_year=2024, end_year=2030)
    deal_excluded = Deal(status="current", start_year=2020, end_year=2026)
    db.add_all([deal_old, deal_new, deal_excluded])
    await db.flush()
    db.add_all(
        [
            DealInstitution(deal_id=deal_old.id, institution_id=ut.id, participation="named"),
            DealInstitution(deal_id=deal_new.id, institution_id=ut.id, participation="named"),
            DealInstitution(deal_id=deal_excluded.id, institution_id=ut.id, participation="named"),
            DealJournal(deal_id=deal_old.id, issn="1111-1111", issn_l="1111-1111", source="jct"),
            DealJournal(deal_id=deal_new.id, issn="1111-1111", issn_l="1111-1111", source="jct"),
            DealJournal(
                deal_id=deal_excluded.id,
                issn="2222-2222",
                issn_l="2222-2222",
                source="jct",
                excluded=True,
            ),
        ]
    )
    await db.commit()

    stats = await cited_works.project(db, ut)

    assert stats["facts"] == 3
    facts = {
        row.cited_w_id: row
        for row in (
            await db.execute(select(CitedReferenceFact).order_by(CitedReferenceFact.cited_w_id))
        )
        .scalars()
        .all()
    }
    assert set(facts) == {"W10", "W11", "W1"}
    assert facts["W10"].citing_year == 2023
    assert facts["W10"].age_years == 3
    assert facts["W10"].deal_id == deal_new.id  # later end_year wins
    assert facts["W10"].top_publisher_id == "P2"
    assert facts["W10"].oa_status == "closed"
    assert facts["W11"].age_years == 4
    assert facts["W11"].deal_id is None  # excluded row never matches
    assert facts["W1"].cited_is_own is True
    assert facts["W10"].cited_is_own is False

    # A rebuild replaces wholesale: drop one edge, facts follow.
    await db.execute(
        text("DELETE FROM work_references WHERE cited_w_id = 'W11' AND institution_id = :iid"),
        {"iid": ut.id},
    )
    stats = await cited_works.project(db, ut)
    await db.commit()
    assert stats["facts"] == 2


@requires_db
async def test_reproject_walks_pages_and_takes_the_newest_payload(
    db, institution_factory, monkeypatch
):
    """reproject rebuilds every cited_works row from the newest stored
    payload, page after page, and leaves the queue columns alone."""
    ut = await institution_factory(code="ut")
    payload = _fixture("journal_article.json")
    db.add(CitedWork(w_id="W1", status="pending"))
    await db.commit()
    # W1 through the fetch path, so a source_record with a run id exists.
    client = _FakeClient(payloads={"W1": payload})
    await cited_works.cited(db, cast(OpenAlexClient, client), {}, None, ut)
    await db.commit()
    # Two rows no fetch ever touched: only their stored payloads exist.
    db.add_all([CitedWork(w_id=w_id, status="failed", attempts=2) for w_id in ("W2", "W3")])
    await db.commit()
    newest = (
        (await db.execute(select(SourceRecord).where(SourceRecord.source_pk == "W1"))).scalars()
    ).one()
    stale = dict(payload, display_name="Stale title")
    db.add_all(
        [
            SourceRecord(
                source="openalex",
                entity_type="cited_work",
                source_pk=source_pk,
                payload=row_payload,
                content_hash=content_hash(row_payload),
                harvest_run_id=newest.harvest_run_id,
                harvested_at=newest.harvested_at - timedelta(days=1 if source_pk == "W1" else 0),
            )
            for source_pk, row_payload in (("W1", stale), ("W2", payload), ("W3", payload))
        ]
    )
    await db.commit()

    monkeypatch.setattr(cited_works, "REPROJECT_PAGE_SIZE", 2)
    assert await cited_works.reproject(db) == 3

    rows = {row.w_id: row for row in (await db.execute(select(CitedWork))).scalars().all()}
    assert rows["W1"].title == payload["display_name"]
    assert rows["W2"].title == payload["display_name"]
    assert rows["W3"].doi_normalized == "10.7717/peerj.4375"
    # Queue columns stay: W1 was fetched, the others were never fetched.
    assert (rows["W1"].status, rows["W2"].status, rows["W3"].status) == ("ok", "failed", "failed")
    assert rows["W2"].attempts == 2 and rows["W2"].fetched_at is None


@requires_db
async def test_cited_bulk_lists_then_mops_up_the_missing_ids(db, institution_factory):
    """--bulk fetches one list request per 100 ids; the ids the list does
    not return get one singleton GET, so a merged work lands under its new
    id and a true miss stays not_found."""
    ut = await institution_factory(code="ut")
    base = _fixture("journal_article.json")

    def payload(w_id: str) -> dict[str, Any]:
        return dict(base, id=f"https://openalex.org/{w_id}", display_name=f"Work {w_id}")

    for w_id in ("W1", "W2", "W404", "W5"):
        db.add(CitedWork(w_id=w_id, status="pending"))
    await db.commit()
    # The list knows W1 and W5; W2 was merged into W9 and answers a
    # singleton GET under that id; W404 does not exist.
    client = _FakeClient(
        payloads={"W1": payload("W1"), "W2": payload("W9"), "W5": payload("W5")},
        errors={"W404": NotFoundError("404")},
        listed={"W1", "W5"},
    )

    run_stats = await cited_works.cited(db, cast(OpenAlexClient, client), {}, None, ut, bulk=True)
    await db.commit()

    assert client.works.batch_calls == [["W1", "W2", "W404", "W5"]]
    assert client.works.calls == ["W2", "W404"]  # the mop-up skips what the list returned
    assert (run_stats["bulk_requests"], run_stats["mop_up"]) == (1, 2)
    assert (run_stats["ok"], run_stats["not_found"]) == (3, 1)
    rows = {row.w_id: row for row in (await db.execute(select(CitedWork))).scalars().all()}
    assert rows["W1"].title == "Work W1" and rows["W5"].title == "Work W5"
    assert rows["W2"].status == "ok" and rows["W2"].resolved_w_id == "W9"
    assert rows["W404"].status == "not_found" and rows["W404"].fetched_at is not None
    stored = set((await db.execute(select(SourceRecord.source_pk))).scalars().all())
    assert stored == {"W1", "W2", "W5"}


@requires_db
async def test_references_citing_year_narrows_the_due_works(db, institution_factory):
    """--citing-year fetches the reference lists of that year only; the
    other years stay pending for the next phase."""
    ut = await institution_factory(code="ut")
    await _make_work(db, ut, "w2024", year=2024)
    await _make_work(db, ut, "w2025", year=2025)
    await _identify(db, ut, "w2024", "https://openalex.org/W24")
    await _identify(db, ut, "w2025", "https://openalex.org/W25")
    await cited_works.seed(db, ut, 2020)
    await db.commit()
    refs = {
        w_id: {
            "id": f"https://openalex.org/{w_id}",
            "referenced_works": [f"https://openalex.org/{c}"],
        }
        for w_id, c in (("W24", "W240"), ("W25", "W250"))
    }
    cited_payloads = {c: {"id": f"https://openalex.org/{c}"} for c in ("W240", "W250")}
    client = _FakeClient(payloads={**refs, **cited_payloads})

    stats = await cited_works.references(db, ut, cast(OpenAlexClient, client), citing_year=2025)
    await db.commit()

    assert stats["works_due"] == 1 and client.works.calls == ["W25"]
    statuses = {row.w_id: row.status for row in await _citing_rows(db, ut.id)}
    assert statuses == {"W24": "pending", "W25": "ok"}
    queued = set((await db.execute(select(CitedWork.w_id))).scalars().all())
    assert queued == {"W250"}

    # The same flag narrows the cited step to the works that year cites:
    # a queued cited work of another year stays pending.
    db.add(WorkReference(institution_id=ut.id, pure_uuid="w2024", cited_w_id="W240"))
    db.add(CitedWork(w_id="W240", status="pending"))
    await db.commit()
    run_stats = await cited_works.cited(
        db, cast(OpenAlexClient, client), {}, None, ut, citing_year=2025
    )
    await db.commit()
    assert client.works.calls == ["W25", "W250"] and run_stats["fetched"] == 1
    cited_status = {row.w_id: row.status for row in (await db.execute(select(CitedWork))).scalars()}
    assert cited_status == {"W240": "pending", "W250": "ok"}


# ── no-publisher carry-through, refresh accounting, job flags ──────────


@requires_db
async def test_cited_repository_work_lands_in_facts_as_no_publisher(db, institution_factory):
    ut = await institution_factory(code="ut")
    payload = _fixture("arxiv_preprint.json")
    db.add(CitedWork(w_id="W2104752785", status="pending"))
    await db.commit()
    client = _FakeClient(payloads={"W2104752785": payload})
    run_stats = await cited_works.cited(db, cast(OpenAlexClient, client), {}, None, ut)
    await db.commit()
    assert run_stats["ok"] == 1
    row = await db.get(CitedWork, "W2104752785")
    assert row.top_publisher_id == NO_PUBLISHER_ID
    assert row.top_publisher_name is None
    assert row.host_org_id == "S4306400194"
    assert row.source_name == "arXiv (Cornell University)"
    assert row.publisher_lineage == ["I4402554005"]

    await _make_work(db, ut, "w1", year=2023)
    await _identify(db, ut, "w1", "https://openalex.org/W1")
    await cited_works.seed(db, ut, 2020)
    db.add(WorkReference(institution_id=ut.id, pure_uuid="w1", cited_w_id="W2104752785"))
    await db.commit()
    await cited_works.project(db, ut)
    fact = (await db.execute(select(CitedReferenceFact))).scalars().one()
    assert fact.top_publisher_id == NO_PUBLISHER_ID
    assert fact.top_publisher_name is None
    assert fact.host_org_id == "S4306400194"


@requires_db
async def test_cited_refresh_failure_keeps_ok_data_and_counts_the_attempt(db, institution_factory):
    """A due ok row whose refresh fails keeps its status, data and
    fetched_at; only attempts move (and run_stats names the cohort), and
    the inner counters never leak into the job-level stats dict."""
    ut = await institution_factory(code="ut")
    payload = _fixture("journal_article.json")
    db.add(CitedWork(w_id="W2741809807", status="pending"))
    db.add(CitedWork(w_id="Werr", status="pending"))
    await db.commit()
    job_stats: dict[str, Any] = {}
    client = _FakeClient(payloads={"W2741809807": payload}, errors={"Werr": NotFoundError("404")})
    run_stats = await cited_works.cited(db, cast(OpenAlexClient, client), job_stats, None, ut)
    await db.commit()
    assert run_stats["ok"] == 1
    assert job_stats == {}  # the inner count() writes run_stats only
    row = await db.get(CitedWork, "W2741809807")
    assert row.attempts == 0

    ttl = timedelta(days=get_settings().cited_works_ttl_days + 1)
    aged = datetime.now(UTC) - ttl
    for w_id in ("W2741809807", "Werr"):
        due = await db.get(CitedWork, w_id)
        assert due.status in ("ok", "not_found")
        due.fetched_at = aged
    await db.commit()
    # The due ok row now fails transiently on its refresh; the not_found
    # row misses again.
    client.works.errors["W2741809807"] = RuntimeError("boom")
    run_stats = await cited_works.cited(db, cast(OpenAlexClient, client), job_stats, None, ut)
    await db.commit()
    assert (run_stats["refresh_failed"], run_stats["failed"]) == (1, 0)
    assert job_stats == {}
    db.expire_all()  # the step's UPDATE bypassed the identity map
    row = await db.get(CitedWork, "W2741809807")
    assert (row.status, row.attempts) == ("ok", 1)
    assert row.fetched_at == aged  # the failed refresh kept the old stamp
    assert row.title == payload["display_name"]


@requires_db
async def test_references_not_found_rows_retry_after_the_ttl(db, institution_factory):
    ut = await institution_factory(code="ut")
    await _make_work(db, ut, "w1", year=2022)
    await _identify(db, ut, "w1", "https://openalex.org/W3")
    await cited_works.seed(db, ut, 2020)
    await db.commit()
    client = _FakeClient(payloads={}, errors={"W3": NotFoundError("404")})

    await cited_works.references(db, ut, cast(OpenAlexClient, client))
    await db.commit()
    assert client.works.calls == ["W3"]
    row = (await _citing_rows(db, ut.id))[0]
    assert row.status == "not_found"

    # Inside the refs TTL the miss is not fetched again; past it, it is.
    await cited_works.references(db, ut, cast(OpenAlexClient, client))
    await db.commit()
    assert client.works.calls == ["W3"]
    ttl = timedelta(days=get_settings().cited_works_refs_ttl_days + 1)
    row.fetched_at = datetime.now(UTC) - ttl
    await db.commit()
    client.works.calls.clear()
    stats = await cited_works.references(db, ut, cast(OpenAlexClient, client))
    await db.commit()
    assert stats["works_due"] == 1 and client.works.calls == ["W3"]


def _no_client() -> Any:
    raise AssertionError("this run must never build an OpenAlex client")


class _ContextClient(_FakeClient):
    async def __aenter__(self) -> "_ContextClient":
        return self

    async def __aexit__(self, *_exc: Any) -> bool:
        return False


@requires_db
async def test_reproject_rebuilds_rows_and_facts_without_a_client(
    db, institution_factory, monkeypatch, capsys
):
    """--reproject rebuilds cited_works and cited_reference_facts from the
    stored payloads and stops; no OpenAlex client is ever built."""
    ut = await institution_factory(code="ut")
    db.add(CitedWork(w_id="W2104752785", status="ok"))
    db.add(CitedWork(w_id="W999001", status="ok"))
    run = HarvestRun(
        source="openalex", entity_type="cited_work", status="completed", config_fingerprint="t"
    )
    db.add(run)
    await db.flush()
    now = datetime.now(UTC)
    db.add_all(
        [
            SourceRecord(
                source="openalex",
                entity_type="cited_work",
                source_pk=pk,
                payload=payload,
                content_hash=content_hash(payload),
                harvested_at=now,
                harvest_run_id=run.id,
            )
            for pk, payload in (
                ("W2104752785", _fixture("arxiv_preprint.json")),
                ("W999001", _fixture("institution_journal.json")),
            )
        ]
    )
    await _make_work(db, ut, "w1", year=2023)
    await _identify(db, ut, "w1", "https://openalex.org/W1")
    await cited_works.seed(db, ut, 2020)
    db.add_all(
        [
            WorkReference(institution_id=ut.id, pure_uuid="w1", cited_w_id="W2104752785"),
            WorkReference(institution_id=ut.id, pure_uuid="w1", cited_w_id="W999001"),
        ]
    )
    await db.commit()

    monkeypatch.setattr(job_mod, "_client", _no_client)
    await job_mod.main("ut", None, None, True)
    out = capsys.readouterr().out
    assert '"reproject"' in out and '"project"' in out

    rows = {r.w_id: r for r in (await db.execute(select(CitedWork))).scalars()}
    assert rows["W2104752785"].top_publisher_id == NO_PUBLISHER_ID
    assert rows["W999001"].top_publisher_id == NO_PUBLISHER_ID
    assert rows["W2104752785"].host_org_id == "S4306400194"
    # The facts table was rebuilt too, in the same run.
    facts = {
        f.cited_w_id: f for f in (await db.execute(select(CitedReferenceFact))).scalars().all()
    }
    assert set(facts) == {"W2104752785", "W999001"}
    assert facts["W2104752785"].top_publisher_id == NO_PUBLISHER_ID
    assert facts["W999001"].host_org_id == "S999001"


@requires_db
async def test_second_run_exits_naming_the_run_lock(db, db_engine, institution_factory):
    """The session-level advisory lock is the mutex: a second run exits
    with a message naming the lock instead of overlapping."""
    await institution_factory(code="ut")
    await db.commit()
    conn = await db_engine.connect()
    got = (
        await conn.execute(
            text("SELECT pg_try_advisory_lock(:key)"), {"key": cited_works.RUN_LOCK_KEY}
        )
    ).scalar()
    assert got is True
    try:
        with pytest.raises(SystemExit, match="cited-works run lock"):
            await job_mod.main("ut", None, None, True)
    finally:
        await cited_works.release_run_lock(conn)
    # The lock is free again: the job runs (a reproject of nothing, no
    # client needed).
    await job_mod.main("ut", None, None, True)


@requires_db
async def test_run_lock_holds_no_open_transaction(db_engine):
    """The lock connection must not sit idle in a transaction for the whole
    run: that pins the database xmin and stalls vacuum for hours."""
    conn = await cited_works.acquire_run_lock(db_engine)
    assert conn is not None
    try:
        assert not conn.in_transaction()
        other = await db_engine.connect()
        try:
            got = (
                await other.execute(
                    text("SELECT pg_try_advisory_lock(:key)"), {"key": cited_works.RUN_LOCK_KEY}
                )
            ).scalar()
            assert got is False
        finally:
            await other.close()
    finally:
        await cited_works.release_run_lock(conn)


@requires_db
async def test_step_publishers_also_projects(db, institution_factory, monkeypatch):
    """--step publishers ends with the facts projection, like the plan
    says, instead of leaving cited_reference_facts stale."""
    ut = await institution_factory(code="ut")
    await _add_fact_inputs(
        db, ut, cited_w_id="W10", journal_issn_l=None, pub_year=2020, top_publisher_id="P2"
    )
    await _make_work(db, ut, "w1", year=2023)
    await _identify(db, ut, "w1", "https://openalex.org/W1")
    await cited_works.seed(db, ut, 2020)
    db.add(WorkReference(institution_id=ut.id, pure_uuid="w1", cited_w_id="W10"))
    await db.commit()
    assert (await db.execute(select(CitedReferenceFact))).scalars().first() is None

    async def fake_cache_publishers(session, client, p_ids, stats=None):
        return {"fetched": 0, "failed": 0}

    monkeypatch.setattr(cited_works, "cache_publishers", fake_cache_publishers)
    monkeypatch.setattr(job_mod, "_client", lambda: _ContextClient({}))
    await job_mod.main("ut", "publishers", None, False)
    fact = (await db.execute(select(CitedReferenceFact))).scalars().one()
    assert fact.top_publisher_id == "P2"


@requires_db
async def test_reproject_resolves_bare_source_id_to_journal_issn(db, institution_factory):
    """reproject() normalizes full https://openalex.org/S... URLs with
    _bare() before calling _journal_issn_map(), so journals.issn_l wins."""
    await institution_factory(code="ut")
    payload = _fixture("journal_article.json")
    payload["primary_location"]["source"]["issn_l"] = None
    db.add(journal_factory("2167-8359", openalex_id="S1983995261"))
    db.add(CitedWork(w_id="W2741809807", status="ok"))
    run = HarvestRun(
        source="openalex", entity_type="cited_work", status="completed", config_fingerprint="t"
    )
    db.add(run)
    await db.flush()
    db.add(
        SourceRecord(
            source="openalex",
            entity_type="cited_work",
            source_pk="W2741809807",
            payload=payload,
            content_hash=content_hash(payload),
            harvested_at=datetime.now(UTC),
            harvest_run_id=run.id,
        )
    )
    await db.commit()

    updated = await cited_works.reproject(db)
    assert updated == 1
    row = await db.get(CitedWork, "W2741809807")
    assert row is not None
    assert row.source_id == "S1983995261"
    assert row.journal_issn_l == "2167-8359"


@requires_db
async def test_seed_removes_stale_w_id_when_identity_changes(db, institution_factory):
    """seed() drops stale citing_work_refs when a work's confirmed
    OpenAlex w_id changes from W1 to W2."""
    ut = await institution_factory(code="ut")
    await _make_work(db, ut, "w1", year=2023)
    await _identify(db, ut, "w1", "https://openalex.org/W1")
    await cited_works.seed(db, ut, 2020)
    await db.commit()

    await db.execute(
        text(
            "UPDATE work_identity SET source_pk = 'https://openalex.org/W2' "
            "WHERE institution_id = :iid AND work_id = 'w1'"
        ),
        {"iid": ut.id},
    )
    stats = await cited_works.seed(db, ut, 2020)
    await db.commit()
    assert stats["seeded"] == 1
    assert stats["removed_refs"] == 1
    rows = (
        (await db.execute(select(CitingWorkRef).where(CitingWorkRef.institution_id == ut.id)))
        .scalars()
        .all()
    )
    assert [r.w_id for r in rows] == ["W2"]
