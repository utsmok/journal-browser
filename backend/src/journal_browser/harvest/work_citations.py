"""Per-DOI citation-count harvest: OpenCitations COCI -> work_citation_counts.

Fills the citation counts of works with a DOI that have no OpenAlex
store row (their rows would otherwise show 0). The OpenCitations Index
API answers one GET per DOI with no key and a documented pace of 3
requests per second, which the client settings apply. Idempotent: a DOI
with a ``work_citation_counts`` row checked within the TTL is skipped,
and each processed DOI is stamped when its chunk commits, so an
interrupted run resumes as a rerun. Fetched counts land in
source_records through IngestSession before the derived rows upsert.
"""

import logging
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from bibliofabric.opencitations import OpenCitationsClient
from sqlalchemy import Integer, bindparam, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..ingest import IngestSession
from ..models import WorkCitationCount

logger = logging.getLogger(__name__)

#: works per upsert chunk (asyncpg caps statements at 32,767 binds)
UPSERT_CHUNK = 2_000
#: DOIs per committing batch: one stamp transaction per batch
BATCH_SIZE = 500

#: DOIs of the canonical works population whose institution has no
#: OpenAlex store row for them, and whose count row is missing or stale.
_ELIGIBLE_SQL = text(
    """
    SELECT DISTINCT w.doi_normalized
    FROM works w
    WHERE w.doi_normalized IS NOT NULL
      AND w.retired_at IS NULL
      AND NOT EXISTS (
          SELECT 1 FROM openalex_works s
          WHERE s.institution_id = w.institution_id
            AND s.doi_normalized = w.doi_normalized
      )
      AND NOT EXISTS (
          SELECT 1 FROM work_citation_counts c
          WHERE c.doi = w.doi_normalized
            AND c.checked_at >= :cutoff
      )
    ORDER BY 1
    LIMIT :max_dois
    """
).bindparams(bindparam("max_dois", type_=Integer))


async def _upsert(session: AsyncSession, rows: list[dict[str, Any]]) -> int:
    """Chunked INSERT ... ON CONFLICT DO UPDATE; checked_at re-stamps to
    now() on every rerun."""
    for at in range(0, len(rows), UPSERT_CHUNK):
        chunk = rows[at : at + UPSERT_CHUNK]
        stmt = pg_insert(cast("Any", WorkCitationCount.__table__)).values(chunk)
        await session.execute(
            stmt.on_conflict_do_update(
                index_elements=["doi"],
                set_={
                    "citation_count": stmt.excluded.citation_count,
                    "checked_at": text("now()"),
                },
            )
        )
    return len(rows)


async def harvest_work_citations(
    session: AsyncSession, *, ttl_days: int = 30, limit: int | None = None
) -> dict[str, Any]:
    """Upsert work_citation_counts for DOI'd works without an OpenAlex
    store row whose count is stale or missing. Zero counts are stored
    like any other answer: the API cannot distinguish an uncited work
    from an unknown DOI, and a stored zero keeps both out of the sweep
    until the TTL expires. Idempotent; stats name the sweep's shape.
    Fetched counts land in source_records via IngestSession."""
    stats: dict[str, Any] = {
        "dois_eligible": 0,
        "dois_attempted": 0,
        "cited": 0,
        "rows_upserted": 0,
        "fetch_errors": 0,
    }

    cutoff = datetime.now(UTC) - timedelta(days=max(ttl_days, 0))
    dois = list(
        (await session.execute(_ELIGIBLE_SQL, {"cutoff": cutoff, "max_dois": limit})).scalars()
    )
    stats["dois_eligible"] = len(dois)
    ingest = IngestSession(session)
    await ingest.start_run("opencitations", "citation_count", "work_citations", {"via": "index"})
    if not dois:
        logger.info(
            "work_citations harvest: every eligible DOI was checked within %d days",
            ttl_days,
        )
        await ingest.finish_run("completed", dict(stats))
        await session.commit()
        return stats

    batch_rows: list[dict[str, Any]] = []
    async with OpenCitationsClient(mailto=get_settings().contact_email) as client:
        for batch_no, at in enumerate(range(0, len(dois), BATCH_SIZE), start=1):
            batch = dois[at : at + BATCH_SIZE]
            errored: set[str] = set()
            for doi in batch:
                try:
                    count = await client.index.citation_count(f"doi:{doi}")
                except Exception:
                    # A transient failure must not store a wrong count;
                    # the unstamped DOI retries on the next run.
                    errored.add(doi)
                    continue
                stats["dois_attempted"] += 1
                stats["cited"] += 1 if count > 0 else 0
                await ingest.ingest_record(f"doi:{doi}", {"citation_count": count})
                batch_rows.append({"doi": doi, "citation_count": count})
            try:
                stats["rows_upserted"] += await _upsert(session, batch_rows)
                await ingest.commit()
            except Exception as exc:
                raise RuntimeError(f"upsert: opencitations batch {batch_no}: {exc}") from exc
            batch_rows.clear()
            if errored:
                stats["fetch_errors"] += len(errored)
                logger.warning(
                    "work_citations harvest: batch %d: %d/%d DOIs errored, left unstamped",
                    batch_no,
                    len(errored),
                    len(batch),
                )
            if batch_no % 20 == 0:
                logger.info(
                    "harvest_work_citations: batch %d/%d rows=%d errors=%d",
                    batch_no,
                    (len(dois) + BATCH_SIZE - 1) // BATCH_SIZE,
                    stats["rows_upserted"],
                    stats["fetch_errors"],
                )
    logger.info("harvest_work_citations: %s", stats)
    # Finalize after the last batch so a mid-run crash cannot leave a
    # "completed" run whose later batches rolled back.
    final = await ingest.finish_run("completed", dict(stats))
    await session.commit()
    return final
