"""Institution-scoped works search on OpenAlex's servers.

The user types a topic; the backend runs bibliofabric's
``works.search_scoped`` filtered to the institution's OpenAlex id (the
embedding-based ``semantic`` scope, or the ``title_and_abstract`` keyword
scope as fallback) and maps the results onto the stored ``openalex_works``
rows by OpenAlex id and DOI. A scoped search costs 10 OpenAlex credits, so
the router gates on the daily budget reserve (the ``harvest.common``
helper; the import-linter contract keeps services from importing harvest)
and the trimmed result page caches in ``semantic_search_cache`` with a
TTL. The bibliofabric client defaults pace the semantic scope at its
1 request/second upstream cap for the whole process.
"""

import asyncio
import hashlib
import logging
from datetime import UTC, datetime
from typing import Any

from bibliofabric.exceptions import AuthError, BibliofabricError, RateLimitError
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from ...config import get_settings
from ...identifiers import normalize_doi
from ...models import (
    Deal,
    DealInstitution,
    DealJournal,
    Institution,
    Journal,
    OpenalexWork,
    Publisher,
    SemanticSearchCache,
    Work,
)
from ..deal_coverage import deal_institution_join, dj_scope

logger = logging.getLogger(__name__)

#: Cached result pages older than this are misses; one OpenAlex day.
CACHE_TTL_SECONDS = 86400

#: Semantic scope returns at most 50 results upstream.
MAX_RESULTS = 50

_FALLBACK_SCOPE = "title_and_abstract"

_OPENALEX_LISTS_URL = "https://docs.openalex.org/how-to-use-the-api/get-lists-of-entities"

_client: Any | None = None
_client_lock = asyncio.Lock()


async def _get_client() -> Any:
    """Process-wide OpenAlexClient; the default settings pace the semantic
    scope at its 1 request/second upstream cap. The api key rides along
    when settings carry one."""
    global _client
    async with _client_lock:
        if _client is None:
            from bibliofabric.openalex import OpenAlexClient

            kwargs: dict[str, Any] = {}
            if key := get_settings().openalex_api_key:
                kwargs["api_key"] = key
            _client = OpenAlexClient(**kwargs)
        return _client


def normalize_query(q: str) -> str:
    """Stable cache key form: collapsed whitespace, case-folded."""
    return " ".join(q.split()).casefold()


def query_hash(q: str) -> str:
    return hashlib.sha256(normalize_query(q).encode("utf-8")).hexdigest()


def _bare_id(openalex_url: str | None) -> str | None:
    """Bare W-id from the API's full URL form."""
    if not openalex_url:
        return None
    return openalex_url.rsplit("/", 1)[-1] or None


def _unavailable(
    q: str,
    scope: str,
    *,
    budget_exhausted: bool = False,
    reason: str | None = None,
) -> dict[str, Any]:
    """An available=False response body; the frontend shows the reason."""
    return {
        "query": q,
        "scope": scope,
        "fallback_used": False,
        "available": False,
        "budget_exhausted": budget_exhausted,
        "reason": reason,
        "cached": False,
        "total": None,
        "unmapped": 0,
        "items": [],
        "journals": [],
        "attribution": {
            "source": "openalex",
            "url": _OPENALEX_LISTS_URL,
            "caveat_codes": ["openalex-semantic-search"],
        },
    }


def _attribution() -> dict[str, Any]:
    return {
        "source": "openalex",
        "url": _OPENALEX_LISTS_URL,
        "caveat_codes": ["openalex-semantic-search"],
    }


async def scoped_work_search(
    session: AsyncSession,
    institution: Institution,
    q: str,
    *,
    budget_ok: bool,
    limit: int = 20,
) -> dict[str, Any]:
    """Search the institution's works for one topic query.

    ``budget_ok`` arrives from the router because the budget helper lives
    under harvest/ and services may not import it. A fresh cache hit is
    served even when the budget is spent; otherwise a spent budget ends
    the request with a clear message and no upstream call.
    """
    scope_used = "semantic"
    if not institution.openalex_id:
        return _unavailable(
            q,
            scope_used,
            reason="The institution has no OpenAlex id yet; the nightly stats harvest "
            "resolves it. Try again after the next harvest run.",
        )

    key = query_hash(q)
    cached = await _read_cache(session, institution.id, key, "semantic")
    if cached is not None:
        return await _respond(session, institution, q, scope_used, cached, cached_hit=True)

    if not budget_ok:
        return _unavailable(
            q,
            scope_used,
            budget_exhausted=True,
            reason="The daily OpenAlex budget is spent, so no new search could be "
            "started. The budget resets at 00:00 UTC.",
        )

    client = await _get_client()
    filters = {"institutions.id": institution.openalex_id}
    fallback_used = False
    page = None
    try:
        page = await client.works.search_scoped(
            q, scope="semantic", filters=filters, page_size=min(limit, MAX_RESULTS)
        )
    except AuthError:
        return _unavailable(
            q, scope_used, reason="OpenAlex rejected the API key; the search is unavailable."
        )
    except RateLimitError:
        # Includes the daily-budget 429 the client refuses to retry.
        return _unavailable(
            q,
            scope_used,
            budget_exhausted=True,
            reason="OpenAlex rate-limited the search; the daily budget is likely spent. "
            "The budget resets at 00:00 UTC.",
        )
    except BibliofabricError as exc:
        # The semantic scope can be disabled for the key or briefly busy;
        # the keyword scope answers the same question ranked by relevance.
        logger.info("semantic scope unavailable (%s); trying the keyword scope", exc)
        fallback_used = True

    if fallback_used:
        scope_used = _FALLBACK_SCOPE
        try:
            page = await client.works.search_scoped(
                q, scope=_FALLBACK_SCOPE, filters=filters, page_size=min(limit, MAX_RESULTS)
            )
        except BibliofabricError as exc:
            logger.warning("keyword fallback search failed (%s)", exc)
            return _unavailable(
                q, scope_used, reason="OpenAlex could not answer the search; try again later."
            )

    if page is None:  # unreachable; narrows the type after the two tries
        return _unavailable(
            q, scope_used, reason="OpenAlex could not answer the search; try again later."
        )

    trimmed = [t for t in (_trim_work(work) for work in page.results) if t is not None]
    await _write_cache(session, institution.id, key, scope_used, trimmed, page.total)
    return await _respond(
        session,
        institution,
        q,
        scope_used,
        {"results": trimmed, "total": page.total},
        cached_hit=False,
        fallback_used=fallback_used,
    )


def _trim_work(work: Any) -> dict[str, Any] | None:
    """Cacheable fields of one OpenAlex Work; None drops unusable rows."""
    title = getattr(work, "title", None)
    w_id = _bare_id(getattr(work, "id", None))
    if not title or not w_id:
        return None
    oa = getattr(work, "open_access", None)
    oa_status = getattr(oa, "oa_status", None) if oa is not None else None
    return {
        "w_id": w_id,
        "doi": normalize_doi(getattr(work, "doi", None)),
        "title": str(title),
        "year": getattr(work, "publication_year", None),
        "cited_by_count": getattr(work, "cited_by_count", None),
        "oa_status": oa_status,
    }


async def _read_cache(
    session: AsyncSession, institution_id: int, key: str, scope: str
) -> dict[str, Any] | None:
    """The fresh cache row for this query, else None."""
    cutoff = datetime.fromtimestamp(datetime.now(UTC).timestamp() - CACHE_TTL_SECONDS, UTC)
    row = (
        (
            await session.execute(
                select(SemanticSearchCache).where(
                    SemanticSearchCache.institution_id == institution_id,
                    SemanticSearchCache.query_hash == key,
                    SemanticSearchCache.scope == scope,
                    SemanticSearchCache.created_at >= cutoff,
                )
            )
        )
        .scalars()
        .first()
    )
    if row is None:
        return None
    return {"results": row.results, "total": row.total}


async def _write_cache(
    session: AsyncSession,
    institution_id: int,
    key: str,
    scope: str,
    results: list[dict[str, Any]],
    total: int | None,
) -> None:
    """Upsert the row for this query and drop the institution's expired
    rows; both writes are idempotent. The statement-level upsert keeps
    two concurrent identical queries from racing the unique key: the
    loser updates instead of erroring."""
    cutoff = datetime.fromtimestamp(datetime.now(UTC).timestamp() - CACHE_TTL_SECONDS, UTC)
    await session.execute(
        delete(SemanticSearchCache).where(
            SemanticSearchCache.institution_id == institution_id,
            SemanticSearchCache.created_at < cutoff,
        )
    )
    await session.execute(
        pg_insert(SemanticSearchCache)
        .values(
            institution_id=institution_id,
            query_hash=key,
            scope=scope,
            total=total,
            results=results,
        )
        .on_conflict_do_update(
            index_elements=[
                SemanticSearchCache.institution_id,
                SemanticSearchCache.query_hash,
                SemanticSearchCache.scope,
            ],
            set_={
                "results": results,
                "total": total,
                "created_at": datetime.now(UTC),
            },
        )
    )
    await session.commit()


async def _respond(
    session: AsyncSession,
    institution: Institution,
    q: str,
    scope: str,
    upstream_page: dict[str, Any],
    *,
    cached_hit: bool,
    fallback_used: bool = False,
) -> dict[str, Any]:
    """Map the (possibly cached) upstream payloads onto the stored rows and
    aggregate the venues of the matches."""
    payloads = upstream_page.get("results") or []
    w_ids = [p["w_id"] for p in payloads if p.get("w_id")]
    dois = [p["doi"] for p in payloads if p.get("doi")]

    stored_by_w: dict[str, OpenalexWork] = {}
    stored_by_doi: dict[str, OpenalexWork] = {}
    if w_ids or dois:
        rows = (
            (
                await session.execute(
                    select(OpenalexWork).where(
                        OpenalexWork.institution_id == institution.id,
                        (OpenalexWork.w_id.in_(w_ids)) | (OpenalexWork.doi_normalized.in_(dois)),
                    )
                )
            )
            .scalars()
            .all()
        )
        for row in rows:
            stored_by_w[row.w_id] = row
            if row.doi_normalized:
                stored_by_doi[row.doi_normalized] = row

    pure_dois: set[str] = set()
    if dois:
        rows = (
            await session.execute(
                select(Work.doi_normalized).where(
                    Work.institution_id == institution.id,
                    Work.doi_normalized.in_(dois),
                    Work.retired_at.is_(None),
                )
            )
        ).scalars()
        pure_dois = {doi for doi in rows if doi}

    items: list[dict[str, Any]] = []
    venue_counts: dict[str, int] = {}
    unmapped = 0
    for p in payloads:
        stored = stored_by_w.get(p["w_id"])
        if stored is None and p.get("doi"):
            stored = stored_by_doi.get(p["doi"])
        if stored is None:
            # OpenAlex filtered to the institution, so the work is real;
            # the store just has not ingested it (or carries no row).
            unmapped += 1
            items.append(
                {
                    "w_id": p["w_id"],
                    "doi": p.get("doi"),
                    "title": p["title"],
                    "year": p.get("year"),
                    "cited_by_count": p.get("cited_by_count"),
                    "oa_status": p.get("oa_status"),
                    "venue_issn_l": None,
                    "venue_name": None,
                    "mapped_via": None,
                    "in_pure": False,
                }
            )
            continue
        issn = stored.venue_issn_l
        if issn:
            venue_counts[issn] = venue_counts.get(issn, 0) + 1
        items.append(
            {
                "w_id": stored.w_id,
                "doi": stored.doi_normalized or p.get("doi"),
                "title": stored.title or p["title"],
                "year": stored.year,
                "cited_by_count": stored.cited_by_count,
                "oa_status": stored.oa_status,
                "venue_issn_l": issn,
                "venue_name": stored.venue_name,
                "mapped_via": "openalex_id" if stored.w_id == p["w_id"] else "doi",
                "in_pure": bool(stored.doi_normalized and stored.doi_normalized in pure_dois),
            }
        )

    journals = await _aggregate_journals(session, institution, venue_counts)
    return {
        "query": q,
        "scope": scope,
        "fallback_used": fallback_used,
        "available": True,
        "budget_exhausted": False,
        "reason": None,
        "cached": cached_hit,
        "total": upstream_page.get("total"),
        "unmapped": unmapped,
        "items": items,
        "journals": journals,
        "attribution": _attribution(),
    }


async def _aggregate_journals(
    session: AsyncSession, institution: Institution, venue_counts: dict[str, int]
) -> list[dict[str, Any]]:
    """Venues of the matched works with counts, directory flag, and the
    institution's deals covering each venue."""
    if not venue_counts:
        return []
    issns = sorted(venue_counts)
    directory = dict(
        (
            await session.execute(
                select(Journal.issn_l, Journal.title).where(Journal.issn_l.in_(issns))
            )
        ).all()
    )

    deal_rows = (
        await session.execute(
            select(DealJournal.issn_l, Deal.consortium, Deal.status, Publisher.name)
            .join(Deal, Deal.id == DealJournal.deal_id)
            .join(DealInstitution, deal_institution_join(institution.id))
            .outerjoin(Publisher, Publisher.id == Deal.publisher_id)
            .where(
                DealJournal.issn_l.in_(issns),
                DealJournal.excluded.is_not(True),
                dj_scope(institution.id),
            )
            .distinct()
        )
    ).all()
    deals_by_issn: dict[str, list[dict[str, Any]]] = {}
    for r in deal_rows:
        deals_by_issn.setdefault(r.issn_l, []).append(
            {"publisher": r.name, "consortium": r.consortium, "status": r.status}
        )

    # Venues outside the journals directory still deserve a label; the
    # stored venue name of any matched work supplies it.
    name_rows = (
        await session.execute(
            select(OpenalexWork.venue_issn_l, OpenalexWork.venue_name)
            .where(
                OpenalexWork.institution_id == institution.id,
                OpenalexWork.venue_issn_l.in_(issns),
                OpenalexWork.venue_name.is_not(None),
            )
            .distinct()
        )
    ).all()
    stored_names = {r.venue_issn_l: r.venue_name for r in name_rows}

    return [
        {
            "issn_l": issn,
            "title": directory.get(issn) or stored_names.get(issn),
            "work_count": count,
            "in_directory": issn in directory,
            "deals": deals_by_issn.get(issn, []),
        }
        for issn, count in sorted(venue_counts.items(), key=lambda kv: (-kv[1], kv[0]))
    ]
