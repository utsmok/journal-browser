"""J1 harvest clean-slate fixes: journals write locks, harvest runs, gates.

- channel-levels, harvest_publishers and harvest_oa_colors write journals
  under `journals_write_lock` (regression: they wrote without it, the exact
  multi-writer deadlock the lock exists for).
- build-journal-integrity no longer takes the lock (it writes only
  journal_integrity), and every stage here records a harvest_runs row.
- harvest_publisher_ror and harvest_journal_host_types stop cleanly at the
  OpenAlex budget reserve before their priced batch lookups.

The lock tests hold the advisory lock on a second connection and arm a
short lock_timeout on the test session: a write path that takes the lock
fails with SQLSTATE 55P03, one that does not sails through.
"""

from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from bibliofabric.jufo.models import Channel
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from conftest import journal_factory, requires_db
from journal_browser.harvest import issn_backfill, publisher_ror
from journal_browser.harvest.channel_levels import apply_channel_levels
from journal_browser.harvest.follow import JOURNALS_WRITE_LOCK_KEY
from journal_browser.harvest.journal_host_types import harvest_journal_host_types
from journal_browser.harvest.journal_integrity import build_integrity
from journal_browser.harvest.journal_oa import derive_oa_colors_local
from journal_browser.harvest.publishers import harvest_publishers
from journal_browser.ingest import IngestSession, content_hash
from journal_browser.models import (
    Deal,
    DealJournal,
    HarvestRun,
    OpenalexPublisher,
    Publisher,
    SourceRecord,
    Work,
)


@asynccontextmanager
async def _hold_journals_lock(db_engine):
    """Hold the journals write advisory lock on a second connection until
    the context exits (the autobegin transaction stays open)."""
    conn = await db_engine.connect()
    try:
        await conn.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": JOURNALS_WRITE_LOCK_KEY})
        yield
    finally:
        await conn.rollback()
        await conn.close()


async def _arm_lock_timeout(db):
    """Fail any lock wait on the test session after 400ms (SQLSTATE 55P03)."""
    await db.execute(text("SET lock_timeout = '400ms'"))


async def _assert_one_completed_run(db, source, entity_type):
    runs = (
        (
            await db.execute(
                select(HarvestRun).where(
                    HarvestRun.source == source,
                    HarvestRun.entity_type == entity_type,
                    HarvestRun.status == "completed",
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(runs) == 1
    return runs[0]


# ── L1: channel-levels takes the journals write lock ──────────────────────


def ingest_stub(db: AsyncSession) -> IngestSession:
    """apply_channel_levels stamps payloads under a harvest run it assumes
    started; the lock test only needs the run id."""
    ingest = IngestSession(db)
    ingest.run_id = 1
    return ingest


def jufo_channel(jufo_id: str, level: int) -> Channel:
    return Channel(jufo_id=jufo_id, level=level, name="Test Journal", type="Lehti/sarja")


@requires_db
async def test_apply_channel_levels_takes_the_journals_lock(db, db_engine):
    db.add_all(
        [
            journal_factory("0028-0836"),
            journal_factory("9999-9991"),
        ]
    )
    await db.commit()
    async with _hold_journals_lock(db_engine):
        await _arm_lock_timeout(db)
        with pytest.raises(DBAPIError) as exc_info:
            await apply_channel_levels(
                db, {"0028-0836": jufo_channel("55377", 2)}, {}, ingest_stub(db)
            )
    assert getattr(exc_info.value.orig, "sqlstate", None) == "55P03"


# ── L2: harvest_publishers backfill takes the journals write lock ─────────


@requires_db
async def test_publishers_backfill_takes_the_journals_lock(db, db_engine):
    async with _hold_journals_lock(db_engine):
        await _arm_lock_timeout(db)
        with pytest.raises(DBAPIError) as exc_info:
            await harvest_publishers(db)
    assert getattr(exc_info.value.orig, "sqlstate", None) == "55P03"
    await db.rollback()


@requires_db
async def test_publishers_records_a_run(db):
    stats = await harvest_publishers(db)
    assert stats["journals_updated"] == 0
    await _assert_one_completed_run(db, "openalex", "publishers")


# ── L3: oa colors write takes the journals write lock ─────────────────────


@requires_db
async def test_oa_color_write_takes_the_journals_lock(db, db_engine, institution_factory):
    inst = await institution_factory()
    run = HarvestRun(source="test", entity_type="works", config_fingerprint="lock")
    db.add_all([journal_factory("7777-7771"), run])
    await db.flush()
    db.add(
        Work(
            institution_id=inst.id,
            pure_uuid="lockw",
            title="Work",
            norm_title="work",
            year=2020,
            oa_status="gold",
            journal_issn_l="7777-7771",
            first_seen_run=run.id,
            last_seen_run=run.id,
        )
    )
    await db.commit()
    async with _hold_journals_lock(db_engine):
        await _arm_lock_timeout(db)
        with pytest.raises(DBAPIError) as exc_info:
            await derive_oa_colors_local(db)
    assert getattr(exc_info.value.orig, "sqlstate", None) == "55P03"
    await db.rollback()


# ── L5 + O1: build-journal-integrity runs lock-free and records a run ─────


@requires_db
async def test_integrity_build_runs_without_the_journals_lock(db, db_engine):
    db.add(journal_factory("8888-8881"))
    await db.commit()
    async with _hold_journals_lock(db_engine):
        stats = await build_integrity(db)
    assert stats["journals_scanned"] == 1
    run = await _assert_one_completed_run(db, "journal_integrity", "journal")
    assert run.stats["journals_scanned"] == 1


# ── O1: run rows for the quiet stages ──────────────────────────────────────


@requires_db
async def test_issn_backfill_records_a_run(db, monkeypatch):
    async def _lookup(session, issn):
        return None

    monkeypatch.setattr(issn_backfill, "lookup_issn_l", _lookup)
    stats = await issn_backfill.backfill_deal_issn_l(db)
    assert (stats["resolved"], stats["unresolved"], stats["empty_deals"]) == (0, 0, 0)
    await _assert_one_completed_run(db, "issn_backfill", "deal")


@requires_db
async def test_venue_fusion_job_records_a_run(db_engine):
    from jobs.fuse_venues import run as run_fuse_venues

    maker = async_sessionmaker(db_engine, expire_on_commit=False)
    totals = await run_fuse_venues(maker, full=False, only=None)
    assert totals["fused"] == 0
    assert "with_charge_answer" in totals
    async with maker() as db:
        await _assert_one_completed_run(db, "venue_fusion", "journal")


# ── E12: budget gates before priced OpenAlex batch lookups ────────────────


class _FakeRorOrgs:
    def __init__(self):
        self.searched = []

    async def by_external_id(self, value, id_type=None):
        return []

    async def search(self, query=None):
        self.searched.append(query)
        return SimpleNamespace(results=[])


class _FakeRor:
    def __init__(self, mailto=None, client_id=None):
        self.organizations = _FakeRorOrgs()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


async def _budget_stop(stage, stats=None):
    if stats is not None:
        stats["openalex_reserve_stop"] = 1
    return False


@requires_db
async def test_publisher_ror_stops_at_the_budget_reserve(db, monkeypatch):
    db.add_all(
        [
            Publisher(name="Gated Press", openaccess_nl_slug=None),
            OpenalexPublisher(
                openalex_id="P1GATE",
                display_name="Gated Press",
                lineage=["P1GATE"],
                canonical_id="P1GATE",
                canonical_name="Gated Press",
                fetched_at=datetime.now(UTC),
            ),
        ]
    )
    await db.commit()
    built = []

    def _no_client(**kw):
        built.append(kw)
        raise AssertionError("OpenAlex client built despite the budget gate")

    monkeypatch.setattr(publisher_ror, "openalex_budget_ok", _budget_stop)
    monkeypatch.setattr(publisher_ror, "OpenAlexClient", _no_client)
    monkeypatch.setattr(publisher_ror, "RorClient", _FakeRor)
    stats = await publisher_ror.harvest_publisher_ror(db)
    assert stats["openalex_reserve_stop"] == 1
    assert stats["selected"] == 1
    assert built == []
    assert await db.scalar(select(OpenalexPublisher.openalex_id)) == "P1GATE"


@requires_db
async def test_journal_host_types_stops_at_the_budget_reserve(db, monkeypatch, institution_factory):
    inst = await institution_factory()
    run = HarvestRun(
        source="openalex", entity_type="sources", config_fingerprint="gate", status="completed"
    )
    payload = {"id": "https://openalex.org/S777", "host_organization": "https://openalex.org/P999"}
    db.add_all([journal_factory("1111-1111", openalex_id="S777"), run])
    await db.flush()
    db.add(
        SourceRecord(
            source="openalex",
            entity_type="sources",
            source_pk="S777",
            payload=payload,
            content_hash=content_hash(payload),
            harvested_at=datetime.now(UTC),
            harvest_run_id=run.id,
        )
    )
    # The pool only holds works-referenced journals.
    db.add(
        Work(
            institution_id=inst.id,
            pure_uuid="gatew",
            title="Work",
            norm_title="work",
            year=2020,
            journal_issn_l="1111-1111",
            first_seen_run=run.id,
            last_seen_run=run.id,
        )
    )
    await db.commit()
    built = []

    def _no_client(**kw):
        built.append(kw)
        raise AssertionError("OpenAlex client built despite the budget gate")

    monkeypatch.setattr(
        "journal_browser.harvest.journal_host_types.openalex_budget_ok", _budget_stop
    )
    monkeypatch.setattr("journal_browser.harvest.journal_host_types.OpenAlexClient", _no_client)
    stats = await harvest_journal_host_types(db)
    assert stats["openalex_reserve_stop"] == 1
    assert stats["selected"] == 1
    assert stats["updated"] == 0
    assert built == []


@requires_db
async def test_deal_journals_still_resolve_through_the_run(db, monkeypatch):
    """The issn backfill keeps resolving rows once it is run-wrapped."""
    publisher = Publisher(name="Run Press", openaccess_nl_slug=None)
    db.add(publisher)
    await db.flush()
    deal = Deal(
        publisher_id=publisher.id,
        status="current",
        corresponding_authors_only=False,
        provenance=[],
    )
    db.add(deal)
    await db.flush()
    db.add(DealJournal(deal_id=deal.id, issn="1234-5678", source="jct", needs_curation=False))
    await db.commit()

    async def _lookup(session, issn):
        return issn

    monkeypatch.setattr(issn_backfill, "lookup_issn_l", _lookup)
    stats = await issn_backfill.backfill_deal_issn_l(db)
    assert stats["resolved"] == 1
    row = (
        await db.execute(select(DealJournal).where(DealJournal.issn == "1234-5678"))
    ).scalar_one()
    assert row.issn_l == "1234-5678"
    await _assert_one_completed_run(db, "issn_backfill", "deal")
