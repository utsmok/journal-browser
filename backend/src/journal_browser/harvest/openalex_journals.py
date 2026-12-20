"""Harvest OpenAlex sources (journals) via bibliofabric.openalex.

Two routes (ut-metadata practice): seed lookups for deal-covered ISSNs
(keyless batch calls), then a full cursor-paged sweep for the browsable
corpus (keyed when OPENALEX_API_KEY/ALETHECA_OPENALEX_API_KEY is set).
Every payload lands in source_records before normalization (topic_share is
dropped, see ingest.PAYLOAD_DROP_KEYS);
the normalization step also feeds issn_map and the publishers table.
"""

import logging
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from bibliofabric import ValidationError
from bibliofabric.exceptions import APIError
from bibliofabric.openalex import OpenAlexClient
from sqlalchemy import delete, literal_column, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..ingest import IngestSession
from ..models import Institution, IssnMap, Journal
from ..models.journals import JOURNALS_INGEST_SEQ
from .common import (
    issn_checksum_ok,
    normalize_issn,
    openalex_budget_ok,
    paced_single_gets,
    record_validation_failures,
    require_openalex_key,
    upsert_issn_map,
)
from .denorm import refresh_apcs
from .follow import checkpoint, journals_write_lock, pause, resolve, resume_point

logger = logging.getLogger(__name__)

SOURCE = "openalex"
ENTITY_TYPE = "sources"
PER_PAGE = 100
#: Refresh clock for journals in a listed OpenAlex disagreement.
DISPUTED_STALE_DAYS = 7
DISPUTED_BY_OPENALEX = literal_column(
    "EXISTS (SELECT 1 FROM jsonb_array_elements(coalesce(journals.fused_provenance, '[]'))"
    " AS e(entry) WHERE e.entry->>'conflict' = 'conflict'"
    " AND jsonb_exists(e.entry->'values', 'openalex'))"
)

#: Continuation key and resume command of the full sweep (harvest/follow.py).
SWEEP_STEP = "journals"
SWEEP_COMMAND = ("jobs/harvest_journals.py", "--sweep-all")


def openalex_id_to_pk(openalex_id: str | None) -> str:
    """'https://openalex.org/S123' -> 'S123'."""
    return (openalex_id or "").rsplit("/", 1)[-1]


async def resolve_institution_openalex_id(
    client: OpenAlexClient, session: AsyncSession, institution: Institution
) -> str:
    """OpenAlex I-id for one hosted institution (keyless ROR lookup); the
    resolved id is cached on the institution row."""
    if institution.openalex_id:
        return openalex_id_to_pk(institution.openalex_id)
    ror = institution.ror
    if not ror:
        raise RuntimeError(f"institution {institution.code!r} has no ROR to resolve")
    response = await client.institutions.search(filters={"ror": ror}, page_size=1)
    results = response.results
    if not results:
        raise RuntimeError(f"no OpenAlex institution for ROR {ror}")
    i_id = openalex_id_to_pk(results[0].id)
    institution.openalex_id = f"https://openalex.org/{i_id}"
    await session.flush()
    logger.info("Resolved %s to OpenAlex %s", ror, i_id)
    return i_id


def payload_dict(item: Any) -> dict[str, Any] | None:
    """Verbatim JSON payload for a parsed source entity."""
    dump = getattr(item, "model_dump", None)
    if dump is None:
        return None
    data = dump(mode="json")
    data["id"] = openalex_id_to_pk(data.get("id"))
    return data


def journal_values(payload: dict[str, Any]) -> dict[str, Any] | None:
    """Normalize one source payload into journals column values; None when
    the record has no usable linking ISSN (missing or bad checksum)."""
    issn_l = normalize_issn(payload.get("issn_l"))
    if issn_l is None:
        return None
    if not issn_checksum_ok(issn_l):
        logger.warning(
            "openalex %s: checksum-invalid issn_l %r; journal skipped",
            payload.get("id"),
            issn_l,
        )
        return None
    title = payload.get("display_name") or payload.get("title")
    alternate_titles = payload.get("alternate_titles") or []
    # count = that source's works in the topic (OpenAlex source field); the
    # author topic weighting spreads venue mass across the list by it and
    # labels it by subfield (coarser and stabler than topic names).
    topics = [
        {
            "id": t.get("id"),
            "display_name": t.get("display_name"),
            "count": t.get("count"),
            "subfield": (t.get("subfield") or {}).get("display_name"),
        }
        for t in (payload.get("topics") or [])[:5]
    ]
    counts = payload.get("counts_by_year") or []
    # counts_by_year entries are {year, works_count, ...}; latest year with works > 0.
    # Entries without a year are skipped, not page-aborting KeyErrors.
    last_active = max(
        (
            int(e["year"])
            for e in counts
            if e.get("year") is not None and int(e.get("works_count") or 0) > 0
        ),
        default=None,
    )
    settings = get_settings()
    window_end = settings.data_window_end if settings.data_window_end is not None else 9999
    works_2020_plus = sum(
        int(e.get("works_count") or 0)
        for e in counts
        if settings.data_window_start <= int(e.get("year") or 0) <= window_end
    )
    now = datetime.now(UTC)
    return {
        "issn_l": issn_l,
        "openalex_id": payload.get("id"),
        "title": title,
        "publisher_name": payload.get("host_organization_name"),
        "type": payload.get("type"),
        "is_oa": payload.get("is_oa"),
        "is_in_doaj": payload.get("is_in_doaj"),
        "homepage_url": payload.get("homepage_url"),
        "country_code": payload.get("country_code"),
        "issns": [
            i
            for i in (normalize_issn(x) for x in (payload.get("issn") or []))
            if i and issn_checksum_ok(i)
        ],
        "alternate_titles": alternate_titles,
        "topics": topics,
        "apc_prices": payload.get("apc_prices"),
        "summary_stats": payload.get("summary_stats"),
        "counts_by_year": counts,
        "works_count": payload.get("works_count"),
        "cited_by_count": payload.get("cited_by_count"),
        "last_active_year": last_active,
        "listed_in": [x for x in (payload.get("listed_in") or []) if isinstance(x, str)],
        "works_2020_plus": works_2020_plus,
        "harvested_at": now,
        "openalex_payload_at": now,
        "search_text": " ".join([title or "", *alternate_titles]).strip(),
    }


#: journals columns the journal upserts compare for change: a stored row
#: matching the payload on all of them is not rewritten; only
#: openalex_payload_at (the stale-slice "checked at" stamp) advances.
#: harvested_at and ingest_seq then stay put, so venue-fusion (which
#: re-fuses rows whose harvested_at or doaj_harvested_at moved) and the
#: ingest_seq followers stop reprocessing unchanged payloads weekly.
_JOURNAL_CHANGE_KEYS = (
    "openalex_id",
    "title",
    "publisher_name",
    "type",
    "is_oa",
    "is_in_doaj",
    "homepage_url",
    "country_code",
    "issns",
    "alternate_titles",
    "topics",
    "apc_prices",
    "summary_stats",
    "counts_by_year",
    "works_count",
    "cited_by_count",
    "last_active_year",
    "listed_in",
    "works_2020_plus",
    "search_text",
)


def _journal_row_changed(stored: Any, values: dict[str, Any]) -> bool:
    """True when any compared journals column differs from the payload."""
    return any(getattr(stored, key) != values[key] for key in _JOURNAL_CHANGE_KEYS)


async def _upsert_journal(session: AsyncSession, payload: dict[str, Any]) -> str | None:
    """Normalize one source payload into journals; returns issn_l or None."""
    values = journal_values(payload)
    if values is None:
        return None
    # Re-key guard (see _upsert_journal_page): an upstream issn_l change
    # must not crash on the openalex_id unique key; keep the stored row and
    # map the variant ISSNs onto it so links keep resolving.
    stored = (
        await session.execute(
            select(Journal.issn_l, *(getattr(Journal, key) for key in _JOURNAL_CHANGE_KEYS)).where(
                Journal.openalex_id == values["openalex_id"]
            )
        )
    ).first()
    stored_issn_l = stored.issn_l if stored is not None else None
    if stored_issn_l is not None and stored_issn_l != values["issn_l"]:
        logger.warning(
            "openalex %s: source re-keyed upstream (stored issn_l=%s, payload issn_l=%s); "
            "variant skipped, issn_map pointed at stored row",
            values["openalex_id"],
            stored_issn_l,
            values["issn_l"],
        )
        await upsert_issn_map(session, values["issns"], stored_issn_l, SOURCE)
        return stored_issn_l
    await journals_write_lock(session)
    if stored is not None and not _journal_row_changed(stored, values):
        # Unchanged payload: advance only the checked stamp so the stale
        # slice moves past this journal; harvested_at and ingest_seq stay.
        await session.execute(
            update(Journal)
            .where(Journal.issn_l == values["issn_l"])
            .values(openalex_payload_at=values["openalex_payload_at"])
        )
    else:
        stamped = {**values, "ingest_seq": JOURNALS_INGEST_SEQ.next_value()}
        await session.execute(
            pg_insert(Journal)
            .values(**stamped)
            .on_conflict_do_update(index_elements=["issn_l"], set_=stamped)
        )
    await upsert_issn_map(session, values["issns"], values["issn_l"], SOURCE)
    return values["issn_l"]


async def seed_deal_journals(client: OpenAlexClient, session: AsyncSession) -> dict[str, int]:
    """Fetch sources for all deal-list ISSNs (keyless, 50/batch)."""
    from ..models import DealJournal

    ingest = IngestSession(session)
    await ingest.start_run(SOURCE, ENTITY_TYPE, "all", {"route": "seed"})
    issns = [
        row.issn
        for row in (await session.execute(select(DealJournal.issn).distinct())).all()
        if row.issn
    ]
    stats = {"issns": len(issns), "sources_found": 0}
    for i in range(0, len(issns), 50):
        batch = issns[i : i + 50]
        found = await client.sources.batch_get(batch, field="issn")
        page = []
        for source in found.values():
            payload = payload_dict(source)
            if payload and payload.get("id"):
                page.append((payload["id"], payload))
        await ingest.ingest_records(page)
        for _, payload in page:
            if await _upsert_journal(session, payload):
                stats["sources_found"] += 1
        await session.commit()
    stats = await ingest.finish_run("completed", stats)
    await session.commit()
    return stats


async def _upsert_journal_page(
    session: AsyncSession,
    payloads: list[dict[str, Any]],
    *,
    stamped_ids: set[str] | None = None,
) -> int:
    """Bulk-normalize one page of source payloads: one journals upsert and
    one issn_map upsert. Returns the number of payloads normalized.

    Per-page memo keyed by issn_l / variant ISSN; the last record wins,
    matching the sequential per-record upsert order.
    """
    journal_rows: dict[str, dict[str, Any]] = {}
    issn_rows: dict[str, dict[str, Any]] = {}
    counted = 0
    for payload in payloads:
        values = journal_values(payload)
        if values is None:
            continue
        counted += 1
        journal_rows[values["issn_l"]] = {**values, "ingest_seq": JOURNALS_INGEST_SEQ.next_value()}
        for issn in set(values["issns"]) | {values["issn_l"]}:
            issn_rows[issn] = {"issn": issn, "issn_l": values["issn_l"], "source": SOURCE}
    if journal_rows:
        rows = list(journal_rows.values())
        # OpenAlex can re-key a source's issn_l upstream. The sweep then
        # offers the same openalex_id under a new issn_l while the stored
        # row (old issn_l) still exists; the issn_l arbiter cannot merge
        # those and the openalex_id unique key would abort the page. Skip
        # the re-keyed variant (raw payload stays in source_records).
        existing = (
            await session.execute(
                select(
                    Journal.issn_l, *(getattr(Journal, key) for key in _JOURNAL_CHANGE_KEYS)
                ).where(Journal.openalex_id.in_([r["openalex_id"] for r in rows]))
            )
        ).all()
        keyed_issn: dict[str, str] = {
            row.openalex_id: row.issn_l for row in existing if row.openalex_id is not None
        }
        stored_by_issn = {row.issn_l: row for row in existing}
        rows = [r for r in rows if keyed_issn.get(r["openalex_id"]) in (None, r["issn_l"])]
        if rows:
            changed_rows = []
            unchanged_issn: list[str] = []
            for r in rows:
                stored = stored_by_issn.get(r["issn_l"])
                if stored is not None and not _journal_row_changed(stored, r):
                    unchanged_issn.append(r["issn_l"])
                else:
                    changed_rows.append(r)
            await journals_write_lock(session)
            if changed_rows:
                stmt = pg_insert(Journal).values(changed_rows)
                await session.execute(
                    stmt.on_conflict_do_update(
                        index_elements=["issn_l"],
                        set_={k: stmt.excluded[k] for k in changed_rows[0] if k != "issn_l"},
                    )
                )
            if unchanged_issn:
                # Checked stamp only: the stale-slice queue advances, but
                # harvested_at and ingest_seq stay (no change to fuse or
                # follow).
                await session.execute(
                    update(Journal)
                    .where(Journal.issn_l.in_(unchanged_issn))
                    .values(openalex_payload_at=datetime.now(UTC))
                )
            if stamped_ids is not None:
                stamped_ids.update(r["openalex_id"] for r in rows if r.get("openalex_id"))
    if issn_rows:
        rows = list(issn_rows.values())
        stmt = pg_insert(IssnMap).values(rows)
        await session.execute(
            stmt.on_conflict_do_update(
                index_elements=["issn"],
                set_={"issn_l": stmt.excluded.issn_l, "source": stmt.excluded.source},
            )
        )
    return counted


async def prune_orphan_issn_map(session: AsyncSession) -> int:
    """Drop issn_map rows whose issn_l has no journals row; returns count.

    Map writes are not transactional with journal creation, and an
    upstream issn_l re-key can retire a target while its map rows survive
    (production residue since 2026-10-22: variants pointing at the absent
    issn_l 1760-7760). The sweep re-adds rows for live targets, so pruning
    here converges the map to the journal universe on every full sweep.
    """
    result = cast(
        CursorResult[Any],
        await session.execute(delete(IssnMap).where(IssnMap.issn_l.not_in(select(Journal.issn_l)))),
    )
    return result.rowcount or 0


async def sweep_all_sources(
    client: OpenAlexClient, session: AsyncSession, limit: int | None
) -> dict:
    """Full cursor sweep of OpenAlex sources; keyed harvest, per-page commits.

    Per page: one bulk source_records store, one bulk journals upsert, one
    bulk issn_map upsert (memoized per page). ~3 round trips per 100-source
    page instead of ~1.25M sequential ones.

    Every committed page checkpoints the next cursor (harvest/follow.py), so
    a sweep that dies or stops at the OpenAlex budget reserve resumes where
    it stopped. A budget stop registers the sweep as paused, and
    jobs/resume_paused.py continues it after the 00:00 UTC reset. A stored
    cursor that OpenAlex no longer accepts restarts the sweep from the top.
    """
    # Keyless requests serve only the first cursor page; the full sweep
    # must fail with its name rather than complete with a fraction of
    # the journal universe.
    require_openalex_key("harvest_journals --sweep-all")
    ingest = IngestSession(session)
    resumed_from = ((await resume_point(session, SWEEP_STEP)) or {}).get("cursor")
    config = {"per_page": PER_PAGE, "route": "sweep", "resumed": resumed_from is not None}
    await ingest.start_run(SOURCE, ENTITY_TYPE, "all", config)

    counts = {"seen": 0, "normalized": 0}
    state: dict[str, Any] = {"cursor": resumed_from, "stop": False}
    page: list[tuple[str, dict[str, Any]]] = []
    parse_failures: list[ValidationError] = []

    async def flush() -> None:
        if page:
            await ingest.ingest_records(page)
            counts["normalized"] += await _upsert_journal_page(session, [p for _, p in page])
            page.clear()

    async def commit_page(_page: int, next_cursor: str | None) -> None:
        # Fires after the consumer handled every item of the page, so the
        # page's rows and the cursor past it commit together.
        await flush()
        state["cursor"] = next_cursor
        await checkpoint(session, SWEEP_STEP, SWEEP_COMMAND, cursor=next_cursor)
        await ingest.commit()
        if next_cursor is not None and not await openalex_budget_ok("harvest_journals --sweep-all"):
            state["stop"] = True

    async def run(start: str | None) -> None:
        async for item in client.sources.iterate(
            page_size=PER_PAGE,
            cursor=start,
            on_page=commit_page,
            on_error="skip",
            failures=parse_failures,
        ):
            if state["stop"]:
                break
            counts["seen"] += 1
            payload = payload_dict(item)
            pk = payload.get("id") if payload else None
            if not pk or payload is None:
                await ingest.record_parse_failure(
                    {
                        "source_pk": None,
                        "reason": "source model parse failure",
                        "raw_type": type(item).__name__,
                    }
                )
                continue
            page.append((pk, payload))
            if limit is not None and counts["seen"] >= limit:
                logger.info("Reached --limit %s", limit)
                break

    try:
        await run(resumed_from)
    except APIError as exc:
        if resumed_from is None or counts["seen"]:
            raise
        logger.warning("stored sweep cursor rejected (%s); restarting from the first page", exc)
        state["cursor"] = None
        await run(None)
    await record_validation_failures(ingest, parse_failures)
    await flush()
    pruned = await prune_orphan_issn_map(session)
    finish: dict[str, Any] = {
        "journals_normalized": counts["normalized"],
        "issn_map_pruned": pruned,
        "resumed": resumed_from is not None,
    }
    if state["stop"]:
        finish["openalex_reserve_stop"] = 1
        await pause(
            session,
            SWEEP_STEP,
            SWEEP_COMMAND,
            cursor=state["cursor"],
            reason="OpenAlex daily budget reserve",
        )
    elif limit is None:
        await resolve(session, SWEEP_STEP)
    stats = await ingest.finish_run("completed", finish)
    await session.commit()
    return stats


async def harvest_journals_delta(
    client: OpenAlexClient, session: AsyncSession, limit: int | None = None
) -> dict:
    """Fetch full source payloads for journals cited by stored works but
    missing from journals — paced free single-entity GETs, no listing.

    The full sweep seeded the table once; refreshes only need journals
    the corpus actually cites, and singletons cost no credits so the
    delta works even with the daily budget at zero. Lands raws in
    source_records exactly like the sweep so downstream derivations see
    them. Idempotent: reruns fetch nothing."""
    referenced = sorted(
        {
            pk
            for (pk,) in (
                await session.execute(
                    text(
                        "SELECT DISTINCT payload->'primary_location'->'source'->>'id'"
                        " FROM source_records"
                        " WHERE source = 'openalex' AND entity_type = 'work'"
                        " AND payload->'primary_location'->'source'->>'id' IS NOT NULL"
                    )
                )
            ).all()
        }
    )
    todo = sorted(
        {openalex_id_to_pk(pk) for pk in referenced}
        - {r for (r,) in (await session.execute(select(Journal.openalex_id))).all()}
    )
    if limit is not None:
        todo = todo[:limit]
    stats: dict[str, int] = {
        "referenced": len(referenced),
        "todo": len(todo),
        "ingested": 0,
        "missing": 0,
        "failed": 0,
    }
    if not todo:
        return stats
    ingest = IngestSession(session)
    await ingest.start_run(SOURCE, ENTITY_TYPE, "delta", {"route": "delta", "per_id": True})
    payloads, failed = await paced_single_gets(
        client.sources.get, [f"https://openalex.org/{pk}" for pk in todo]
    )
    stats["failed"] = len(failed)
    if failed:
        logger.warning(
            "journals delta: %d lookups failed, e.g. %s", len(failed), sorted(failed)[:5]
        )
    page: list[tuple[str, dict[str, Any]]] = []
    for pk in todo:
        entity = payloads.get(f"https://openalex.org/{pk}")
        payload = payload_dict(entity)
        if payload is None:
            stats["missing"] += 1
            continue
        page.append((pk, payload))
        if len(page) >= PER_PAGE:
            await ingest.ingest_records(page)
            stats["ingested"] += await _upsert_journal_page(session, [p for _, p in page])
            page = []
    await ingest.ingest_records(page)
    stats["ingested"] += await _upsert_journal_page(session, [p for _, p in page])
    await ingest.commit()
    final = await ingest.finish_run("completed", stats)
    await session.commit()
    return final


async def refresh_existing_journals(
    session: AsyncSession, limit: int | None = None, stale_days: int | None = None
) -> dict:
    """Re-fetch stored journals' full source payload (free singleton
    GETs), refreshing counts fields (cited_by_count, counts_by_year,
    summary_stats) that upstream recompute. Lands raws in source_records
    exactly like the sweep. Reruns refresh again by design — this route
    exists for upstream data corrections such as the 2026-11 citation
    re-matcher.

    stale_days restricts the run to journals whose refresh stamp
    (journals.openalex_payload_at) is older than that many days (missing
    stamp = oldest), so the weekly wave can rotate through the corpus in
    capped slices and upstream host_organization corrections keep
    landing; limit then caps one run's slice. The stamp is written per
    fetched chunk whether or not the payload changed — ingest skips
    duplicates, so source_records.harvested_at cannot serve. A 404
    journal stays unstamped and retries on the next slice."""
    todo: list[str] = []
    if stale_days is not None:
        now = datetime.now(UTC)
        cutoff = now - timedelta(days=stale_days)
        disputed_cutoff = now - timedelta(days=DISPUTED_STALE_DAYS)
        rows = (
            await session.execute(
                select(Journal.openalex_id, Journal.openalex_payload_at, DISPUTED_BY_OPENALEX)
                .where(Journal.openalex_id.is_not(None))
                .order_by(Journal.openalex_payload_at.nulls_first())
            )
        ).all()
        # Journals where OpenAlex sits on one side of a listed disagreement
        # go first and on a shorter clock: the public discrepancy page
        # shows their OpenAlex value, and upstream may have fixed it since.
        disputed = [
            pk for pk, at, hit in rows if pk and hit and (at is None or at < disputed_cutoff)
        ]
        queued = set(disputed)
        todo = disputed + [
            pk for pk, at, _ in rows if pk and pk not in queued and (at is None or at < cutoff)
        ]
    else:
        todo = sorted(
            pk
            for (pk,) in (
                await session.execute(
                    select(Journal.openalex_id).where(Journal.openalex_id.is_not(None))
                )
            ).all()
            if pk is not None
        )
    if limit is not None:
        todo = todo[:limit]
    stats: dict[str, int] = {
        "selected": len(todo),
        "ingested": 0,
        "missing": 0,
        "failed": 0,
    }
    if not todo:
        return stats
    ingest = IngestSession(session)
    await ingest.start_run(SOURCE, ENTITY_TYPE, "refresh", {"route": "refresh", "per_id": True})
    # Fetch in chunks and commit per chunk: one paced_single_gets over all
    # ids would hold every payload in memory for the whole run — a kill
    # wave then loses the entire run, and on this 14 GB host it competes
    # with rebuilds and other sweeps. A kill now loses only the current
    # chunk; reruns re-fetch everything anyway.
    chunk_size = 2_000
    for start in range(0, len(todo), chunk_size):
        chunk = todo[start : start + chunk_size]
        # A fresh client per chunk: one long-lived client's keepalive
        # sockets die during the between-chunk ingest gap (Cloudflare
        # closes idle connections), and the next burst then hangs on
        # dead sockets before its retry chain reconnects — chunk wall
        # time ballooned from minutes to an hour that way.
        client_kwargs: dict[str, Any] = {}
        if api_key := get_settings().openalex_api_key:
            client_kwargs["api_key"] = api_key
        async with OpenAlexClient(**client_kwargs) as chunk_client:
            payloads, failed = await paced_single_gets(
                chunk_client.sources.get, [f"https://openalex.org/{pk}" for pk in chunk]
            )
        stats["failed"] += len(failed)
        if failed:
            logger.warning(
                "journals refresh: %d lookups failed, e.g. %s",
                len(failed),
                sorted(failed)[:5],
            )
        page: list[tuple[str, dict[str, Any]]] = []
        fetched: list[str] = []
        stamped: set[str] = set()
        for pk in chunk:
            entity = payloads.get(f"https://openalex.org/{pk}")
            payload = payload_dict(entity)
            if payload is None:
                stats["missing"] += 1
                continue
            fetched.append(pk)
            page.append((pk, payload))
            if len(page) >= PER_PAGE:
                await ingest.ingest_records(page)
                stats["ingested"] += await _upsert_journal_page(
                    session, [p for _, p in page], stamped_ids=stamped
                )
                page = []
        await ingest.ingest_records(page)
        stats["ingested"] += await _upsert_journal_page(
            session, [p for _, p in page], stamped_ids=stamped
        )
        # Stamp any fetched rows that _upsert_journal_page skipped (no valid
        # issn_l or re-keyed upstream) so the stale slice advances past them.
        unstamped = [pk for pk in fetched if pk not in stamped]
        if unstamped:
            await journals_write_lock(session)
            await session.execute(
                update(Journal)
                .where(Journal.openalex_id.in_(unstamped))
                .values(openalex_payload_at=datetime.now(UTC))
            )
        await ingest.commit()
        logger.info(
            "journals refresh: %d/%d ids done",
            min(start + chunk_size, len(todo)),
            len(todo),
        )
    pruned = await prune_orphan_issn_map(session)
    stats["issn_map_pruned"] = pruned
    final = await ingest.finish_run("completed", stats)
    await session.commit()
    return final


async def harvest_journals(
    session: AsyncSession,
    limit: int | None = None,
    seed_only: bool = False,
    sweep_all: bool = False,
    refresh_existing: bool = False,
    refresh_stale_days: int | None = None,
    refresh_stale_limit: int | None = None,
) -> dict:
    """Refresh route: seed deal ISSNs (keyless batches) plus the delta of
    works-referenced journals (free singletons). sweep_all=True runs the
    full listing sweep instead of the delta — a rare manual operation,
    not a per-refresh step: journal metadata does not change every
    refresh and the sweep costs credits. refresh_existing=True re-fetches
    every stored journal (free singletons) for upstream corrections such
    as citation re-matches; it replaces the delta step.
    refresh_stale_days re-fetches only stored journals whose latest
    payload is older than that many days (oldest first), capped by
    refresh_stale_limit, so a weekly wave rotates through the corpus;
    the delta step still runs for journals missing from the table."""
    client_kwargs: dict[str, Any] = {}
    api_key = get_settings().openalex_api_key
    if api_key:
        client_kwargs["api_key"] = api_key
    async with OpenAlexClient(**client_kwargs) as client:
        # Institution OpenAlex ids resolve lazily in each institution's
        # stats harvest (resolve_institution_openalex_id); the journals
        # harvest itself is institution-neutral.
        seed_stats = await seed_deal_journals(client, session)
        await session.commit()
        main_stats: dict = {}
        if not seed_only:
            if refresh_existing:
                main_stats = await refresh_existing_journals(session, limit)
            elif refresh_stale_days is not None:
                refresh_stats = await refresh_existing_journals(
                    session, refresh_stale_limit, stale_days=refresh_stale_days
                )
                # The delta still runs: it adds journals missing from the
                # table, the stale slice only refreshes stored ones.
                delta_stats = await harvest_journals_delta(client, session, limit)
                main_stats = {
                    "route": "refresh-stale",
                    "refresh": refresh_stats,
                    "delta": delta_stats,
                }
            elif sweep_all:
                main_stats = await sweep_all_sources(client, session, limit)
            else:
                main_stats = await harvest_journals_delta(client, session, limit)
    # apc_prices feed the list price columns.
    await refresh_apcs(session)
    return {"seed": seed_stats, "delta": main_stats}


async def refresh_publisher_links(session: AsyncSession) -> int:
    """Link journals.publisher_id where the name matches a known publisher
    (deal publishers only; OpenAlex's long tail stays as publisher_name)."""
    await journals_write_lock(session)
    result = cast(
        CursorResult[Any],
        await session.execute(
            text(
                "UPDATE journals AS j "
                "SET publisher_id = p.id "
                "FROM publishers AS p "
                "WHERE j.publisher_name IS NOT NULL "
                "AND btrim(j.publisher_name) <> '' "
                "AND lower(btrim(j.publisher_name)) = lower(btrim(p.name)) "
                "AND j.publisher_id IS DISTINCT FROM p.id"
            )
        ),
    )
    await session.commit()
    return int(result.rowcount or 0)
