"""Preprint and published-DOI backfill for DOI-less works.

Two passes, both landing work_identity rows only:

1. arXiv: every article or preprint work without a DOI gets one title
   search (`ti:"..."`). An entry counts as the same work only when pg_trgm
   `similarity()` between the two titles reaches TITLE_GATE; below it the
   run records a "missing" row, so a near-miss title never becomes a DOI.
   When arXiv knows the published article's DOI, the note carries it for
   the identity review pages.
2. bioRxiv/medRxiv: works whose DOI sits in the 10.1101 prefix get the
   rxiv `published` route. The preprint DOI itself matches the stored row
   exactly, so the identity confirms; the note carries the published
   article DOI and journal when the preprint has one.

Nothing here edits works.doi_normalized: a title-based match stays a
candidate for human review, per the work_identity conventions.
"""

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable
from typing import Any, cast

from bibliofabric.arxiv import clause as arxiv_clause
from sqlalchemy import exists, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession

from ..ingest import IngestSession
from ..models import WORK_IDENTITY_UQ, Institution, Work, WorkIdentity
from .common import run_harvest

logger = logging.getLogger(__name__)

ARXIV = "arxiv"
RXIV = "rxiv"
ENTITY_TYPE = "work"
#: arXiv answers at most a handful of titles per search; five is plenty to
#: find an exact match and keep near-misses out of the scoring.
ARXIV_PAGE_SIZE = 5
#: pg_trgm full-string similarity a candidate title must reach. arXiv
#: titles re-typeset the work's title, so true matches land near 1.0 while
#: unrelated papers sharing a first phrase stay well below.
TITLE_GATE = 0.8
MATCHED_BY = f"trgm:{TITLE_GATE:.2f}"
#: Pure work types whose arXiv counterpart can exist.
ARXIV_WORK_TYPES = ("article", "preprint")
#: The DOI prefix both bioRxiv and medRxiv register with DataCite.
RXIV_DOI_PREFIX = "10.1101/"
#: Attempts one client call gets when a RateLimitError outlasts
#: bibliofabric's own Retry-After retries; the last failure re-raises.
RATE_LIMIT_ATTEMPTS = 3
#: Upper bound on one rate-limit wait, with or without a Retry-After value.
RATE_LIMIT_MAX_WAIT_S = 300.0


async def _retry_rate_limited[T](
    call: Callable[[], Awaitable[T]], *, stats: dict[str, Any], what: str
) -> T:
    """Await ``call()``, waiting out 429s the client's own retries did not clear.

    bibliofabric honours Retry-After inside the client; this second layer
    covers a rate limit that outlasts it (run 881: arXiv answered 429 on the
    fourth request of a pass). Each wait uses the exception's Retry-After
    when it carries one, else a minute per failed attempt, capped at
    RATE_LIMIT_MAX_WAIT_S. After RATE_LIMIT_ATTEMPTS failures the error
    propagates so the run still fails by name. Every wait is counted in
    ``stats["rate_limit_waits"]``.
    """
    from bibliofabric.exceptions import RateLimitError

    for attempt in range(1, RATE_LIMIT_ATTEMPTS + 1):
        try:
            return await call()
        except RateLimitError as exc:
            if attempt == RATE_LIMIT_ATTEMPTS:
                raise
            wait = exc.retry_after if exc.retry_after is not None else 60.0 * attempt
            wait = min(wait, RATE_LIMIT_MAX_WAIT_S)
            stats["rate_limit_waits"] = stats.get("rate_limit_waits", 0) + 1
            logger.warning(
                "%s: rate limited, attempt %d/%d, waiting %ds",
                what,
                attempt,
                RATE_LIMIT_ATTEMPTS,
                int(wait),
            )
            await asyncio.sleep(wait)
    raise AssertionError("unreachable")  # pragma: no cover


def _works_for_arxiv(session: AsyncSession, institution_id: int, limit: int | None):
    """DOI-less article and preprint works with no arxiv row yet, newest
    first, bounded by the institution's data_window_start, so a capped run
    (the weekly wave passes --limit) resolves recent output first."""
    return (
        select(Work)
        .join(Institution, Institution.id == Work.institution_id)
        .where(
            Work.institution_id == institution_id,
            Work.doi_normalized.is_(None),
            Work.work_type.in_(ARXIV_WORK_TYPES),
            Work.title.is_not(None),
            func.btrim(Work.title) != "",
            or_(
                Institution.data_window_start.is_(None),
                Work.year >= Institution.data_window_start,
            ),
            ~exists(
                select(WorkIdentity.id).where(
                    WorkIdentity.institution_id == institution_id,
                    WorkIdentity.work_id == Work.pure_uuid,
                    WorkIdentity.source == ARXIV,
                )
            ),
        )
        .order_by(Work.year.desc().nulls_last(), Work.pure_uuid)
        .limit(limit)
    )


def _works_for_rxiv(session: AsyncSession, institution_id: int, limit: int | None):
    """Works with a bioRxiv/medRxiv DOI and no rxiv row yet."""
    return (
        select(Work)
        .where(
            Work.institution_id == institution_id,
            Work.doi_normalized.like(f"{RXIV_DOI_PREFIX}%"),
            ~exists(
                select(WorkIdentity.id).where(
                    WorkIdentity.institution_id == institution_id,
                    WorkIdentity.work_id == Work.pure_uuid,
                    WorkIdentity.source == RXIV,
                )
            ),
        )
        .limit(limit)
    )


def _ti_query(title: str | None) -> str | None:
    """arXiv field query for one title; embedded quotes break the phrase."""
    cleaned = re.sub(r"\s+", " ", (title or "").replace('"', "")).strip()
    if not cleaned:
        return None
    return arxiv_clause("ti", cleaned)


async def _similarity(session: AsyncSession, a: str | None, b: str) -> float:
    """pg_trgm full-string similarity between two titles."""
    if not a:
        return 0.0
    score = await session.scalar(select(func.similarity(a.strip(), b.strip())))
    return float(score or 0.0)


async def _link_identity(
    session: AsyncSession,
    *,
    institution_id: int,
    work: Work,
    source: str,
    source_pk: str,
    status: str,
    matched_by: str,
    confidence: float | None,
    note: str | None,
) -> bool:
    """Write one work_identity row. False when the external record is
    already linked to another work of the institution: two Pure records
    of one paper search to the same preprint, and the table keeps one
    work per record. The link stays with the work that got there first,
    and the caller records a missing sentinel for the duplicate work."""
    result = cast(
        CursorResult[Any],
        await session.execute(
            pg_insert(WorkIdentity)
            .values(
                institution_id=institution_id,
                source=source,
                source_pk=source_pk,
                work_id=work.pure_uuid,
                matched_by=matched_by,
                confidence=confidence,
                status=status,
                note=note,
            )
            .on_conflict_do_nothing(constraint=WORK_IDENTITY_UQ)
        ),
    )
    return result.rowcount == 1


async def backfill_preprints(
    session: AsyncSession, institution_id: int, limit: int | None = None
) -> dict[str, Any]:
    """Both passes; stats keys carry the pass that produced them."""
    stats = {
        "arxiv": await _arxiv_pass(session, institution_id, limit),
        "rxiv": await _rxiv_pass(session, institution_id, limit),
    }
    await session.commit()
    return stats


async def _arxiv_pass(
    session: AsyncSession, institution_id: int, limit: int | None
) -> dict[str, int]:
    """Title-search arXiv for DOI-less works; strict gate, candidates only."""
    from bibliofabric.arxiv import ArxivClient
    from bibliofabric.exceptions import NotFoundError, RateLimitError

    async def body(ingest: IngestSession) -> dict[str, Any]:
        s = ingest.session
        works = list((await s.execute(_works_for_arxiv(s, institution_id, limit))).scalars().all())
        stats: dict[str, Any] = {
            "works": len(works),
            "matched": 0,
            "no_match": 0,
            "with_published_doi": 0,
            "search_misses": 0,
            "already_linked": 0,
            "rate_limit_waits": 0,
            "rate_limited_stop": 0,
        }
        mailto = _contact_email()
        async with ArxivClient(mailto=mailto) as client:
            for n, work in enumerate(works, start=1):
                title_query = _ti_query(work.title)
                if not title_query:
                    stats["no_match"] += 1
                    await _link_identity(
                        s,
                        institution_id=institution_id,
                        work=work,
                        source=ARXIV,
                        source_pk=f"none:{work.pure_uuid}",
                        status="missing",
                        matched_by=MATCHED_BY,
                        confidence=None,
                        note="empty title after sanitization",
                    )
                    if n % 5 == 0:
                        await ingest.commit()
                    continue
                try:
                    entries = await _retry_rate_limited(
                        lambda title_query=title_query: client.query.search(
                            query=title_query, page_size=ARXIV_PAGE_SIZE
                        ),
                        stats=stats,
                        what=f"arxiv:{work.pure_uuid}",
                    )
                except RateLimitError:
                    logger.warning(
                        "arxiv:%s: persistent rate limit after retries; "
                        "checkpointing and stopping pass",
                        work.pure_uuid,
                    )
                    stats["rate_limited_stop"] = 1
                    await ingest.commit()
                    break
                except NotFoundError:
                    stats["search_misses"] += 1
                    await _link_identity(
                        s,
                        institution_id=institution_id,
                        work=work,
                        source=ARXIV,
                        source_pk=f"none:{work.pure_uuid}",
                        status="missing",
                        matched_by=MATCHED_BY,
                        confidence=None,
                        note="arxiv search returned not found",
                    )
                    if n % 5 == 0:
                        await ingest.commit()
                    continue
                best, best_score = None, 0.0
                for entry in entries:
                    score = await _similarity(s, entry.title, work.title)
                    if score > best_score:
                        best, best_score = entry, score
                if best is None or best_score < TITLE_GATE:
                    stats["no_match"] += 1
                    await _link_identity(
                        s,
                        institution_id=institution_id,
                        work=work,
                        source=ARXIV,
                        source_pk=f"none:{work.pure_uuid}",
                        status="missing",
                        matched_by=MATCHED_BY,
                        confidence=None,
                        note=f"no arxiv title match >= {TITLE_GATE:.2f} (best {best_score:.2f})",
                    )
                else:
                    note = None
                    if best.doi:
                        stats["with_published_doi"] += 1
                        note = f"published_doi={best.doi}"
                    linked = await _link_identity(
                        s,
                        institution_id=institution_id,
                        work=work,
                        source=ARXIV,
                        source_pk=f"arxiv:{best.arxiv_id}",
                        status="candidate",
                        matched_by=MATCHED_BY,
                        confidence=round(best_score, 3),
                        note=note,
                    )
                    if linked:
                        stats["matched"] += 1
                        await ingest.ingest_record(
                            f"arxiv:{best.arxiv_id}", best.model_dump(mode="json")
                        )
                    else:
                        stats["already_linked"] += 1
                        await _link_identity(
                            s,
                            institution_id=institution_id,
                            work=work,
                            source=ARXIV,
                            source_pk=f"none:{work.pure_uuid}",
                            status="missing",
                            matched_by=MATCHED_BY,
                            confidence=None,
                            note=f"duplicate of linked arxiv:{best.arxiv_id}",
                        )
                if n % 5 == 0:
                    await ingest.commit()
        return stats

    return await run_harvest(
        ARXIV,
        ENTITY_TYPE,
        "preprints",
        {"gate": TITLE_GATE, "page_size": ARXIV_PAGE_SIZE},
        body,
        session,
        institution_id=institution_id,
    )


async def _rxiv_pass(
    session: AsyncSession, institution_id: int, limit: int | None
) -> dict[str, int]:
    """bioRxiv/medRxiv works: confirm the preprint, note the article DOI."""
    from bibliofabric.exceptions import APIError, NotFoundError
    from bibliofabric.rxiv import RxivClient

    async def body(ingest: IngestSession) -> dict[str, Any]:
        s = ingest.session
        works = list((await s.execute(_works_for_rxiv(s, institution_id, limit))).scalars().all())
        stats: dict[str, Any] = {
            "works": len(works),
            "confirmed": 0,
            "unpublished": 0,
            "already_linked": 0,
            "rate_limit_waits": 0,
        }
        async with RxivClient() as client:
            for n, work in enumerate(works, start=1):
                doi = work.doi_normalized or ""

                async def fetch_links(doi: str = doi) -> list[Any]:
                    try:
                        return await client.published.by_doi(doi)
                    except NotFoundError:
                        try:
                            return await client.published.by_doi(doi, server="medrxiv")
                        except NotFoundError:
                            return []

                miss = "no published article yet"
                try:
                    links = await _retry_rate_limited(fetch_links, stats=stats, what=f"rxiv:{doi}")
                except APIError as exc:
                    # The API answers 200 with "DOI ... not recognizable" for
                    # a DOI its database does not know: a miss, not an outage,
                    # so the work is stamped and never asked again. Any other
                    # rejected request still fails the run (a RateLimitError
                    # that survived all retries carries no such text).
                    if "not recognizable" not in str(exc):
                        raise
                    links = []
                    miss = "bioRxiv API: DOI not recognizable"
                if not links:
                    stats["unpublished"] += 1
                    await _link_identity(
                        s,
                        institution_id=institution_id,
                        work=work,
                        source=RXIV,
                        source_pk=f"doi:{doi}",
                        status="missing",
                        matched_by="doi",
                        confidence=None,
                        note=miss,
                    )
                else:
                    link = links[0]
                    note = None
                    if getattr(link, "published_doi", None):
                        note = (
                            f"published_doi={link.published_doi} "
                            f"journal={getattr(link, 'published_journal', None)}"
                        )
                    linked = await _link_identity(
                        s,
                        institution_id=institution_id,
                        work=work,
                        source=RXIV,
                        source_pk=f"doi:{doi}",
                        status="confirmed",
                        matched_by="doi",
                        confidence=1.0,
                        note=note,
                    )
                    if linked:
                        stats["confirmed"] += 1
                        await ingest.ingest_record(f"doi:{doi}", link.model_dump(mode="json"))
                    else:
                        stats["already_linked"] += 1
                if n % 25 == 0:
                    await ingest.commit()
        return stats

    return await run_harvest(
        RXIV,
        ENTITY_TYPE,
        "preprints",
        {"prefix": RXIV_DOI_PREFIX},
        body,
        session,
        institution_id=institution_id,
    )


def _contact_email() -> str | None:
    from ..config import get_settings

    return get_settings().contact_email or None
