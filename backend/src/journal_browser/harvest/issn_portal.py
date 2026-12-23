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
flagged with a sharper reason. Reruns resolve ISSNs whose answer is
already stored locally — an issn_map entry, or a Portal record younger
than PORTAL_ANSWER_TTL_DAYS — without a request, and only ISSNs with
neither hit the network, so a stable pool stops re-asking every week.
"""

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from bibliofabric.exceptions import ConfigurationError, NotFoundError
from bibliofabric.issn import IssnClient
from sqlalchemy import or_, select, update
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from ..config import get_settings
from ..models import DealJournal, IssnMap, Journal, SourceRecord
from .cited_works import acquire_run_lock, release_run_lock
from .common import run_harvest
from .follow import journals_write_lock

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

#: A stored Portal answer younger than this many days is reused without
#: re-asking; past it the pass probes once more, so a changed Portal
#: answer (a registered ISSN, a new cluster link) still surfaces.
PORTAL_ANSWER_TTL_DAYS = 90

#: Postgres advisory lock key for corpus-wide ISSN Portal sweeps (JB-12).
ISSN_PORTAL_LOCK_KEY = 42_012_177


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


async def _stored_answers(session: AsyncSession, issns: list[str]) -> dict[str, tuple[Any, Any]]:
    """Newest stored issn_portal record per ISSN: (payload, harvested_at).
    A raw node means the last pass resolved the ISSN and kept the Portal's
    answer; the ``portal`` verdict payload records a bare 404, which the
    Portal answers without a node."""
    rows = await session.execute(
        select(SourceRecord.source_pk, SourceRecord.payload, SourceRecord.harvested_at)
        .ext(distinct_on(SourceRecord.source_pk))
        .where(
            SourceRecord.source == SOURCE,
            SourceRecord.entity_type == ENTITY,
            SourceRecord.source_pk.in_(issns),
        )
        .order_by(SourceRecord.source_pk, SourceRecord.harvested_at.desc(), SourceRecord.id.desc())
    )
    return {pk: (payload, at) for pk, payload, at in rows.all()}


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
        "skipped_known": 0,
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
        # Stored history first: an ISSN whose mapping is already in
        # issn_map (this stage wrote it for a not-a-corpus verdict, or
        # another source mapped it) resolves against the corpus locally,
        # and a fresh stored Portal answer is reused as-is. Only ISSNs
        # with neither a mapping nor a fresh answer hit the network.
        mapped = dict(
            (
                await session.execute(
                    select(IssnMap.issn, IssnMap.issn_l).where(IssnMap.issn.in_(todo))
                )
            ).all()
        )
        stored = await _stored_answers(session, todo)
        cutoff = datetime.now(UTC) - timedelta(days=PORTAL_ANSWER_TTL_DAYS)
        probe: list[str] = []
        for issn in todo:
            mapped_l = mapped.get(issn)
            if mapped_l is not None:
                # The corpus check reruns so a journal that entered the
                # corpus since the last pass resolves without the Portal.
                await _apply_resolution(session, issn, mapped_l, stats)
                continue
            payload, answered_at = stored.get(issn, (None, None))
            if answered_at is not None and answered_at > cutoff:
                stats["skipped_known"] += 1
                if isinstance(payload, dict) and payload.get("portal") == "unregistered":
                    await _flag(session, issn, REASON_UNREGISTERED)
                else:
                    # A stored node without a mapping: the last pass
                    # resolved this ISSN and found no ISSN-L.
                    await _flag(session, issn, REASON_NO_LINK)
                continue
            probe.append(issn)
        contact = settings.contact_email
        if probe:
            async with IssnClient(mailto=contact or None) as client:
                for start in range(0, len(probe), CHUNK):
                    chunk = probe[start : start + CHUNK]
                    for issn in chunk:
                        await _resolve_one(session, client, issn, stats, ingest)
                    await ingest.commit()
        await ingest.commit()
        return stats

    return await run_harvest(SOURCE, ENTITY, "needs_curation", {"limit": limit}, body, session)


async def _apply_resolution(
    session: AsyncSession, issn: str, issn_l: str, stats: dict[str, Any]
) -> None:
    """Apply one ISSN's ISSN-L to its flagged deal rows: clear the flag
    when the ISSN-L matches a corpus journal, flag the rest as not a
    corpus journal. Shared by the Portal path and the local path (the
    mapping is already in issn_map)."""
    in_corpus = await session.scalar(
        select(Journal.issn_l).where(or_(Journal.issn_l == issn_l, Journal.issns.op("?")(issn_l)))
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
        .values(issn_l=issn_l, needs_curation=False, needs_curation_reason=None)
    )
    stats["resolved"] += int(getattr(result, "rowcount", 0) or 0)


async def _resolve_one(
    session: AsyncSession, client: IssnClient, issn: str, stats: dict[str, Any], ingest: Any
) -> None:
    """Resolve one ISSN and apply the outcome to its deal_journals rows."""
    try:
        issn_l, cancelled, raw = await resolve_issn(client, issn)
    except NotFoundError:
        stats["unregistered"] += 1
        # The Portal's 404 has no node; store the verdict itself so the
        # next passes reuse it instead of re-asking every week.
        await ingest.ingest_record(issn, {"portal": "unregistered"})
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
    await _apply_resolution(session, issn, effective_l, stats)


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


async def harvest_issn_portal_corpus(
    session: AsyncSession,
    *,
    limit: int | None = None,
    ttl_days: int = PORTAL_ANSWER_TTL_DAYS,
    only_unseen: bool = False,
) -> dict[str, Any]:
    """Idempotent, resumable ISSN Portal harvester over ``journals`` (JB-12).

    Safety features for the 177,747-journal one-shot backfill and ongoing
    incremental runs:
    - Acquires a Postgres advisory run lock so concurrent runs exit cleanly
      instead of racing or doubling Portal traffic.
    - Tracks per-ISSN timestamps in ``source_records`` (source ``issn_portal``,
      entity_type ``issn``) and skips ISSNs fetched within ``ttl_days`` (or any
      previously seen ISSN when ``only_unseen=True``).
    - Commits in chunks of ``CHUNK`` (100 ISSNs), so restarts resume cleanly
      without repeating finished work.
    """
    # Whole-run lock on its own connection (cited_works.acquire_run_lock): the
    # per-chunk commits inside run_harvest would otherwise move the
    # session-level advisory lock between pooled connections and leak it.
    bind = session.bind
    lock = (
        await acquire_run_lock(bind, ISSN_PORTAL_LOCK_KEY)
        if isinstance(bind, AsyncEngine)
        else None
    )
    if lock is None:
        logger.info("issn_portal corpus: another run holds the advisory lock; skipping")
        return {"skipped_locked": True}

    settings = get_settings()
    stats: dict[str, Any] = {
        "selected": 0,
        "skipped_recent": 0,
        "resolved": 0,
        "not_in_corpus": 0,
        "unregistered": 0,
        "invalid_issn": 0,
        "no_link": 0,
        "failed": 0,
    }
    try:

        async def body(ingest: Any) -> dict[str, Any]:
            all_issns = list(
                (await session.execute(select(Journal.issn_l).order_by(Journal.issn_l))).scalars()
            )
            if only_unseen:
                seen_rows = await session.execute(
                    select(SourceRecord.source_pk)
                    .where(
                        SourceRecord.source == SOURCE,
                        SourceRecord.entity_type == ENTITY,
                    )
                    .distinct()
                )
                skip_set = set(seen_rows.scalars())
            else:
                cutoff = datetime.now(UTC) - timedelta(days=ttl_days)
                seen_rows = await session.execute(
                    select(SourceRecord.source_pk, SourceRecord.harvested_at)
                    .ext(distinct_on(SourceRecord.source_pk))
                    .where(
                        SourceRecord.source == SOURCE,
                        SourceRecord.entity_type == ENTITY,
                    )
                    .order_by(
                        SourceRecord.source_pk,
                        SourceRecord.harvested_at.desc(),
                        SourceRecord.id.desc(),
                    )
                )
                skip_set = {pk for pk, at in seen_rows.all() if at is not None and at > cutoff}

            probe = [issn for issn in all_issns if issn not in skip_set]
            stats["skipped_recent"] = len(all_issns) - len(probe)
            if limit is not None:
                probe = probe[:limit]
            stats["selected"] = len(probe)
            if not probe:
                return stats

            async with IssnClient(mailto=settings.contact_email or None) as client:
                for start in range(0, len(probe), CHUNK):
                    chunk = probe[start : start + CHUNK]
                    for issn in chunk:
                        try:
                            issn_l, _cancelled, raw = await resolve_issn(client, issn)
                        except NotFoundError:
                            stats["unregistered"] += 1
                            await ingest.ingest_record(issn, {"portal": "unregistered"})
                            continue
                        except ConfigurationError:
                            stats["invalid_issn"] += 1
                            await ingest.ingest_record(issn, {"portal": "invalid"})
                            continue
                        except Exception as exc:
                            stats["failed"] += 1
                            logger.warning(
                                "issn_portal corpus: %s failed: %s: %s",
                                issn,
                                type(exc).__name__,
                                exc,
                            )
                            continue
                        if raw:
                            await ingest.ingest_record(issn, raw)
                        if not issn_l:
                            stats["no_link"] += 1
                        elif issn_l == issn or await session.scalar(
                            select(Journal.issn_l).where(Journal.issn_l == issn_l)
                        ):
                            existing = await session.scalar(
                                select(IssnMap.issn_l).where(IssnMap.issn == issn)
                            )
                            if not existing:
                                session.add(IssnMap(issn=issn, issn_l=issn_l, source=SOURCE))
                            stats["resolved"] += 1
                        else:
                            # A row to a journal the corpus lacks makes ISSN lookups
                            # miss the journal whose own key is this ISSN.
                            stats["not_in_corpus"] += 1
                    await ingest.commit()
                    # Stamp the fusion input per chunk so the incremental
                    # venue-fusion pass re-fuses these journals (the
                    # stored payload alone bumps no journal column).
                    await journals_write_lock(session)
                    await session.execute(
                        update(Journal)
                        .where(Journal.issn_l.in_(chunk))
                        .values(issn_portal_checked_at=datetime.now(UTC))
                    )
                    await session.commit()
                    logger.info(
                        "issn_portal corpus: progress %d/%d (resolved=%d unreg=%d fail=%d)",
                        min(start + len(chunk), len(probe)),
                        len(probe),
                        stats["resolved"],
                        stats["unregistered"],
                        stats["failed"],
                    )
            await ingest.commit()
            return stats

        return await run_harvest(
            SOURCE,
            ENTITY,
            "corpus",
            {"limit": limit, "ttl_days": ttl_days, "only_unseen": only_unseen},
            body,
            session,
        )
    finally:
        await release_run_lock(lock, ISSN_PORTAL_LOCK_KEY)
