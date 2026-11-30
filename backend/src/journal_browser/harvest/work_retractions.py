"""Per-DOI retraction confirmation: Crossref -> work_retractions.

OpenAlex flags retracted works on its store rows (``is_retracted``) but
names no notice. This sweep re-checks each flagged DOI against Crossref,
whose ``updated-by`` records carry the retraction notice DOIs (the
publisher's Crossmark entry and, separately, the Retraction Watch
record). The derived row stores Crossref's verdict, the first notice
DOI (the publisher's entry wins), and how the two sources compare.
Disagreement keeps the OpenAlex flag and never deletes anything. The
raw Crossref work payload lands in source_records, so every notice
stays retrievable. Idempotent via the ``checked_at`` TTL; a Crossref
error leaves the DOI unstamped and retries next run.
"""

import logging
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from bibliofabric.crossref import CrossrefClient
from bibliofabric.exceptions import NotFoundError
from sqlalchemy import Integer, bindparam, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..ingest import IngestSession
from ..models import WorkRetraction

logger = logging.getLogger(__name__)

#: rows per upsert chunk
UPSERT_CHUNK = 2_000
#: DOIs per committing batch
BATCH_SIZE = 100

#: DOIs of the store rows OpenAlex flags as retracted, whose check is
#: missing or stale.
_ELIGIBLE_SQL = text(
    """
    SELECT DISTINCT s.doi_normalized
    FROM openalex_works s
    WHERE s.doi_normalized IS NOT NULL
      AND s.is_retracted
      AND NOT EXISTS (
          SELECT 1 FROM work_retractions r
          WHERE r.doi = s.doi_normalized
            AND r.checked_at >= :cutoff
      )
    ORDER BY 1
    LIMIT :max_dois
    """
).bindparams(bindparam("max_dois", type_=Integer))


def notice_doi_of(work: Any) -> str | None:
    """The first retraction-notice DOI of a Crossref work; the
    publisher's (Crossmark) notice wins over the Retraction Watch
    record, first-listed order breaks the rest."""
    notices = list(getattr(work, "retractions", None) or [])
    if not notices:
        return None
    publisher = [n for n in notices if (getattr(n, "source", None) or "") != "retraction-watch"]
    return (publisher or notices)[0].doi


def agreement_of(crossref_flag: bool | None) -> str:
    """How OpenAlex and Crossref compare; the sweep only selects DOIs
    OpenAlex already flags, so the OpenAlex side is always true."""
    if crossref_flag is None:
        return "crossref_missing"
    return "confirmed" if crossref_flag else "openalex_only"


async def _upsert(session: AsyncSession, rows: list[dict[str, Any]]) -> int:
    """Chunked INSERT ... ON CONFLICT DO UPDATE; checked_at re-stamps to
    now() on every rerun."""
    for at in range(0, len(rows), UPSERT_CHUNK):
        chunk = rows[at : at + UPSERT_CHUNK]
        stmt = pg_insert(cast("Any", WorkRetraction.__table__)).values(chunk)
        await session.execute(
            stmt.on_conflict_do_update(
                index_elements=["doi"],
                set_={
                    "openalex_is_retracted": stmt.excluded.openalex_is_retracted,
                    "crossref_is_retracted": stmt.excluded.crossref_is_retracted,
                    "notice_doi": stmt.excluded.notice_doi,
                    "agreement": stmt.excluded.agreement,
                    "checked_at": text("now()"),
                },
            )
        )
    return len(rows)


async def harvest_work_retractions(
    session: AsyncSession, *, ttl_days: int = 30, limit: int | None = None
) -> dict[str, Any]:
    """Check every OpenAlex-flagged retracted DOI against Crossref and
    upsert work_retractions. Idempotent; stats name the sweep's shape.
    Crossref work payloads land in source_records via IngestSession."""
    stats: dict[str, Any] = {
        "dois_eligible": 0,
        "dois_attempted": 0,
        "confirmed": 0,
        "openalex_only": 0,
        "crossref_missing": 0,
        "rows_upserted": 0,
        "fetch_errors": 0,
    }

    cutoff = datetime.now(UTC) - timedelta(days=max(ttl_days, 0))
    dois = list(
        (await session.execute(_ELIGIBLE_SQL, {"cutoff": cutoff, "max_dois": limit})).scalars()
    )
    stats["dois_eligible"] = len(dois)
    ingest = IngestSession(session)
    await ingest.start_run("crossref", "retraction", "work_retractions", {"via": "works_get"})
    if not dois:
        logger.info(
            "work_retractions harvest: every flagged DOI was checked within %d days",
            ttl_days,
        )
        await ingest.finish_run("completed", dict(stats))
        await session.commit()
        return stats

    batch_rows: list[dict[str, Any]] = []
    async with CrossrefClient(mailto=get_settings().contact_email) as client:
        for batch_no, at in enumerate(range(0, len(dois), BATCH_SIZE), start=1):
            batch = dois[at : at + BATCH_SIZE]
            errored = 0
            for doi in batch:
                try:
                    work = await client.works.get(doi)
                except NotFoundError:
                    crossref_flag = None
                except Exception:
                    # A transient failure must not store a wrong verdict;
                    # the unstamped DOI retries on the next run.
                    errored += 1
                    continue
                else:
                    crossref_flag = bool(work.is_retracted)
                    await ingest.ingest_record(f"doi:{doi}", work.model_dump(mode="json"))
                stats["dois_attempted"] += 1
                agreement = agreement_of(crossref_flag)
                stats[agreement] += 1
                batch_rows.append(
                    {
                        "doi": doi,
                        "openalex_is_retracted": True,
                        "crossref_is_retracted": crossref_flag,
                        "notice_doi": notice_doi_of(work) if crossref_flag is not None else None,
                        "agreement": agreement,
                    }
                )
            try:
                stats["rows_upserted"] += await _upsert(session, batch_rows)
                await ingest.commit()
            except Exception as exc:
                raise RuntimeError(f"upsert: crossref batch {batch_no}: {exc}") from exc
            batch_rows.clear()
            if errored:
                stats["fetch_errors"] += errored
                logger.warning(
                    "work_retractions harvest: batch %d: %d DOIs errored, left unstamped",
                    batch_no,
                    errored,
                )
    logger.info("harvest_work_retractions: %s", stats)
    final = await ingest.finish_run("completed", dict(stats))
    await session.commit()
    return final
