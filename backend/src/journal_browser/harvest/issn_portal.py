"""Resolve deal ISSNs the OpenAlex sweep could not, through the ISSN Portal.

harvest/issn_backfill.py flags every deal_journals row whose list ISSN has
no issn_map entry. This pass asks the ISSN Portal about each flagged ISSN
(client.issn_l/records, one request per ISSN, no credentials) and writes
what it learns:

- An issn_map row with source ``issn_portal`` (insert-only: a mapping an
  earlier source wrote is never overwritten).
- When the resolved ISSN-L belongs to a journal in the corpus, the
  deal_journals rows for that ISSN get the ISSN-L and their
  needs_curation flag clears.

The Portal also knows cancelled ISSNs (the old identifier of a renamed
journal) and resolves them through the same cluster. An ISSN the Portal
does not know, or one whose ISSN-L matches no corpus journal, stays
flagged with a sharper reason. Reruns only touch rows still flagged, so
the job is idempotent.
"""

import logging
from typing import Any

from bibliofabric.exceptions import ConfigurationError, NotFoundError
from bibliofabric.issn import IssnClient
from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import DealJournal, IssnMap, Journal
from .common import run_harvest

logger = logging.getLogger(__name__)

SOURCE = "issn_portal"
ENTITY = "issn"

#: Reason texts written onto rows that stay flagged. The text names what
#: the Portal pass learned, so the next reader does not re-probe blindly.
REASON_UNREGISTERED = "the ISSN Portal does not know this ISSN"
REASON_INVALID_ISSN = "the ISSN fails its check digit, so the ISSN Portal cannot list it"
REASON_NO_LINK = "the ISSN Portal knows the ISSN but no ISSN-L could be resolved"
REASON_NOT_A_CORPUS_JOURNAL = (
    "the ISSN-L resolves in the ISSN Portal but matches no journal in the corpus"
)

#: source_records commits per this many ISSNs (the client paces itself to
#: one request per second, so a chunk takes about a minute).
CHUNK = 100


def _is_cancelled(record: Any) -> bool:
    """True for a cancelled ISSN record: the flat node names the ISSN it
    was cancelled in favor of, or the identifier node carries a cancelled
    status."""
    if getattr(record, "cancelled_in_favor_of", None):
        return True
    identified = getattr(record, "identified_by", None)
    status = (
        identified.get("status")
        if isinstance(identified, dict)
        else getattr(identified, "status", None)
    )
    return status == "cancelled"


async def resolve_issn(client: IssnClient, issn: str) -> tuple[str | None, bool, Any]:
    """ISSN -> (issn_l, cancelled, raw node). issn_l is None when the
    Portal answers but carries no cluster link; raises NotFoundError when
    the Portal does not know the ISSN."""
    record = await client.records.get(issn)
    cancelled = _is_cancelled(record)
    issn_l = record.issn_l
    raw = record.raw
    if not issn_l:
        # Cancelled records answer a small node without the cluster; the
        # dedicated ISSN-L route knows the cluster of a cancelled ISSN too.
        try:
            cluster = await client.issn_l.get(issn)
        except NotFoundError:
            cluster = None
        if cluster is not None:
            issn_l = cluster.issn_l
            raw = raw or cluster.raw
    successor_ids = getattr(record, "cancelled_in_favor_of", None) or ()
    if not issn_l and cancelled and successor_ids:
        # Last resort for a cancelled ISSN with no own cluster: ask about
        # the ISSN it was merged into.
        try:
            successor = await client.records.get(successor_ids[0])
        except NotFoundError:
            successor = None
        if successor is not None:
            issn_l = successor.issn_l
            raw = raw or successor.raw
    return issn_l, cancelled, raw


async def harvest_issn_portal(session: AsyncSession, *, limit: int | None = None) -> dict[str, Any]:
    """Try the Portal for every still-flagged deal ISSN; returns run stats."""
    settings = get_settings()
    stats: dict[str, Any] = {
        "selected": 0,
        "resolved": 0,
        "cancelled_resolved": 0,
        "unregistered": 0,
        "invalid_issn": 0,
        "no_link": 0,
        "not_a_corpus_journal": 0,
        "failed": 0,
    }

    async def body(ingest: Any) -> dict[str, Any]:
        stmt = (
            select(DealJournal.issn)
            .where(
                DealJournal.needs_curation.is_(True),
                DealJournal.issn_l.is_(None),
                DealJournal.excluded.is_(False),
            )
            .distinct()
            .order_by(DealJournal.issn)
        )
        if limit is not None:
            stmt = stmt.limit(limit)
        todo = list((await session.execute(stmt)).scalars())
        stats["selected"] = len(todo)
        if not todo:
            return stats
        contact = settings.contact_email
        async with IssnClient(mailto=contact or None) as client:
            for start in range(0, len(todo), CHUNK):
                chunk = todo[start : start + CHUNK]
                for issn in chunk:
                    await _resolve_one(session, client, issn, stats, ingest)
                await ingest.commit()
        return stats

    return await run_harvest(SOURCE, ENTITY, "needs_curation", {"limit": limit}, body, session)


async def _resolve_one(
    session: AsyncSession, client: IssnClient, issn: str, stats: dict[str, Any], ingest: Any
) -> None:
    """Resolve one ISSN and apply the outcome to its deal_journals rows."""
    try:
        issn_l, cancelled, raw = await resolve_issn(client, issn)
    except NotFoundError:
        stats["unregistered"] += 1
        await _flag(session, issn, REASON_UNREGISTERED)
        return
    except ConfigurationError:
        # The client rejects a checksum-invalid ISSN before any request (the
        # Portal would answer 400). That verdict never changes, so stamp the
        # rows for curation instead of failing the same ISSN on every run;
        # the 2026-12-01 trial and live runs both hit 19 such ISSNs.
        stats["invalid_issn"] += 1
        await _flag(session, issn, REASON_INVALID_ISSN)
        return
    except Exception as exc:  # transient network/API errors: keep the flag
        stats["failed"] += 1
        logger.warning("issn_portal: %s failed: %s: %s", issn, type(exc).__name__, exc)
        return
    if raw:
        await ingest.ingest_record(issn, raw)
    if not issn_l:
        stats["no_link"] += 1
        await _flag(session, issn, REASON_NO_LINK)
        return
    if cancelled:
        stats["cancelled_resolved"] += 1

    # Insert-only: never overwrite a mapping another source wrote. When a
    # row already exists, resolve the deal rows against its ISSN-L so
    # every consumer of issn_map sees one answer per ISSN.
    existing = await session.scalar(select(IssnMap.issn_l).where(IssnMap.issn == issn))
    effective_l = existing or issn_l
    if not existing:
        session.add(IssnMap(issn=issn, issn_l=issn_l, source=SOURCE))

    in_corpus = await session.scalar(
        select(Journal.issn_l).where(
            or_(Journal.issn_l == effective_l, Journal.issns.op("?")(effective_l))
        )
    )
    if not in_corpus:
        stats["not_a_corpus_journal"] += 1
        await _flag(session, issn, REASON_NOT_A_CORPUS_JOURNAL)
        return
    result = await session.execute(
        update(DealJournal)
        .where(
            DealJournal.issn == issn,
            DealJournal.issn_l.is_(None),
            DealJournal.needs_curation.is_(True),
        )
        .values(issn_l=effective_l, needs_curation=False, needs_curation_reason=None)
    )
    stats["resolved"] += int(getattr(result, "rowcount", 0) or 0)


async def _flag(session: AsyncSession, issn: str, reason: str) -> None:
    """Refresh the reason on rows that stay flagged; the flag itself never
    clears here (the check constraint keeps a reason only next to a flag)."""
    await session.execute(
        update(DealJournal)
        .where(
            DealJournal.issn == issn,
            DealJournal.issn_l.is_(None),
            DealJournal.needs_curation.is_(True),
        )
        .values(needs_curation_reason=reason)
    )
