"""Per-work funder harvest: OpenAlex works awards -> work_funders.

Every OpenAlex work carries its grants/awards inline (funder id, display
name, award number), so no funder sweep or join is needed: reuse each
work's freshest stored OpenAlex payload when it is recent enough
(enrich's DOI singletons or the nightly stats listing store identical
full payloads) and fetch the rest as single-entity GETs ($0 on OpenAlex,
measured 2026-11-20, unlike the pipe-OR batch filter this replaced),
project awards into work_funders rows, and upsert. Idempotent: reruns
refresh every touched row and prune rows for works whose awards changed
or whose DOI stopped resolving. Committing per chunk follows the
author_ids sweep convention, so an interrupted run simply resumes as a
rerun.
"""

import logging
from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from bibliofabric.openalex import OpenAlexClient
from sqlalchemy import delete, func, or_, select, text, tuple_, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..ingest import IngestSession
from ..models import OpenalexWork, Work, WorkFunder, WorkIdentity
from .common import openalex_budget_ok, openalex_work_payload
from .enrich import fetch_works_by_doi, newest_stored_work_payloads

logger = logging.getLogger(__name__)

#: works per fetch chunk of single-entity GETs (see enrich.fetch_works_by_doi)
WORK_CHUNK = 500
#: asyncpg caps statements at 32,767 binds; rows here have 6 columns
UPSERT_CHUNK = 2_000
#: log progress every N batches
PROGRESS_EVERY = 20

UPSERT_COLS = ("funder_name", "award")


def _award_field(award: Any, name: str) -> Any:
    """One award field: an attribute on the bibliofabric.openalex WorkAward
    model, a key on a plain dict (tests, stored payloads)."""
    return award.get(name) if isinstance(award, dict) else getattr(award, name, None)


def grants_rows(inst_id: int, pure_uuid: str, awards: Sequence[Any] | None) -> list[dict[str, Any]]:
    """work_funders rows from one work's awards; deduped by funder (first
    award wins), entries without a funder id skipped. Awards arrive as
    bibliofabric.openalex WorkAward models, one per fetched work."""
    rows: dict[str, dict[str, Any]] = {}
    for g in awards or []:
        funder_id = str(_award_field(g, "funder_id") or "").rsplit("/", 1)[-1]
        if not funder_id.startswith("F"):
            continue
        rows.setdefault(
            funder_id,
            {
                "institution_id": inst_id,
                "pure_uuid": pure_uuid,
                "funder_openalex_id": funder_id,
                "funder_name": _award_field(g, "funder_display_name"),
                "award": _award_field(g, "funder_award_id"),
            },
        )
    return list(rows.values())


async def _upsert(session: AsyncSession, rows: list[dict[str, Any]]) -> int:
    """Chunked INSERT ... ON CONFLICT DO UPDATE; harvested_at re-stamps
    to now() on every rerun."""
    for at in range(0, len(rows), UPSERT_CHUNK):
        chunk = rows[at : at + UPSERT_CHUNK]
        stmt = pg_insert(cast("Any", WorkFunder.__table__)).values(chunk)
        await session.execute(
            stmt.on_conflict_do_update(
                index_elements=["institution_id", "pure_uuid", "funder_openalex_id"],
                set_={
                    **{c: getattr(stmt.excluded, c) for c in UPSERT_COLS},
                    "harvested_at": text("now()"),
                },
            )
        )
    return len(rows)


async def _prune(session: AsyncSession, works: Sequence[Any], rows: list[dict[str, Any]]) -> int:
    """Drop work_funders rows of this batch's works that the fresh award
    set no longer carries; returns the deleted row count."""
    work_keys = [(w.institution_id, w.pure_uuid) for w in works]
    stmt = delete(WorkFunder).where(
        tuple_(WorkFunder.institution_id, WorkFunder.pure_uuid).in_(work_keys)
    )
    if rows:
        fresh_keys = [(r["institution_id"], r["pure_uuid"], r["funder_openalex_id"]) for r in rows]
        stmt = stmt.where(
            tuple_(
                WorkFunder.institution_id,
                WorkFunder.pure_uuid,
                WorkFunder.funder_openalex_id,
            ).not_in(fresh_keys)
        )
    result = await session.execute(stmt)
    return int(getattr(result, "rowcount", 0) or 0)


async def harvest_work_funders(session: AsyncSession, *, ttl_days: int = 30) -> dict[str, Any]:
    """Upsert work_funders from OpenAlex awards for works with a DOI whose
    funders state is stale. A work counts as fresh when its
    ``works.funders_checked_at`` stamp is within ``ttl_days`` (migration
    0069); fresh works are skipped instead of re-fetched each run. The
    stamp lands per fetched chunk — zero-award works included, right
    after their (empty) upsert/prune — so works OpenAlex reports without
    awards leave the nightly sweep too. Works whose fetch errored stay
    unstamped and retry next run. Idempotent; stats name the sweep's
    shape. Fetched work payloads land in source_records via
    IngestSession (deduped by content hash, merged W-ids included)."""
    stats: dict[str, Any] = {
        "works_with_doi": 0,
        "skipped_fresh": 0,
        "works_attempted": 0,
        "matched_with_grants": 0,
        "rows_upserted": 0,
        "pruned": 0,
        "stored_reused": 0,
    }

    total = await session.scalar(
        select(func.count()).select_from(Work).where(Work.doi_normalized.is_not(None))
    )
    stats["works_with_doi"] = int(total or 0)
    if not total:
        raise RuntimeError("work_funders harvest: zero works with a doi_normalized")

    cutoff = datetime.now(UTC) - timedelta(days=max(ttl_days, 0))
    result = await session.execute(
        select(Work.institution_id, Work.pure_uuid, Work.doi_normalized).where(
            Work.doi_normalized.is_not(None),
            or_(Work.funders_checked_at.is_(None), Work.funders_checked_at < cutoff),
        )
    )
    works = result.all()
    stats["skipped_fresh"] = stats["works_with_doi"] - len(works)
    stats["works_attempted"] = len(works)
    ingest = IngestSession(session)
    await ingest.start_run(
        "openalex",
        "work",
        "work_funders",
        {"via": "single_get_by_doi"},
    )
    if not works:
        logger.info(
            "work_funders harvest: every work with a DOI was checked within %d days",
            ttl_days,
        )
        await ingest.finish_run("completed", dict(stats))
        await session.commit()
        return stats

    client_kwargs: dict[str, Any] = {}
    if api_key := get_settings().openalex_api_key:
        client_kwargs["api_key"] = api_key

    async def _wids_for_batch(batch: Sequence[Any]) -> dict[str, set[str]]:
        """DOI -> candidate W-ids: confirmed OpenAlex identities plus the
        openalex_works store (both key the stored payload copies)."""
        wids: dict[str, set[str]] = defaultdict(set)
        ident = await session.execute(
            select(WorkIdentity.work_id, WorkIdentity.source_pk).where(
                WorkIdentity.source == "openalex",
                WorkIdentity.status == "confirmed",
                WorkIdentity.source_pk.not_like("doi:%"),
                tuple_(WorkIdentity.institution_id, WorkIdentity.work_id).in_(
                    [(w.institution_id, w.pure_uuid) for w in batch]
                ),
            )
        )
        uuid_to_doi = {w.pure_uuid: w.doi_normalized for w in batch}
        for uuid, source_pk in ident.all():
            doi = uuid_to_doi.get(uuid)
            if doi:
                wids[doi].add(source_pk)
        store_rows = await session.execute(
            select(OpenalexWork.doi_normalized, OpenalexWork.w_id).where(
                tuple_(OpenalexWork.institution_id, OpenalexWork.doi_normalized).in_(
                    [(w.institution_id, w.doi_normalized) for w in batch]
                )
            )
        )
        for doi, w_id in store_rows.all():
            if doi:
                wids[doi].add(w_id)
        return wids

    def _usable_stored(payload: Any, harvested_at: datetime) -> bool:
        """A stored payload answers this sweep only while it is within the
        TTL and verifiably an awards-carrying work payload (both stored
        entity types carry the full payload; a missing key means an
        unknown shape, an empty list a known zero)."""
        return (
            harvested_at >= cutoff
            and isinstance(payload, dict)
            and bool(payload.get("id"))
            and "awards" in payload
        )

    fetch_stats: dict[str, int] = {}
    async with OpenAlexClient(**client_kwargs) as client:
        for at in range(0, len(works), WORK_CHUNK):
            if fetch_stats.get("unexpected_singleton_cost"):
                stats["unexpected_singleton_cost"] = fetch_stats["unexpected_singleton_cost"]
                if not await openalex_budget_ok("work_funders", stats):
                    break
            batch = works[at : at + WORK_CHUNK]
            batch_no = at // WORK_CHUNK + 1
            # works in different institutions may share a DOI
            by_doi: dict[str, list[Any]] = defaultdict(list)
            for w in batch:
                by_doi[w.doi_normalized].append(w)
            # Payload reuse (E1): the newest stored copy of each work's
            # OpenAlex payload (enrich singletons or the stats listing)
            # answers the sweep when it is fresh enough; only the rest are
            # GET. Reused payloads are not re-stored — they are already in
            # source_records under the other entity type.
            wids_by_doi = await _wids_for_batch(batch)
            stored = await newest_stored_work_payloads(
                session, sorted({wid for ids in wids_by_doi.values() for wid in ids})
            )
            reuse: dict[str, dict[str, Any]] = {}
            to_fetch: list[str] = []
            for doi in by_doi:
                for wid in wids_by_doi.get(doi, ()):
                    bare = wid.rsplit("/", 1)[-1]
                    if (entry := stored.get(bare)) and _usable_stored(entry[0], entry[1]):
                        reuse[doi] = entry[0]
                        break
                else:
                    to_fetch.append(doi)
            found, errored, _ = (
                await fetch_works_by_doi(client, to_fetch, fetch_stats)
                if to_fetch
                else ({}, set(), None)
            )

            rows: list[dict[str, Any]] = []
            matched = 0
            for doi, payload in reuse.items():
                for w in by_doi.get(doi, ()):
                    work_rows = grants_rows(
                        w.institution_id, w.pure_uuid, payload.get("awards") or []
                    )
                    if work_rows:
                        matched += 1
                    rows.extend(work_rows)
                stats["stored_reused"] += 1
            for doi, award_payload in found.items():
                if award_payload is None or doi in errored:
                    continue
                await ingest.ingest_record(
                    str(getattr(award_payload, "id", "") or f"doi:{doi}"),
                    openalex_work_payload(award_payload),
                )
                for w in by_doi.get(doi, ()):
                    work_rows = grants_rows(
                        w.institution_id, w.pure_uuid, getattr(award_payload, "awards", None)
                    )
                    if work_rows:
                        matched += 1
                    rows.extend(work_rows)

            # Prune only works whose fetch succeeded: a transient error must
            # not wipe known-good rows as "stopped resolving" — and those
            # works keep no stamp, so the next run retries them. Succeeded
            # works (zero-award works included) get stamped here and leave
            # the sweep until the TTL expires.
            prunable = [w for w in batch if w.doi_normalized not in errored]
            try:
                stats["rows_upserted"] += await _upsert(session, rows)
                stats["pruned"] += await _prune(session, prunable, rows)
                stats["matched_with_grants"] += matched
                await session.execute(
                    update(Work)
                    .where(
                        tuple_(Work.institution_id, Work.pure_uuid).in_(
                            [(w.institution_id, w.pure_uuid) for w in prunable]
                        )
                    )
                    .values(funders_checked_at=text("now()"))
                )
                await ingest.commit()
            except Exception as exc:
                raise RuntimeError(f"upsert/prune: doi chunk {batch_no}: {exc}") from exc

            if batch_no % PROGRESS_EVERY == 0:
                logger.info(
                    "harvest_work_funders: chunk %d/%d rows_upserted=%d pruned=%d errors=%d",
                    batch_no,
                    (len(works) + WORK_CHUNK - 1) // WORK_CHUNK,
                    stats["rows_upserted"],
                    stats["pruned"],
                    fetch_stats.get("fetch_errors", 0),
                )
    stats["fetch_errors"] = fetch_stats.get("fetch_errors", 0)
    if fetch_stats.get("unexpected_singleton_cost"):
        stats["unexpected_singleton_cost"] = fetch_stats["unexpected_singleton_cost"]

    stats["distinct_funders"] = await session.scalar(
        select(func.count(func.distinct(WorkFunder.funder_openalex_id)))
    )
    top = (
        await session.execute(
            select(
                WorkFunder.funder_openalex_id,
                func.max(WorkFunder.funder_name).label("name"),
                func.count().label("works"),
            )
            .group_by(WorkFunder.funder_openalex_id)
            .order_by(text("works DESC"))
            .limit(5)
        )
    ).all()
    stats["top_funders"] = [
        {"funder_openalex_id": r.funder_openalex_id, "name": r.name, "works": r.works} for r in top
    ]
    logger.info("harvest_work_funders: %s", stats)
    # Finalize after the last chunk so a mid-run crash cannot leave a
    # "completed" run whose later chunks rolled back.
    final = await ingest.finish_run("completed", dict(stats))
    await session.commit()
    return final
