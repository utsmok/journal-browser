"""Enrich canonical works and resolve them to journals (phase 9).

Ladder per docs/plan-pure-openaire-crossref.md, per work:

1. OpenAlex (bibliofabric.openalex, one single-entity GET per DOI): confirms the DOI
   identity, fills oa_status, and supplies the journal via the work's
   primary source. Singleton GETs bill $0 (measured 2026-11-20:
   x-ratelimit-cost-usd 0; list pages $0.0001, searches $0.001), unlike
   the 50-DOI pipe-OR batch filter this replaced.
2. Crossref (bibliofabric.crossref, env-paced, polite pool): gap fill for DOIs OpenAlex
   does not know; supplies the journal ISSN list.
3. Pure CERIF issn (already on the row from the OAI harvest).

ISSN -> journal resolution always goes through issn_map (any ISSN variant to
ISSN-L) and then journals.issn_l.
"""

import asyncio
import logging
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote

from bibliofabric import ValidationError, attached_request, validate_model
from bibliofabric.exceptions import (
    APIError,
    NetworkError,
    NotFoundError,
    RateLimitError,
    TimeoutError,
)
from bibliofabric.ids import is_doi
from bibliofabric.openalex import Work as OpenAlexWork
from sqlalchemy import exists, func, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..harvest.common import (
    canonical_oa_status,
    normalize_issn,
    openalex_work_payload,
    resolve_issn_l,
)
from ..ingest import IngestSession
from ..models import WORK_IDENTITY_UQ, Journal, SourceRecord, Work, WorkIdentity

logger = logging.getLogger(__name__)

# Singleton GETs bill $0 on OpenAlex (measured 2026-11-20); request
# pacing lives in the bibliofabric client's Limiter (rate limits mapped
# from JB_OPENALEX_MIN_INTERVAL_S, see config.get_settings), so the tier
# caps hold no matter which job builds the client: 0.08 s spacing ≈
# 12 req/s per job, under the keyed free tier's 30 req/s; JB_OPENALEX_MIN_
# INTERVAL_S=0.13 keeps a solo keyless consumer under the anonymous
# 10 req/s cap.
FETCH_CHUNK = 500
CHUNK_PAUSE_S = 0.3
# DOIs per pipe-separated filter on the Crossref ladder (free API, no
# OpenAlex credit pricing). The OpenAlex rungs use single-entity GETs.
BATCH_SIZE = 50


def _chunk(items: list[str], size: int) -> list[list[str]]:
    return [items[i : i + size] for i in range(0, len(items), size)]


async def _get_work_by_doi(client: Any, doi: str, stats: dict[str, int] | None) -> Any:
    """Fetch one work by DOI via OpenAlex's $0 ``works/doi%3A...`` path.

    ``client.works.get(doi)`` requests the same path, but it hides the
    response, and this harvest reads ``x-ratelimit-cost-usd`` from every
    response to catch upstream pricing drift. So the request goes through
    the client directly and the body is validated into a Work here.
    """
    clean = doi.strip().lower()
    for prefix in ("https://doi.org/", "http://doi.org/", "doi:"):
        clean = clean.removeprefix(prefix)
    path = f"works/{quote(f'doi:{clean}', safe='')}"
    response = await client.request("GET", path)
    raw_cost = response.headers.get("x-ratelimit-cost-usd")
    if raw_cost is not None:
        try:
            cost = float(raw_cost)
        except ValueError:
            cost = 0.0
        if cost > 0:
            if stats is None or not stats.get("unexpected_singleton_cost"):
                logger.warning(
                    "openalex DOI singleton %s billed $%s (expected $0); pricing drift detected",
                    clean,
                    raw_cost,
                )
            if stats is not None:
                stats["unexpected_singleton_cost"] = stats.get("unexpected_singleton_cost", 0) + 1
    return validate_model(
        OpenAlexWork,
        response.json(),
        request=attached_request(response),
        response=response,
    )


async def fetch_works_by_doi(
    client: Any, dois: Sequence[str], stats: dict[str, int] | None = None
) -> tuple[dict[str, Any | None], set[str], Exception | None]:
    """One single-entity ``works/doi%3A...`` GET per DOI ($0 on OpenAlex,
    live-verified 2026-11-26), paced by the client's Limiter.

    Returns ({doi: Work-or-None}, errored_dois, first_error). None marks a
    404 miss; any other failure is counted under stats["fetch_errors"],
    isolated to its DOI, and reported via first_error. Any response header
    reporting ``x-ratelimit-cost-usd > 0`` increments
    ``stats["unexpected_singleton_cost"]``. A chunk where every
    lookup failed raises loudly: systemic breakage must not masquerade as
    a clean, empty sweep (and work_funders must not prune on it)."""

    async def one(doi: str) -> tuple[str, Any | None, bool, Exception | None]:
        try:
            return doi, await _get_work_by_doi(client, doi, stats), False, None
        except NotFoundError:
            return doi, None, False, None
        except Exception as exc:
            return doi, None, True, exc

    out: dict[str, Any | None] = {}
    errored: set[str] = set()
    first_error: Exception | None = None
    dois = list(dois)
    for at in range(0, len(dois), FETCH_CHUNK):
        chunk = dois[at : at + FETCH_CHUNK]
        if at:
            await asyncio.sleep(CHUNK_PAUSE_S)
        chunk_failed = 0
        for doi, work, failed, exc in await asyncio.gather(*(one(d) for d in chunk)):
            out[doi] = work
            if failed:
                errored.add(doi)
                chunk_failed += 1
                first_error = first_error or exc
        if chunk_failed == len(chunk):
            raise RuntimeError(
                f"openalex fetch: all {len(chunk)} lookups in chunk failed "
                f"(first error: {first_error!r})"
            ) from first_error
    if stats is not None:
        stats["fetch_errors"] = stats.get("fetch_errors", 0) + len(errored)
    return out, errored, first_error


async def _batch_by_doi_resilient(fetch: Any, chunk: list[str], stats: dict[str, int]) -> dict:
    """fetch(chunk) with API-side rejection isolated to the offending DOI.

    One malformed/unknown-to-the-filter DOI in a 50-DOI batch makes Crossref
    reject the whole request with a 400, which used to fail the entire
    enrichment run. Bisect client-error batches until the bad DOI stands
    alone, then skip + count it. Transient/systemic failures (5xx, 429,
    network, route-level 404) re-raise: retry logic lives upstream.
    Crossref-only: the OpenAlex rungs fetch per entity via
    fetch_works_by_doi."""
    try:
        return await fetch(chunk)
    except (NetworkError, NotFoundError, RateLimitError, TimeoutError):
        raise
    except APIError as exc:
        status = exc.response.status_code if exc.response is not None else None
        if status is None or status >= 500:
            raise
        if len(chunk) == 1:
            logger.warning("enrichment: API rejected doi %s; skipped (%s)", chunk[0], exc)
            stats["dois_rejected"] = stats.get("dois_rejected", 0) + 1
            return {}
        mid = len(chunk) // 2
        found: dict = {}
        for half in (chunk[:mid], chunk[mid:]):
            found.update(await _batch_by_doi_resilient(fetch, half, stats))
        return found


async def _journal_exists(session: AsyncSession, issn_l: str) -> bool:
    return await session.scalar(select(Journal.issn_l).where(Journal.issn_l == issn_l)) is not None


async def _resolve_journal(session: AsyncSession, issns: list[Any]) -> str | None:
    """Any ISSN variant -> issn_map -> journals.issn_l; first hit wins."""
    for raw in issns:
        issn = normalize_issn(str(raw))
        if not issn:
            continue
        issn_l = await resolve_issn_l(session, issn)
        if issn_l and await session.scalar(select(Journal.issn_l).where(Journal.issn_l == issn_l)):
            return issn_l
    return None


async def _confirm_identity(
    session: AsyncSession,
    *,
    institution_id: int,
    source: str,
    source_pk: str,
    work_id: str,
    matched_by: str = "doi",
    confidence: float = 1.0,
) -> None:
    """Insert one confirmed work identity (idempotent per institution)."""
    stmt = (
        pg_insert(WorkIdentity)
        .values(
            institution_id=institution_id,
            source=source,
            source_pk=source_pk,
            work_id=work_id,
            matched_by=matched_by,
            confidence=confidence,
            status="confirmed",
        )
        .on_conflict_do_nothing(constraint=WORK_IDENTITY_UQ)
    )
    await session.execute(stmt)


def _openalex_work_fields(work: Any) -> dict[str, Any]:
    """Extract the fields we keep from one bibliofabric.openalex Work model."""
    fields: dict[str, Any] = {}
    oa = getattr(work, "open_access", None)
    oa_status = canonical_oa_status(getattr(oa, "oa_status", None))
    if oa_status:
        fields["oa_status"] = oa_status
    location = getattr(work, "primary_location", None)
    source = getattr(location, "source", None)
    issn_l = getattr(source, "issn_l", None)
    if issn_l:
        fields["journal_issn_l"] = issn_l
    return fields


async def _works_needing_journal(
    session: AsyncSession, institution_id: int, limit: int | None
) -> list[Work]:
    """One institution's DOI works still lacking a journal, excluding
    recorded OpenAlex misses.

    Re-fetches matched works whose journal stayed unresolved; runs are rare
    and the batch is bounded, so the redundant lookups are accepted.
    """
    recorded_miss = exists(
        select(WorkIdentity.id)
        .where(
            WorkIdentity.institution_id == institution_id,
            WorkIdentity.work_id == Work.pure_uuid,
            WorkIdentity.source == "openalex",
            WorkIdentity.source_pk.like("doi:%"),
        )
        .correlate(Work)
    )
    query = (
        select(Work)
        .where(
            Work.institution_id == institution_id,
            Work.doi_normalized.is_not(None),
            Work.journal_issn_l.is_(None),
            ~recorded_miss,
        )
        .limit(limit)
    )
    return list((await session.execute(query)).scalars().all())


def _location_issns(work: Any) -> list[str]:
    """ISSNs from the journal sources among a work's locations (primary
    first, deduped in order). Repository sources (arXiv, institutional
    repositories) are skipped: a preprint or manuscript copy of a work
    never names the work's journal."""
    out: list[str] = []
    primary = getattr(work, "primary_location", None)
    for loc in [primary, *(getattr(work, "locations", None) or [])]:
        src = getattr(loc, "source", None) if loc is not None else None
        if src is None or getattr(src, "type", None) == "repository":
            continue
        candidates = [src.issn_l, *src.issn]
        for value in candidates:
            if value and str(value) not in out:
                out.append(str(value))
    return out


#: A stored OpenAlex work payload answers a DOI lookup only while it is
#: younger than this; older payloads are re-fetched so upstream journal
#: links still land eventually. The nightly stats listing keeps the home
#: institution's payloads daily-fresh and the weekly wave covers the rest.
STORED_WORK_TTL_DAYS = 7

#: source_records entity types that carry full OpenAlex work payloads
#: (identical PAYLOAD_DROP_KEYS, ingest.py): enrich's DOI singletons and
#: the stats/author-sweep listings.
WORK_PAYLOAD_ENTITIES = ("work", "works_stats")


async def newest_stored_work_payloads(
    session: AsyncSession, wids: Sequence[str]
) -> dict[str, tuple[dict[str, Any], datetime]]:
    """Newest stored OpenAlex work payload per W-id across both entity
    types ({source_pk: (payload, harvested_at)}). Shared by the stages
    that need a work payload (enrich, work_funders): they check the age
    and the fields they need themselves before trusting a payload.
    """
    if not wids:
        return {}
    stmt = (
        select(SourceRecord.source_pk, SourceRecord.payload, SourceRecord.harvested_at)
        .where(
            SourceRecord.source == "openalex",
            SourceRecord.entity_type.in_(WORK_PAYLOAD_ENTITIES),
            SourceRecord.source_pk.in_(wids),
        )
        .ext(distinct_on(SourceRecord.source_pk))
        .order_by(
            SourceRecord.source_pk,
            SourceRecord.harvested_at.desc(),
            SourceRecord.id.desc(),
        )
    )
    rows = (await session.execute(stmt)).all()
    return {row.source_pk: (row.payload, row.harvested_at) for row in rows}


async def _works_for_refresh(
    session: AsyncSession, institution_id: int, limit: int | None
) -> list[Work]:
    """Every DOI work of the institution, matched or not, for full
    refreshes (`--refresh-matched`): upstream dedup merges move canonical
    OpenAlex ids and re-tag stored fields, so already-matched works need
    re-confirmation too."""
    query = (
        select(Work)
        .where(
            Work.institution_id == institution_id,
            Work.doi_normalized.is_not(None),
        )
        .order_by(Work.pure_uuid)
        .limit(limit)
    )
    return list((await session.execute(query)).scalars().all())


async def _mark_openalex_miss(
    session: AsyncSession, institution_id: int, doi: str, work_uuid: str
) -> None:
    """Record a 404 so the Crossref pass only sees true gaps."""
    stmt = (
        pg_insert(WorkIdentity)
        .values(
            institution_id=institution_id,
            source="openalex",
            source_pk=f"doi:{doi}",
            work_id=work_uuid,
            matched_by="doi",
            confidence=None,  # missing = no evidence, not zero confidence
            status="missing",
        )
        .on_conflict_do_nothing(constraint=WORK_IDENTITY_UQ)
    )
    await session.execute(stmt)


async def enrich_openalex(
    session: AsyncSession,
    institution_id: int,
    limit: int | None = None,
    *,
    refresh_matched: bool = False,
) -> dict[str, int]:
    """Single-entity DOI lookups; confirm identities + resolve journals
    from OpenAlex.

    Singleton GETs bill $0 while list/filter pages cost credits (measured
    2026-11-20), so each DOI gets its own GET instead of a 50-DOI pipe
    filter (whose single malformed DOI used to poison the whole batch).
    Every call in this stage is a singleton GET, so it runs ungated: the
    daily-budget reserve (`openalex_budget_ok`) stays on the credit-priced
    listing and search stages.
    `refresh_matched` widens the selection from
    journal-less works to every DOI work of the institution.

    Payload reuse (E1): a confirmed identity's newest stored OpenAlex
    payload (entity 'work' or 'works_stats') answers the DOI lookup when
    it is fresh (STORED_WORK_TTL_DAYS) and carries the fields this rung
    reads; only the remaining DOIs are GET. Reused payloads are not
    re-stored — they are already in source_records under the other
    entity type.
    """
    from bibliofabric.openalex import OpenAlexClient

    works = (
        await _works_for_refresh(session, institution_id, limit)
        if refresh_matched
        else await _works_needing_journal(session, institution_id, limit)
    )
    stats = {"works": len(works), "matched": 0, "journal_resolved": 0, "stored_reused": 0}
    if not works:
        return stats

    client_kwargs: dict[str, Any] = {}
    if get_api_key := getattr(_settings(), "openalex_api_key", ""):
        client_kwargs["api_key"] = get_api_key
    by_doi: dict[str, Work] = {w.doi_normalized: w for w in works if w.doi_normalized is not None}
    # W-id per DOI from confirmed identities: the key into the stored
    # payload store for works a previous run already matched.
    wid_rows = await session.execute(
        select(WorkIdentity.work_id, WorkIdentity.source_pk).where(
            WorkIdentity.institution_id == institution_id,
            WorkIdentity.source == "openalex",
            WorkIdentity.status == "confirmed",
            WorkIdentity.source_pk.not_like("doi:%"),
            WorkIdentity.work_id.in_([w.pure_uuid for w in works]),
        )
    )
    wid_by_uuid = dict(wid_rows.all())
    doi_wid = {doi: wid_by_uuid.get(w.pure_uuid) for doi, w in by_doi.items()}
    cutoff = datetime.now(UTC) - timedelta(days=STORED_WORK_TTL_DAYS)
    ingest = IngestSession(session)
    await ingest.start_run(
        "openalex",
        "work",
        "enrichment",
        {"via": "single_get_by_doi", "refresh": refresh_matched},
        institution_id=institution_id,
    )
    fetch_stats: dict[str, int] = {}
    async with OpenAlexClient(**client_kwargs) as client:
        dois = sorted(by_doi)
        for at in range(0, len(dois), FETCH_CHUNK):
            chunk = dois[at : at + FETCH_CHUNK]
            stored = await newest_stored_work_payloads(
                session, [wid for wid in (doi_wid[d] for d in chunk) if wid]
            )
            reused: dict[str, OpenAlexWork] = {}
            to_fetch: list[str] = []
            for doi in chunk:
                entry = stored.get(wid) if (wid := doi_wid.get(doi)) else None
                if (
                    entry is not None
                    and entry[1] >= cutoff
                    and isinstance(entry[0], dict)
                    and entry[0].get("id")
                    and "primary_location" in entry[0]
                    and "open_access" in entry[0]
                ):
                    try:
                        reused[doi] = OpenAlexWork.model_validate(entry[0])
                        continue
                    except ValidationError:
                        logger.warning(
                            "openalex enrichment: stored payload %s failed validation; fetching",
                            wid,
                        )
                to_fetch.append(doi)
            found, errored, first_error = (
                await fetch_works_by_doi(client, to_fetch, fetch_stats)
                if to_fetch
                else ({}, set(), None)
            )
            if errored:
                logger.warning(
                    "openalex enrichment: %d/%d lookups failed this chunk (first: %r); "
                    "affected DOIs left untouched",
                    len(errored),
                    len(chunk),
                    first_error,
                )
            for doi in chunk:
                ut = by_doi[doi]
                work = reused.get(doi)
                if work is None:
                    work = found.get(doi)
                if work is None:
                    if doi not in errored:
                        await _mark_openalex_miss(session, institution_id, doi, ut.pure_uuid)
                    continue
                if doi in reused:
                    stats["stored_reused"] += 1
                else:
                    await ingest.ingest_record(
                        str(getattr(work, "id", "") or f"doi:{doi}"),
                        openalex_work_payload(work),
                    )
                fields = _openalex_work_fields(work)
                primary_linked = bool(fields.get("journal_issn_l"))
                # FK guard: ut_works.journal_issn_l -> journals.issn_l. OpenAlex
                # can cite a journal this DB has not ingested; drop the link
                # (counted) instead of failing the whole chunk at flush.
                if fields.get("journal_issn_l") and not await _journal_exists(
                    session, fields["journal_issn_l"]
                ):
                    logger.warning(
                        "openalex enrichment: journal %s not ingested; link dropped (doi=%s)",
                        fields.pop("journal_issn_l"),
                        doi,
                    )
                    stats["journal_fk_skipped"] = stats.get("journal_fk_skipped", 0) + 1
                for name, value in fields.items():
                    setattr(ut, name, value)
                if doi not in reused:
                    # Reused payloads are already stored (under the other
                    # entity type); only fetched ones get a copy here.
                    await ingest.ingest_record(
                        str(getattr(work, "id", "") or f"doi:{doi}"),
                        openalex_work_payload(work),
                    )
                await _confirm_identity(
                    session,
                    institution_id=institution_id,
                    source="openalex",
                    source_pk=str(getattr(work, "id", "") or ""),
                    work_id=ut.pure_uuid,
                )
                stats["matched"] += 1
                if fields.get("journal_issn_l"):
                    stats["journal_resolved"] += 1
                elif not primary_linked and (
                    issn_l := await _resolve_journal(session, _location_issns(work))
                ):
                    # Primary location had no journal; a journal source in
                    # any other location (e.g. the journal's own landing
                    # page) still counts. A primary journal that is not
                    # ingested yet gets no stand-in: the work stays
                    # unresolved and a later run retries it.
                    ut.journal_issn_l = issn_l
                    stats["journal_resolved"] += 1
            await ingest.commit()
    stats.update(fetch_stats)
    # Finalize once, after the last chunk: a mid-run crash must not leave a
    # "completed" run whose later chunks were rolled back.
    await ingest.finish_run("completed", dict(stats))
    await session.commit()
    return stats


def _settings() -> Any:
    from ..config import get_settings

    return get_settings()


async def _works_for_crossref(
    session: AsyncSession, institution_id: int, limit: int | None
) -> list[Work]:
    """Works with a DOI, no crossref identity, and no successful OpenAlex match.

    OpenAlex 'missing' rows carry source_pk='doi:<doi>' and are NOT counted
    as matches, so true OpenAlex gaps still reach Crossref.
    """
    no_openalex = ~exists(
        select(WorkIdentity.id)
        .where(
            WorkIdentity.institution_id == institution_id,
            WorkIdentity.work_id == Work.pure_uuid,
            WorkIdentity.source == "openalex",
            WorkIdentity.source_pk.not_like("doi:%"),
        )
        .correlate(Work)
    )
    query = (
        select(Work)
        .where(
            Work.institution_id == institution_id,
            Work.doi_normalized.is_not(None),
            no_openalex,
            ~exists(
                select(WorkIdentity.id)
                .where(
                    WorkIdentity.institution_id == institution_id,
                    WorkIdentity.work_id == Work.pure_uuid,
                    WorkIdentity.source == "crossref",
                )
                .correlate(Work)
            ),
        )
        .limit(limit)
    )
    return list((await session.execute(query)).scalars().all())


async def enrich_crossref(
    session: AsyncSession, institution_id: int, limit: int | None = None
) -> dict[str, int]:
    """Gap fill: DOIs OpenAlex missed -> Crossref; journal via ISSN list."""
    from bibliofabric.crossref import CrossrefClient

    works = await _works_for_crossref(session, institution_id, limit)
    stats = {"works": len(works), "matched": 0, "journal_resolved": 0}
    if not works:
        return stats

    by_doi: dict[str, Work] = {w.doi_normalized: w for w in works if w.doi_normalized is not None}
    # Crossref rejects a whole filter batch over one malformed DOI, and
    # batch_get_by_doi refuses to send such a batch: skip them up front.
    malformed = sorted(d for d in by_doi if not is_doi(d))
    if malformed:
        logger.warning("crossref enrichment: skipped %d malformed DOIs", len(malformed))
        stats["dois_rejected"] = len(malformed)
        for doi in malformed:
            del by_doi[doi]
    ingest = IngestSession(session)
    await ingest.start_run(
        "crossref",
        "work",
        "enrichment",
        {"via": "batch_get_by_doi"},
        institution_id=institution_id,
    )
    async with CrossrefClient(mailto=_settings().contact_email) as client:
        for chunk in _chunk(list(by_doi), BATCH_SIZE):
            found = await _batch_by_doi_resilient(client.works.batch_get_by_doi, chunk, stats)
            for key, work in found.items():
                ut = by_doi.get(key)
                if ut is None:
                    continue
                payload = work.model_dump(mode="json")
                await ingest.ingest_record(f"doi:{ut.doi_normalized}", payload)
                await _confirm_identity(
                    session,
                    institution_id=institution_id,
                    source="crossref",
                    source_pk=f"doi:{ut.doi_normalized}",
                    work_id=ut.pure_uuid,
                )
                stats["matched"] += 1
                issns = list(getattr(work, "issn", None) or [])
                if issn_l := await _resolve_journal(session, issns):
                    ut.journal_issn_l = issn_l
                    stats["journal_resolved"] += 1
            await ingest.commit()
    await ingest.finish_run("completed", dict(stats))
    await session.commit()
    return stats


async def resolve_journals_cerif(
    session: AsyncSession, institution_id: int, limit: int | None = None
) -> dict[str, int]:
    """Final ladder rung: Pure CERIF issn -> journal, for still-unresolved works."""
    query = (
        select(Work)
        .where(
            Work.institution_id == institution_id,
            Work.journal_issn_l.is_(None),
            Work.cerif_issn.is_not(None),
        )
        .limit(limit)
    )
    works = (await session.execute(query)).scalars().all()
    stats = {"works": len(works), "journal_resolved": 0}
    for ut in works:
        if issn_l := await _resolve_journal(session, [ut.cerif_issn]):
            ut.journal_issn_l = issn_l
            stats["journal_resolved"] += 1
    await session.commit()
    return stats


async def enrichment_summary(session: AsyncSession) -> dict[str, Any]:
    """Acceptance metrics: DOI fill + journal resolution rates."""
    total, with_doi, with_journal, doi_works_with_journal = (
        await session.execute(
            select(
                func.count(),
                func.count(Work.doi_normalized),
                func.count(Work.journal_issn_l),
                select(func.count())
                .select_from(Work)
                .where(
                    Work.doi_normalized.is_not(None),
                    Work.journal_issn_l.is_not(None),
                )
                .scalar_subquery(),
            )
        )
    ).one()
    return {
        "works": total,
        "with_doi": with_doi,
        "doi_fill": round(with_doi / total, 3) if total else None,
        "with_journal": with_journal,
        "doi_works_with_journal": round(doi_works_with_journal / with_doi, 3) if with_doi else None,
    }
