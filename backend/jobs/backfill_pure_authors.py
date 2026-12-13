"""Backfill work_pure_authors from already-stored CERIF publication records.

Bootstrap step "pure-authors" (after pure-cerif, before author-ids);
nightly in the refresh wave. Sole owner of work_pure_authors: the weekly
cerif stream's live write landed truncated edges that this job overwrote
the same night anyway (the stream truncates author identity; the stored
work_cerif_full export versions carry every author's person id and are
preferred here).

Incremental: resumes from the watermark of the last completed run
(harvest_runs.stats, no migration) and parses only records landed since.
Works whose rows appeared after that watermark while their edges are
missing (a cerif record can precede its works row) are picked up too,
gated on the record's stored cerif author list so works with legitimately
no authors never re-qualify. Commits per slice, so a crash loses at most
one slice and the freshness panel sees every pass. --full re-parses
everything: after extraction-code changes or for repairs.

Covers every hosted institution unless --institution names one, like
resolve_author_ids and harvest_author_orcid.

uv run python jobs/backfill_pure_authors.py [--institution rug] [--full]
"""

import asyncio
import json
import logging
import time
from datetime import datetime
from typing import Any

from sqlalchemy import exists, select, update
from sqlalchemy.dialects.postgresql import distinct_on as pg_distinct_on
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.common import resolve_institution, run_harvest
from journal_browser.harvest.pure.cerif import publication_contributors
from journal_browser.harvest.pure.entities import parse_metadata_xml
from journal_browser.harvest.pure.store import store_pure_work_authors
from journal_browser.harvest.pure.xmlrecords import pure_uuid_for
from journal_browser.models import HarvestRun, SourceRecord, Work, WorkPureAuthor
from journal_browser.queries import get_active_institutions

logger = logging.getLogger(__name__)

SOURCE = "pure"
ENTITY = "work_pure_authors"
FULL_ENTITY = "work_cerif_full"
STREAM_ENTITY = "work_cerif"
#: Records parsed + stored per commit.
SLICE = 200


async def _resume_watermark(session, institution_id: int) -> tuple[datetime, int] | None:
    """(harvested_at, id) cursor of the newest completed run that recorded
    one. Only completed runs qualify: a failed run's stats carry the error,
    so its committed slices are re-parsed by the next pass (idempotent
    full-replace per work)."""
    run = await session.scalar(
        select(HarvestRun)
        .where(
            HarvestRun.source == SOURCE,
            HarvestRun.entity_type == ENTITY,
            HarvestRun.institution_id == institution_id,
            HarvestRun.status == "completed",
            HarvestRun.stats["watermark"].astext.is_not(None),
        )
        .order_by(HarvestRun.finished_at.desc(), HarvestRun.id.desc())
        .limit(1)
    )
    if run is None:
        return None
    wm = run.stats["watermark"]
    return datetime.fromisoformat(wm["harvested_at"]), int(wm["id"])


async def _latest_versions(session, institution_id: int) -> dict[str, Any]:
    """Latest stored cerif version per Pure uuid, full-author export rows
    winning over the stream's truncated ones (the version rule of
    iter_latest_publication_xml, on the cheap columns only: payloads are
    fetched per slice for the survivors)."""
    stmt = (
        select(
            SourceRecord.entity_type,
            SourceRecord.source_pk,
            SourceRecord.harvested_at,
            SourceRecord.id,
        )
        .ext(pg_distinct_on(SourceRecord.entity_type, SourceRecord.source_pk))
        .join(HarvestRun, HarvestRun.id == SourceRecord.harvest_run_id)
        .where(
            SourceRecord.source == SOURCE,
            SourceRecord.entity_type.in_((FULL_ENTITY, STREAM_ENTITY)),
            HarvestRun.institution_id == institution_id,
        )
        .order_by(
            SourceRecord.entity_type,
            SourceRecord.source_pk,
            SourceRecord.harvested_at.desc(),
            SourceRecord.id.desc(),
        )
    )
    best: dict[str, Any] = {}
    for row in (await session.execute(stmt)).all():
        uuid = pure_uuid_for(row.source_pk)
        current = best.get(uuid)
        if current is None or (
            current.entity_type != FULL_ENTITY and row.entity_type == FULL_ENTITY
        ):
            best[uuid] = row
    return best


async def _works_missing_edges(session, institution_id: int, since: datetime) -> set[str]:
    """Works created or updated after ``since`` whose edge rows are absent:
    the cerif-before-works-row gap the nightly full pass used to cover."""
    stmt = select(Work.pure_uuid).where(
        Work.institution_id == institution_id,
        Work.updated_at > since,
        ~exists(
            select(WorkPureAuthor.work_pure_uuid).where(
                WorkPureAuthor.institution_id == institution_id,
                WorkPureAuthor.work_pure_uuid == Work.pure_uuid,
            )
        ),
    )
    return set((await session.execute(stmt)).scalars())


async def _has_stored_authors(session, rows: list[Any]) -> list[Any]:
    """Survivors whose stored record carries a non-empty cerif author list
    (the same fields the live path read, no XML parse needed): works with
    legitimately no authors must not re-qualify as gaps every night. A
    record whose cerif block is missing or authorless parsed as authorless
    once already; --full is the repair path for parser drift."""
    if not rows:
        return []
    stored = dict(
        (
            await session.execute(
                select(
                    SourceRecord.id,
                    SourceRecord.payload.op("->")("cerif").op("->")("authors"),
                ).where(SourceRecord.id.in_([row.id for row in rows]))
            )
        ).all()
    )
    return [row for row in rows if stored.get(row.id)]


async def _backfill_body(ingest, session, institution, watermark, full) -> dict[str, Any]:
    started = time.monotonic()
    iid = institution.id
    best = await _latest_versions(session, iid)
    todo = [
        row
        for row in best.values()
        if full or watermark is None or (row.harvested_at, row.id) > watermark
    ]
    todo_ids = {row.id for row in todo}
    gaps = 0
    if not full and watermark is not None:
        missing = await _works_missing_edges(session, iid, watermark[0])
        gap_rows = await _has_stored_authors(
            session, [best[uuid] for uuid in missing if uuid in best]
        )
        gap_rows = [row for row in gap_rows if row.id not in todo_ids]
        gaps = len(gap_rows)
        todo += gap_rows
    todo.sort(key=lambda row: (row.harvested_at, row.id))
    stats: dict[str, Any] = {
        "stored_versions": len(best),
        "cerif_records": len(todo),
        "gap_works": gaps,
        "works_with_authors": 0,
        "edges": 0,
        "parse_failures": 0,
    }
    cursor = watermark
    for start in range(0, len(todo), SLICE):
        slice_rows = todo[start : start + SLICE]
        payloads = dict(
            (
                await session.execute(
                    select(
                        SourceRecord.id,
                        SourceRecord.payload.op("->>")("metadata_xml"),
                    ).where(SourceRecord.id.in_([row.id for row in slice_rows]))
                )
            ).all()
        )
        for row in slice_rows:
            root = parse_metadata_xml(payloads.get(row.id))
            if root is None:
                await ingest.record_parse_failure(
                    {"source_pk": row.source_pk, "reason": "metadata_xml missing or unparsable"}
                )
                continue
            authors = publication_contributors(root, "Author")
            if not authors:
                continue
            stats["works_with_authors"] += 1
            stats["edges"] += await store_pure_work_authors(
                session,
                pure_uuid_for(row.source_pk),
                authors,
                institution_id=iid,
            )
        # The cursor never moves backwards (gap rows can sit below the
        # resume watermark): edges and cursor commit together, so a crash
        # resumes after the last committed slice.
        row = slice_rows[-1]
        candidate = (row.harvested_at, row.id)
        if cursor is None or candidate > cursor:
            cursor = candidate
        stats["watermark"] = {"harvested_at": cursor[0].isoformat(), "id": cursor[1]}
        await session.execute(
            update(HarvestRun).where(HarvestRun.id == ingest.run_id).values(stats=dict(stats))
        )
        await ingest.commit()
    if cursor is not None:
        # Nothing to parse is a pass too: keep the resume point on the
        # newest completed run.
        stats["watermark"] = {"harvested_at": cursor[0].isoformat(), "id": cursor[1]}
    stats["seconds"] = round(time.monotonic() - started, 1)
    logger.info("backfill pure work authors[%s]: %s", institution.code, stats)
    return stats


async def backfill_pure_work_authors(session, institution, *, full: bool = False) -> dict:
    """Extract + store pure authorship edges for the institution's stored
    cerif publications: everything since the last completed run's
    watermark, or all of it with ``full``."""
    watermark = None if full else await _resume_watermark(session, institution.id)
    return await run_harvest(
        SOURCE,
        ENTITY,
        f"inst:{institution.code}",
        {"mode": "full" if full else "incremental"},
        lambda ingest: _backfill_body(ingest, session, institution, watermark, full),
        session,
        institution_id=institution.id,
    )


async def run_all(session, code: str | None = None, *, full: bool = False) -> dict:
    """One institution by code, or every hosted one (the resolver's and
    ORCID sync's default)."""
    if code:
        institutions = [await resolve_institution(session, code)]
    else:
        institutions = await get_active_institutions(session)
    stats = {}
    for institution in institutions:
        stats[institution.code or str(institution.id)] = await backfill_pure_work_authors(
            session, institution, full=full
        )
    return stats


async def main(code: str | None = None, full: bool = False) -> None:
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        stats = await run_all(session, code, full=full)
    await engine.dispose()
    print(json.dumps(stats))


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--institution", default=None, help="institution code (default: all)")
    parser.add_argument(
        "--full",
        action="store_true",
        help="re-parse every stored cerif record (after extraction-code changes)",
    )
    args = parser.parse_args()
    asyncio.run(main(args.institution, args.full))
