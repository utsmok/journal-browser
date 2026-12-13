"""Canonical publisher resolution from the OpenAlex lineage hierarchy.

Distinct source host organizations (~16k ids: publisher P-ids and
institution I-ids) resolve through the OpenAlex publisher hierarchy to
their root publisher's display name. Results cache in openalex_publishers
(one row per attempted id, failures included) so re-runs fetch only
unknown ids, then journals.publisher_canonical backfills from the cache.
Hosts that are institutions, missing, or unfetchable keep the journal's
own publisher_name.
"""

import logging
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from bibliofabric.openalex import OpenAlexClient
from sqlalchemy import delete, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import OpenalexPublisher, SourceRecord
from .common import openalex_budget_ok, run_harvest
from .follow import journals_write_lock
from .openalex_journals import payload_dict

logger = logging.getLogger(__name__)


#: Cached lineage rows older than this re-fetch on the next run, so an
#: upstream lineage change (a new parent publisher, a renamed root) lands
#: within a month instead of never: harvest_publishers otherwise fetches
#: only ids without a cache row.
CACHE_TTL_DAYS = 30

#: Latest source payload per journal -> cached lineage root -> canonical
#: name; journals without a resolvable host keep their own name (the
#: service's COALESCE fallback). IS DISTINCT FROM avoids rewriting rows
#: whose canonical is already correct (idempotent re-runs).
BACKFILL_SQL = text(
    """
    WITH latest AS (
        SELECT DISTINCT ON (sr.source_pk)
               sr.source_pk, sr.payload->>'host_organization' AS host_org
        FROM source_records sr
        WHERE sr.source = 'openalex' AND sr.entity_type = 'sources'
        ORDER BY sr.source_pk, sr.harvested_at DESC
    )
    UPDATE journals j
    SET publisher_canonical = op.canonical_name
    FROM latest l
    JOIN openalex_publishers op
      ON op.openalex_id = split_part(l.host_org, '/', -1)
     AND op.canonical_name IS NOT NULL
     AND op.canonical_name <> ''
    WHERE j.openalex_id = l.source_pk
      AND j.publisher_canonical IS DISTINCT FROM op.canonical_name
    """
)


def host_pk(host_org: str | None) -> str:
    """'https://openalex.org/P4310319808' -> 'P4310319808'."""
    return (host_org or "").rsplit("/", 1)[-1]


def canonical_from_lineage(lineage: Any) -> str | None:
    """OpenAlex lineage is [self, ..., root]; the root is the canonical
    publisher. None without a lineage (failed/missing fetch)."""
    if not lineage:
        return None
    return host_pk(lineage[-1])


async def distinct_host_orgs(session: AsyncSession) -> list[str | None]:
    rows = await session.execute(
        select(SourceRecord.payload.op("->>")("host_organization").label("host"))
        .where(SourceRecord.entity_type == "sources")
        .distinct()
    )
    return list(rows.scalars())


def _rows_for(
    payloads: dict[str, dict[str, Any] | None], names: dict[str, str | None]
) -> list[dict[str, Any]]:
    """One openalex_publishers row per attempted id; a None payload marks
    an id absent from the response (NULL lineage). harvest_publishers
    drops those rows after a week so they are retried on a later run."""
    rows = []
    for pid, payload in payloads.items():
        payload = payload or {}
        lineage = [host_pk(x) for x in payload.get("lineage") or []]
        canonical_id = canonical_from_lineage(lineage)
        rows.append(
            {
                "openalex_id": pid,
                "display_name": payload.get("display_name"),
                "lineage": lineage or None,
                "canonical_id": canonical_id,
                "canonical_name": names.get(canonical_id or "") or None,
                "fetched_at": datetime.now(UTC),
            }
        )
    return rows


async def _store(session: AsyncSession, rows: list[dict[str, Any]]) -> None:
    # Chunked: asyncpg rejects statements with > 32767 bind parameters
    # (~10k publisher rows x 6 columns).
    for i in range(0, len(rows), 4000):
        chunk = rows[i : i + 4000]
        stmt = pg_insert(OpenalexPublisher).values(chunk)
        await session.execute(
            stmt.on_conflict_do_update(
                index_elements=["openalex_id"],
                set_={
                    "display_name": stmt.excluded.display_name,
                    "lineage": stmt.excluded.lineage,
                    "canonical_id": stmt.excluded.canonical_id,
                    "canonical_name": stmt.excluded.canonical_name,
                    "fetched_at": text("now()"),
                },
            )
        )


async def _fetch(client: OpenAlexClient, ids: list[str]) -> dict[str, dict[str, Any] | None]:
    """Batched lookups through bibliofabric; ids absent from the response
    map to None (404s are normal for some publisher entities)."""
    if not ids:
        return {}
    found = await client.publishers.batch_get(ids)
    return {
        pid: payload_dict(entity) if (entity := found.get(pid)) is not None else None for pid in ids
    }


async def backfill_canonical(session: AsyncSession) -> int:
    """Set journals.publisher_canonical from the latest source payload's
    host organization via the lineage cache; returns updated row count."""
    result = cast(CursorResult[Any], await session.execute(BACKFILL_SQL))
    return result.rowcount or 0


async def cache_publishers(
    session: AsyncSession,
    client: OpenAlexClient,
    p_ids: list[str],
    stats: dict[str, Any] | None = None,
) -> dict[str, int]:
    """Fetch + cache the lineage rows for publisher ids without one.

    Non-publisher ids (institution I-ids) never fetch: they only 404.
    Ids already cached are skipped unless their row is older than
    CACHE_TTL_DAYS, so re-runs fetch new ids and stale rows, and the
    main fetch is budget-gated like the root fetch. Ids absent from a
    pipe-filter response land as NULL-lineage rows
    (harvest_publishers drops those after a week so they are retried).
    Root publishers referenced by a fetched lineage but never seen
    themselves are fetched too, so every lineage row carries a name.
    Returns {"fetched": n, "failed": m}; a caller's stats dict (when
    given) receives the budget-gate marker."""
    cache_names: dict[str, str | None] = {}
    cache_at: dict[str, datetime | None] = {}
    todo = sorted(p for p in set(p_ids) if str(p).startswith("P"))
    if not todo:
        # Institution ids (I...) and other non-publishers only 404 here.
        return {"fetched": 0, "failed": 0}
    for row in (await session.execute(select(OpenalexPublisher))).scalars():
        cache_names[row.openalex_id] = row.display_name
        cache_at[row.openalex_id] = row.fetched_at
    ttl_cutoff = datetime.now(UTC) - timedelta(days=CACHE_TTL_DAYS)
    todo = [
        p
        for p in todo
        if p not in cache_names or (cached_at := cache_at.get(p)) is None or cached_at < ttl_cutoff
    ]
    if not todo:
        return {"fetched": 0, "failed": 0}
    if not await openalex_budget_ok("publishers", stats):
        return {"fetched": 0, "failed": 0}
    payloads = await _fetch(client, todo)
    roots = {
        pid
        for p in payloads.values()
        if p and (pid := canonical_from_lineage(p.get("lineage"))) is not None
    }
    need = sorted(roots - payloads.keys() - cache_names.keys())
    if need and await openalex_budget_ok("publishers roots", stats):
        payloads.update(await _fetch(client, need))
    names: dict[str, str | None] = dict(cache_names)
    names.update({pid: (p or {}).get("display_name") for pid, p in payloads.items()})
    await _store(session, _rows_for(payloads, names))
    return {
        "fetched": sum(1 for p in payloads.values() if p),
        "failed": sum(1 for p in payloads.values() if not p),
    }


async def harvest_publishers(session: AsyncSession) -> dict[str, int]:
    """Resolve + cache every distinct source host organization's lineage,
    then backfill journals.publisher_canonical. Idempotent: ids without a
    cache row are fetched, and cached rows older than CACHE_TTL_DAYS
    re-fetch so upstream lineage changes land. Ids absent from a
    pipe-filter response land as NULL-lineage rows; those are retried
    once they are older than a week, so an upstream response that
    silently dropped ids cannot poison the cache forever."""

    async def body(ingest: Any) -> dict[str, int]:
        # NULL-lineage rows past a week: drop them so they re-enter todo.
        stale = cast(
            CursorResult[Any],
            await session.execute(
                delete(OpenalexPublisher).where(
                    OpenalexPublisher.lineage.is_(None),
                    OpenalexPublisher.fetched_at < datetime.now(UTC) - timedelta(days=7),
                )
            ),
        )
        retried = stale.rowcount or 0
        hosts = await distinct_host_orgs(session)
        p_ids = sorted({hpk for h in hosts if (hpk := host_pk(h)).startswith("P")})
        cached = {
            row.openalex_id: row.fetched_at
            for row in (await session.execute(select(OpenalexPublisher))).scalars()
        }
        ttl_cutoff = datetime.now(UTC) - timedelta(days=CACHE_TTL_DAYS)
        todo = [p for p in p_ids if p not in cached or cached[p] is None or cached[p] < ttl_cutoff]
        stats = {
            "host_orgs": len(hosts),
            "publisher_ids": len(p_ids),
            "fetched": 0,
            "failed": 0,
            "journals_updated": 0,
            "retried_stale": retried,
        }
        if todo:
            # Publisher lookups are pipe-filter batches: a list-class, credit-
            # priced request, so the budget reserve gates each fetch round.
            if not await openalex_budget_ok("publishers", stats):
                return stats
            client_kwargs: dict[str, Any] = {}
            if api_key := get_settings().openalex_api_key:
                client_kwargs["api_key"] = api_key
            async with OpenAlexClient(**client_kwargs) as client:
                fetched = await cache_publishers(session, client, p_ids, stats)
            stats["fetched"] = fetched["fetched"]
            stats["failed"] = fetched["failed"]
        await journals_write_lock(session)
        result = cast(CursorResult[Any], await session.execute(BACKFILL_SQL))
        stats["journals_updated"] = result.rowcount or 0
        logger.info("harvest_publishers: %s", stats)
        return stats

    # The run close bumps the cache epoch (IngestSession.finish_run), so a
    # changed publisher_canonical reaches the serving cache.
    return await run_harvest("openalex", "publishers", "lineage", {}, body, session)
