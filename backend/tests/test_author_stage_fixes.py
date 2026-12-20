"""Author-stage fixes: C6 multi-institution coverage (backfill + roster
ingest), C7 keyless sweep degradation, E7 incremental pure-author
backfill (watermark, no-rewrite of unchanged records, gap pickup), its
harvest_runs row (O1), and the --no-sweeps cache-epoch bump (O2)."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from jobs.backfill_pure_authors import backfill_pure_work_authors, run_all
from jobs.ingest_authors import run_all as ingest_run_all
from sqlalchemy import select

from conftest import requires_db
from journal_browser.harvest.author_ids import resolve_author_ids, sweep_author_works
from journal_browser.harvest.authors import SourceData
from journal_browser.ingest import content_hash
from journal_browser.models import (
    AuthorIdentity,
    CacheEpoch,
    HarvestRun,
    SourceRecord,
    Work,
    WorkPureAuthor,
)

FIXTURES = Path(__file__).parent / "fixtures"
XML = json.loads((FIXTURES / "pure_export_records.json").read_text())

T0 = datetime(2026, 1, 1, tzinfo=UTC)
T1 = T0 + timedelta(days=10)

FULL_UUID = "46a63e16-5680-45ff-a9a3-4edc78159aa7"
GAP_UUID = "5f3a1c02-8a41-4d3f-9d3e-2c2f55f57c10"
MINIMAL_UUID = "1b2e9d44-22c2-4a44-9e03-0d59c6611b3f"

TWO_AUTHORS_XML = (
    "<Publication><Authors>"
    '<Author><Person id="openaire_cris_persons/p-a"><PersonName>'
    "<FamilyNames>One</FamilyNames><FirstNames>Ann</FirstNames>"
    "</PersonName></Person></Author>"
    '<Author><Person id="openaire_cris_persons/p-b"><PersonName>'
    "<FamilyNames>Two</FamilyNames><FirstNames>Bob</FirstNames>"
    "</PersonName></Person></Author>"
    "</Authors></Publication>"
)


async def _run(db, entity_type, inst, **kw):
    kw.setdefault("config_fingerprint", "test")
    run = HarvestRun(source="pure", entity_type=entity_type, institution_id=inst.id, **kw)
    db.add(run)
    await db.flush()
    return run


async def _land(db, run, pk, payload, *, harvested_at):
    db.add(
        SourceRecord(
            source="pure",
            entity_type=run.entity_type,
            source_pk=pk,
            payload=payload,
            content_hash=content_hash(payload),
            harvest_run_id=run.id,
            harvested_at=harvested_at,
        )
    )


def _cerif_authors(n: int) -> list[dict]:
    return [{"person_id": f"openaire_cris_persons/p-{i}"} for i in range(n)]


def _work(db, inst, run, uuid):
    db.add(
        Work(
            institution_id=inst.id,
            pure_uuid=uuid,
            title=f"Work {uuid}",
            norm_title=f"work {uuid}",
            year=2026,
            first_seen_run=run.id,
            last_seen_run=run.id,
        )
    )


async def _edges(db, uuid) -> set[str]:
    rows = (
        (await db.execute(select(WorkPureAuthor).where(WorkPureAuthor.work_pure_uuid == uuid)))
        .scalars()
        .all()
    )
    return {row.person_uuid for row in rows}


async def _backfill_runs(db, inst) -> list[HarvestRun]:
    return (
        (
            await db.execute(
                select(HarvestRun)
                .where(
                    HarvestRun.source == "pure",
                    HarvestRun.entity_type == "work_pure_authors",
                    HarvestRun.institution_id == inst.id,
                )
                .order_by(HarvestRun.id)
            )
        )
        .scalars()
        .all()
    )


@requires_db
async def test_backfill_incremental_watermark(db, institution_factory):
    """E7: the first pass is a full pass that records a watermark; an
    unchanged store re-parses nothing; a record landed after the watermark
    is re-derived; --full re-parses everything."""
    inst = await institution_factory(code="ut")
    run0 = await _run(db, "work_cerif_full", inst)
    await _land(
        db,
        run0,
        FULL_UUID,
        {"metadata_xml": XML["full"], "cerif": {"authors": _cerif_authors(3)}},
        harvested_at=T0,
    )
    _work(db, inst, run0, FULL_UUID)
    await db.commit()

    stats = await backfill_pure_work_authors(db, inst)
    assert stats["cerif_records"] == 1 and stats["edges"] == 3
    assert await _edges(db, FULL_UUID) == {"p-a", "p-b", "p-ext"}
    runs = await _backfill_runs(db, inst)
    assert [run.status for run in runs] == ["completed"]
    assert runs[0].stats["watermark"]["harvested_at"] == T0.isoformat()
    assert runs[0].stats["stored_versions"] == 1

    # Unchanged store: the incremental pass re-parses nothing, rewrites no
    # edges, and stays completed with the same watermark.
    stats2 = await backfill_pure_work_authors(db, inst)
    assert stats2["cerif_records"] == 0 and stats2["edges"] == 0
    assert await _edges(db, FULL_UUID) == {"p-a", "p-b", "p-ext"}
    runs = await _backfill_runs(db, inst)
    assert runs[-1].stats["cerif_records"] == 0
    assert runs[-1].stats["watermark"] == runs[0].stats["watermark"]

    # A newer full-author version landed after the watermark: re-derived.
    run1 = await _run(db, "work_cerif_full", inst)
    await _land(
        db,
        run1,
        FULL_UUID,
        {"metadata_xml": TWO_AUTHORS_XML, "cerif": {"authors": _cerif_authors(2)}},
        harvested_at=T1,
    )
    await db.commit()
    stats3 = await backfill_pure_work_authors(db, inst)
    assert stats3["cerif_records"] == 1 and stats3["edges"] == 2
    assert await _edges(db, FULL_UUID) == {"p-a", "p-b"}

    # --full ignores the watermark and re-parses everything stored.
    stats4 = await backfill_pure_work_authors(db, inst, full=True)
    assert stats4["cerif_records"] == 1 and stats4["edges"] == 2


@requires_db
async def test_backfill_picks_up_work_that_landed_after_its_record(db, institution_factory):
    """E7 gap rule: a cerif record processed while its works row did not
    exist yet gets its edges on the next pass once the work appears, and
    converges instead of re-qualifying; a work whose record has no authors
    never re-qualifies."""
    inst = await institution_factory(code="ut")
    run0 = await _run(db, "work_cerif_full", inst)
    await _land(
        db,
        run0,
        GAP_UUID,
        {"metadata_xml": XML["full"], "cerif": {"authors": _cerif_authors(3)}},
        harvested_at=T0,
    )
    await _land(
        db,
        run0,
        MINIMAL_UUID,
        {"metadata_xml": XML["minimal"], "cerif": {"authors": []}},
        harvested_at=T0,
    )
    await db.commit()

    stats = await backfill_pure_work_authors(db, inst)
    assert stats["works_with_authors"] == 1 and stats["edges"] == 0
    run_row = (await _backfill_runs(db, inst))[-1]
    assert run_row.stats["watermark"]["harvested_at"] == T0.isoformat()

    run1 = await _run(db, "work_cerif_full", inst)
    _work(db, inst, run1, GAP_UUID)  # updated_at now > the watermark
    await db.commit()

    stats2 = await backfill_pure_work_authors(db, inst)
    assert stats2["gap_works"] == 1 and stats2["cerif_records"] == 1
    assert stats2["edges"] == 3
    assert await _edges(db, GAP_UUID) == {"p-a", "p-b", "p-ext"}

    # Converged: edges exist, so the next pass re-parses nothing.
    stats3 = await backfill_pure_work_authors(db, inst)
    assert stats3["cerif_records"] == 0 and stats3["gap_works"] == 0


@requires_db
async def test_backfill_and_roster_cover_every_hosted_institution(db, institution_factory):
    """C6: run_all with no institution covers every hosted institution —
    edges and harvest_runs rows land per institution."""
    ut = await institution_factory(code="ut")
    rug = await institution_factory(code="rug")
    run_ut = await _run(db, "work_cerif_full", ut)
    await _land(
        db,
        run_ut,
        FULL_UUID,
        {"metadata_xml": XML["full"], "cerif": {"authors": _cerif_authors(3)}},
        harvested_at=T0,
    )
    _work(db, ut, run_ut, FULL_UUID)
    run_rug = await _run(db, "work_cerif_full", rug)
    await _land(
        db,
        run_rug,
        GAP_UUID,
        {"metadata_xml": TWO_AUTHORS_XML, "cerif": {"authors": _cerif_authors(2)}},
        harvested_at=T0,
    )
    _work(db, rug, run_rug, GAP_UUID)
    await db.commit()

    stats = await run_all(db)
    assert set(stats) == {"ut", "rug"}
    assert stats["ut"]["edges"] == 3 and stats["rug"]["edges"] == 2
    ut_rows = (
        (await db.execute(select(WorkPureAuthor).where(WorkPureAuthor.institution_id == ut.id)))
        .scalars()
        .all()
    )
    rug_rows = (
        (await db.execute(select(WorkPureAuthor).where(WorkPureAuthor.institution_id == rug.id)))
        .scalars()
        .all()
    )
    assert len(ut_rows) == 3 and len(rug_rows) == 2
    assert len(await _backfill_runs(db, ut)) == 1
    assert len(await _backfill_runs(db, rug)) == 1

    # One named institution: only that one runs.
    stats = await run_all(db, "rug")
    assert set(stats) == {"rug"}


@requires_db
async def test_roster_ingest_covers_every_hosted_institution(db, institution_factory, monkeypatch):
    """C6: the nightly roster ingest defaults to all hosted institutions,
    one authors run row per institution."""
    ut = await institution_factory(code="ut")
    rug = await institution_factory(code="rug")
    await db.commit()

    async def _local(_session, _institution):
        return SourceData()

    monkeypatch.setattr("jobs.ingest_authors.fetch_local_source", _local)
    stats = await ingest_run_all(db)
    assert set(stats) == {"ut", "rug"}
    runs = (
        (
            await db.execute(
                select(HarvestRun).where(
                    HarvestRun.source == "local", HarvestRun.entity_type == "authors"
                )
            )
        )
        .scalars()
        .all()
    )
    assert {run.institution_id for run in runs} == {ut.id, rug.id}


@requires_db
async def test_author_sweep_skips_when_no_openalex_key(db, institution_factory):
    """C7: without an API key the priced sweep degrades to a skipped
    return (the gather, cascade and rebuild still run) instead of raising
    mid-stage after gather landed its delta."""
    inst = await institution_factory(code="ut")
    stats = await sweep_author_works(None, db, inst, ["A5038098443"], sweep_budget=10)
    assert stats["queried_authors"] == 0
    assert "no OpenAlex API key" in stats["skipped"]


@requires_db
async def test_resolve_completes_keyless(db, institution_factory):
    """C7 end to end: a keyless resolve with sweeps on still runs the
    cascade and the rebuild — only the priced sweep reports a skip."""
    from test_identity import _identity_fixture

    inst = await _identity_fixture(db, institution_factory)
    await db.commit()

    stats = await resolve_author_ids(db, inst, run_sweeps=True)
    await db.commit()

    assert stats["matched"] == 10  # the cascade ran
    assert "no OpenAlex API key" in stats["sweeps"]["author_works"]["skipped"]
    assert stats["sweeps"]["gather"]["todo"] == 0  # $0 gather ran, nothing to fetch
    assert isinstance(stats["sweeps"]["projection"], dict)  # rebuild ran
    rows = (await db.execute(select(AuthorIdentity))).scalars().all()
    assert rows, "identity rows must be committed despite the keyless sweep skip"


@requires_db
async def test_resolve_no_sweeps_bumps_cache_epoch(db, institution_factory):
    """O2: the --no-sweeps identity commit invalidates the cache epoch;
    no IngestSession runs on that path to do it."""
    inst = await institution_factory(code="ut")
    await resolve_author_ids(db, inst, run_sweeps=False)
    await db.commit()
    before_ts = await db.scalar(select(CacheEpoch.bumped_at).where(CacheEpoch.id == 1))
    assert before_ts is not None  # the first resolve above already bumped once

    await resolve_author_ids(db, inst, run_sweeps=False)
    await db.commit()
    db.expire_all()  # the identity map holds the row from the first read
    after_ts = await db.scalar(select(CacheEpoch.bumped_at).where(CacheEpoch.id == 1))
    assert after_ts > before_ts


@requires_db
async def test_last_swept_reads_completed_author_sweep_batches(db, institution_factory):
    """A restarted sweep knows whom it reached: only completed batch runs
    count, and an author in two batches carries the newer finish."""
    from journal_browser.harvest.author_ids import _last_swept

    inst = await institution_factory(code="ut")
    for status, finished, authors in (
        ("completed", T0, ["A1", "A2"]),
        ("completed", T0 + timedelta(days=1), ["A2"]),
        ("superseded", T0 + timedelta(days=2), ["A3"]),
    ):
        db.add(
            HarvestRun(
                source="openalex",
                entity_type="works_stats",
                institution_id=inst.id,
                status=status,
                config_fingerprint="x",
                stats={"authors": authors},
                finished_at=finished,
            )
        )
    await db.commit()
    assert await _last_swept(db, inst.id) == {"A1": T0, "A2": T0 + timedelta(days=1)}
