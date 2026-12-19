"""Per-work OpenAIRE relation harvest: Graph links -> openaire_work_links.

For every confirmed OpenAIRE work identity whose work carries a DOI and
whose links were never fetched or are older than the TTL, the Graph
/research-products/links route answers the relations of that DOI's
record (source_pid filter). Each relation target's identifiers become
one row per (relation, scheme, pid) — a funding project's grant, another
version of the work, a dataset. Idempotent: each fetched work replaces
its rows and stamps openaire_work_facts.links_fetched_at when its batch
commits, works without relations included, and rows of works whose
identity is no longer confirmed are pruned at the start of every run.
"""

import logging
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from bibliofabric.openaire import LinksFilters, OpenAireClient
from sqlalchemy import Integer, bindparam, delete, func, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..ingest import IngestSession
from ..models import OpenaireWorkFacts, OpenaireWorkLink

logger = logging.getLogger(__name__)

#: link rows per upsert chunk (asyncpg caps statements at 32,767 binds)
UPSERT_CHUNK = 2_000
#: works per committing batch: one stamp transaction per batch
BATCH_SIZE = 200
#: relation targets fetched per work at most (a work links to a handful;
#: the cap bounds one pathological record)
PER_WORK_LIMIT = 100
#: Session-level advisory lock key for a whole run (cited_works.acquire_run_lock):
#: a second run exits instead of doubling the OpenAIRE request rate.
RUN_LOCK_KEY = 7_340_004

#: Confirmed OpenAIRE identities with a DOI whose links were never fetched
#: or were fetched before the TTL cutoff. The stamp lives on the facts row,
#: so a work with no relations is not fetched again on every run.
_ELIGIBLE_SQL = text(
    """
    SELECT w.institution_id, w.pure_uuid, w.doi_normalized, f.source_pk
    FROM openaire_work_facts f
    JOIN works w
      ON w.institution_id = f.institution_id AND w.pure_uuid = f.pure_uuid
    WHERE f.institution_id = :iid
      AND w.doi_normalized IS NOT NULL
      AND w.retired_at IS NULL
      AND (f.links_fetched_at IS NULL OR f.links_fetched_at < :cutoff)
      -- EXISTS, not a join: a work can hold several confirmed identities.
      AND EXISTS (
          SELECT 1 FROM work_identity i
          WHERE i.institution_id = w.institution_id AND i.work_id = w.pure_uuid
            AND i.source = 'openaire' AND i.status = 'confirmed'
      )
    ORDER BY f.links_fetched_at NULLS FIRST, w.pure_uuid
    LIMIT :max_works
    """
).bindparams(bindparam("max_works", type_=Integer))

#: Rows of works without a confirmed OpenAIRE identity leave the table.
_PRUNE_SQL = text(
    """
    DELETE FROM openaire_work_links l
    WHERE l.institution_id = :iid
      AND NOT EXISTS (
        SELECT 1 FROM work_identity i
        WHERE i.institution_id = l.institution_id
          AND i.work_id = l.pure_uuid
          AND i.source = 'openaire' AND i.status = 'confirmed'
    )
    """
)


def _target_key(scheme: str | None, pid: str) -> str:
    return f"{scheme}:{pid}" if scheme else pid


async def _upsert(session: AsyncSession, rows: list[dict[str, Any]]) -> int:
    for at in range(0, len(rows), UPSERT_CHUNK):
        chunk = rows[at : at + UPSERT_CHUNK]
        stmt = pg_insert(cast("Any", OpenaireWorkLink.__table__)).values(chunk)
        await session.execute(
            stmt.on_conflict_do_update(
                index_elements=["institution_id", "pure_uuid", "relation", "target_key"],
                set_={
                    "source_pk": stmt.excluded.source_pk,
                    "target_pid": stmt.excluded.target_pid,
                    "target_pid_scheme": stmt.excluded.target_pid_scheme,
                    "target_type": stmt.excluded.target_type,
                    "fetched_at": text("now()"),
                },
            )
        )
    return len(rows)


async def harvest_openaire_links(
    session: AsyncSession, institution, *, ttl_days: int = 90, limit: int | None = None
) -> dict[str, Any]:
    """Upsert openaire_work_links for confirmed-identity DOI'd works whose
    rows are stale or missing, and prune rows of unconfirmed works.
    Idempotent; stats name the sweep's shape."""
    stats: dict[str, Any] = {
        "works_eligible": 0,
        "works_attempted": 0,
        "rows_upserted": 0,
        "fetch_errors": 0,
        "pruned": 0,
    }

    stats["pruned"] = cast(
        CursorResult[Any], await session.execute(_PRUNE_SQL, {"iid": institution.id})
    ).rowcount
    await session.commit()

    cutoff = datetime.now(UTC) - timedelta(days=max(ttl_days, 0))
    works = (
        await session.execute(
            _ELIGIBLE_SQL, {"cutoff": cutoff, "max_works": limit, "iid": institution.id}
        )
    ).all()
    stats["works_eligible"] = len(works)

    ingest = IngestSession(session)
    await ingest.start_run(
        "openaire", "links", "openaire_links", {"via": "links-route"}, institution.id
    )
    if not works:
        logger.info("openaire_links: every eligible work was refreshed within %d days", ttl_days)
        await ingest.finish_run("completed", dict(stats))
        await session.commit()
        return stats

    async with OpenAireClient(mailto=get_settings().contact_email) as client:
        for batch_no, at in enumerate(range(0, len(works), BATCH_SIZE), start=1):
            batch = works[at : at + BATCH_SIZE]
            # Keyed by the table's PK: the route can list one target twice.
            batch_rows: dict[tuple[str, str, str], dict[str, Any]] = {}
            fetched: list[str] = []
            errored = 0
            last_error = None
            for inst_id, pure_uuid, doi, oa_id in batch:
                try:
                    relations = [
                        r
                        async for r in client.research_products.iterate_relations(
                            # The route matches a bare DOI; "doi:<doi>" answers nothing.
                            LinksFilters(source_pid=doi),
                            limit=PER_WORK_LIMIT,
                        )
                    ]
                except Exception as exc:
                    # An unstamped work retries on the next run.
                    errored += 1
                    last_error = f"{type(exc).__name__}: {exc}"[:200]
                    continue
                stats["works_attempted"] += 1
                fetched.append(pure_uuid)
                for rel in relations:
                    rel_name = (rel.rel_type.name if rel.rel_type else None) or "unknown"
                    target = rel.target
                    if target is None:
                        continue
                    for ident in target.identifiers:
                        pid = ident.id
                        if not pid:
                            continue
                        key = _target_key(ident.id_scheme, pid)
                        batch_rows[(pure_uuid, rel_name, key)] = {
                            "institution_id": inst_id,
                            "pure_uuid": pure_uuid,
                            "source_pk": oa_id,
                            "relation": rel_name,
                            "target_pid": pid,
                            "target_pid_scheme": ident.id_scheme,
                            "target_type": target.type,
                            "target_key": key,
                        }
            try:
                if fetched:
                    # A refresh replaces the work's rows, so dropped relations go.
                    await session.execute(
                        delete(OpenaireWorkLink).where(
                            OpenaireWorkLink.institution_id == institution.id,
                            OpenaireWorkLink.pure_uuid.in_(fetched),
                        )
                    )
                    await session.execute(
                        update(OpenaireWorkFacts)
                        .where(
                            OpenaireWorkFacts.institution_id == institution.id,
                            OpenaireWorkFacts.pure_uuid.in_(fetched),
                        )
                        .values(links_fetched_at=func.now())
                    )
                stats["rows_upserted"] += await _upsert(session, list(batch_rows.values()))
                await ingest.commit()
            except Exception as exc:
                raise RuntimeError(f"upsert: openaire links batch {batch_no}: {exc}") from exc
            if errored:
                stats["fetch_errors"] += errored
                logger.warning(
                    "openaire_links: batch %d: %d/%d works errored, left unstamped",
                    batch_no,
                    errored,
                    len(batch),
                )
            if stats["fetch_errors"] > stats["works_attempted"]:
                # Most fetches failing means a broken token or route, not bad
                # records: fail the run so the wave alerts instead of grinding on.
                stats["error"] = last_error
                await ingest.finish_run("failed", dict(stats))
                await session.commit()
                raise RuntimeError(
                    f"openaire_links: {stats['fetch_errors']} of "
                    f"{stats['fetch_errors'] + stats['works_attempted']} fetches errored; "
                    f"last: {last_error}"
                )
            if batch_no % 10 == 0:
                logger.info("openaire_links: batch %d: %s", batch_no, stats)

    logger.info("openaire_links: %s", stats)
    final = await ingest.finish_run("completed", dict(stats))
    await session.commit()
    return final
