import asyncio
import contextlib
import logging
import xml.etree.ElementTree as ET
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...config import get_settings
from ...ingest import IngestSession
from ...models import Work
from .store import backfill_cerif, retire_absent, upsert_work
from .transport import (
    CRIS_PUBLICATIONS_SET,
    DEFAULT_YEAR_SET,
    MAX_TOKEN_RESTARTS,
    PREFIX_CERIF,
    PREFIX_DC,
    SOURCE,
    Pacer,
    PureOaiError,
    _oai_pages,
    oai_tag,
)
from .xmlrecords import (
    cerif_publication_fields,
    header_fields,
    pure_uuid_for,
    record_payload,
    year_for_set,
)

logger = logging.getLogger(__name__)


async def _ingest_oai_record(
    ingest: IngestSession,
    record: ET.Element,
    *,
    institution_id: int,
    year: int,
    run_id: int,
    entity_type: str,
) -> str:
    """Store one <record> verbatim + upsert the canonical row; returns kind."""
    oai_identifier, datestamp, _set_specs, status = header_fields(record)
    if status == "deleted":
        # deletedRecord=no on this endpoint, so a deleted header is an anomaly.
        ingest.parse_failures += 1
        ingest.records_seen += 1
        logger.warning(
            "deleted record header on endpoint with deletedRecord=no: %s (%s)",
            oai_identifier,
            datestamp,
        )
        return "deleted"
    _, payload = record_payload(record)
    if entity_type == "work_cerif":
        metadata = record.find(oai_tag("metadata"))
        cerif = cerif_publication_fields(metadata)
        if cerif:
            payload["cerif"] = cerif
    kind, _ = await ingest.ingest_record(oai_identifier, payload)
    if entity_type == "work":
        await upsert_work(
            ingest.session, payload, institution_id=institution_id, year=year, run_id=run_id
        )
    elif entity_type == "work_cerif" and payload.get("cerif"):
        await backfill_cerif(
            ingest.session,
            pure_uuid_for(oai_identifier),
            payload["cerif"],
            institution_id=institution_id,
        )
        # work_pure_authors is not written here: the nightly
        # backfill_pure_authors is its single owner (E6, owner A) and
        # rebuilds the edges from the full-export versions anyway.
    return kind


# ── Set harvest (producer/consumer, per-page commit) ─────────────────────────

# Producer->consumer queue item: (records, token progress attrs) per page;
# None is the end sentinel.
PageItem = tuple[list[ET.Element], dict[str, str]] | None


async def _produce_oai_pages(
    base_url: str,
    base_params: dict[str, str],
    set_spec: str,
    pacer: Pacer,
    stats: dict[str, Any],
    queue: asyncio.Queue[PageItem],
) -> None:
    """Drive the resumption chain onto the queue; restart on badResumptionToken."""
    try:
        for attempt in range(MAX_TOKEN_RESTARTS + 1):
            try:
                async for page, token_attrs in _oai_pages(
                    base_url, "ListRecords", base_params, "record", pacer
                ):
                    await queue.put((page, token_attrs))
                return
            except PureOaiError as exc:
                if exc.code != "badResumptionToken" or attempt == MAX_TOKEN_RESTARTS:
                    raise
                stats["token_restarts"] += 1
                logger.warning(
                    "badResumptionToken on set %s (attempt %s); restarting set",
                    set_spec,
                    attempt + 1,
                )
    finally:
        task = asyncio.current_task()
        if task is not None and task.cancelling() == 0:
            await queue.put(None)


async def _consume_oai_pages(
    ingest: IngestSession,
    queue: asyncio.Queue[PageItem],
    stats: dict[str, Any],
    *,
    institution_id: int,
    year: int,
    entity_type: str,
    limit: int | None,
) -> None:
    """Parse + ingest a page, then commit it (a crash loses at most one page)."""
    assert ingest.run_id is not None  # start_run completes before this task starts
    while True:
        item = await queue.get()
        if item is None:
            break
        page, token_attrs = item
        stats["pages"] += 1
        if token_attrs.get("complete_list_size", "").isdigit():
            stats["complete_list_size"] = int(token_attrs["complete_list_size"])
        limit_reached = False
        for record in page:
            try:
                kind = await _ingest_oai_record(
                    ingest,
                    record,
                    institution_id=institution_id,
                    year=year,
                    run_id=ingest.run_id,
                    entity_type=entity_type,
                )
            except (PureOaiError, ET.ParseError) as exc:
                # Record-level parse problems leave the session healthy;
                # DB-level errors must propagate (the transaction is dead).
                await ingest.record_parse_failure(
                    {"source_pk": None, "reason": f"{type(exc).__name__}: {exc}"}
                )
                continue
            stats[kind] += 1
            if limit is not None and ingest.records_seen >= limit:
                stats["limit_reached"] = True
                limit_reached = True
                break
        await ingest.commit()
        if limit_reached:
            break


async def _harvest_set(
    ingest: IngestSession,
    set_spec: str,
    metadata_prefix: str,
    *,
    base_url: str,
    institution_id: int,
    from_date: str | None = None,
    until_date: str | None = None,
    limit: int | None = None,
    pacer: Pacer | None = None,
) -> dict[str, Any]:
    """ListRecords over one set with resumption; restart on badResumptionToken."""
    settings = get_settings()
    pacer = pacer or Pacer(settings.pure_oai_min_spacing)
    base_params = {"metadataPrefix": metadata_prefix, "set": set_spec}
    if from_date:
        base_params["from"] = from_date
    if until_date:
        base_params["until"] = until_date

    stats: dict[str, Any] = {
        "pages": 0,
        "token_restarts": 0,
        "new": 0,
        "duplicate": 0,
        "deleted": 0,
        "complete_list_size": None,
    }
    queue: asyncio.Queue[PageItem] = asyncio.Queue(maxsize=3)
    prod = asyncio.create_task(
        _produce_oai_pages(base_url, base_params, set_spec, pacer, stats, queue)
    )
    year = year_for_set(set_spec) or 0
    cons = asyncio.create_task(
        _consume_oai_pages(
            ingest,
            queue,
            stats,
            institution_id=institution_id,
            year=year,
            entity_type=ingest.entity_type or "work",
            limit=limit,
        )
    )
    try:
        await cons
    finally:
        if not prod.done():
            prod.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await prod
    if not prod.cancelled():
        exc = prod.exception()
        if exc is not None:
            raise exc
    return stats


# Full sweep = every configured window year (settings.data_window_*). Drives
# the retirement pass (works absent from a full sweep are marked, never deleted).
#
# Retirement is scoped to the swept years and refused unless the sweep is
# provably complete: a capped listing, a failed year set, a year that
# returns nothing while the institution holds works there, or an absent
# share over RETIRE_MAX_ABSENT_FRACTION all leave retirement off. This is
# what makes --full-sweep safe as the weekly stage, not just at install.
RETIRE_MAX_ABSENT_FRACTION = 0.10


def _window_span(institution) -> list[int]:
    """Every year a full sweep must cover: the data window through the
    current year (window_years alone stops short when data_window_end is
    set below the current year, which would drop that year's weekly
    refresh)."""
    import datetime as dt

    return list(range(institution.data_window_start, dt.date.today().year + 1))


async def harvest_pure_years(
    session: AsyncSession,
    institution,
    years: list[int] | None,
    *,
    limit: int | None = None,
    full_sweep: bool = False,
) -> dict[str, Any]:
    """Harvest one institution's publications:year{Y} sets (oai_dc) into
    source_records + works.

    One harvest_run per year set. full_sweep=True covers every window year
    of the institution in one go (`years=None` computes the span) and
    retires works absent from the sweep afterwards — scoped to the swept
    years, and only when the sweep provably completed: no --limit cap, no
    failed year set, no year that returned nothing while the institution
    holds works there, and an absent share within RETIRE_MAX_ABSENT_FRACTION.
    """
    base_url = institution.pure_oai_base_url
    if not base_url:
        raise ValueError(f"institution {institution.code!r} has no pure_oai_base_url")
    if full_sweep:
        span = _window_span(institution)
        if years is None:
            years = span
        elif set(years) != set(span):
            raise ValueError(f"full_sweep requires every window year {span}, got {sorted(years)}")
        if limit is not None:
            # A capped listing is a partial listing: retirement would stamp
            # works the cap never reached.
            raise ValueError("full_sweep cannot combine --limit with retirement")
    elif years is None:
        raise ValueError("years is required unless full_sweep computes the span")
    stats: dict[str, Any] = {"sets": {}}
    totals = {"records_seen": 0, "records_stored": 0, "parse_failures": 0}
    run_ids: list[int] = []
    for year in years:
        set_spec = DEFAULT_YEAR_SET.format(year=year)
        ingest = IngestSession(session)
        config = {
            "base_url": base_url,
            "metadata_prefix": PREFIX_DC,
            "full_sweep": full_sweep,
        }
        await ingest.start_run(SOURCE, "work", set_spec, config, institution_id=institution.id)
        assert ingest.run_id is not None
        run_ids.append(ingest.run_id)
        try:
            set_stats = await _harvest_set(
                ingest,
                set_spec,
                PREFIX_DC,
                base_url=base_url,
                institution_id=institution.id,
                limit=limit,
            )
        except Exception as exc:
            # Commit the failed-run marker: finish_run only flushes, and the
            # re-raise would otherwise roll the run row back into nothing.
            await ingest.finish_run("failed", {"error": f"{type(exc).__name__}: {exc}"[:200]})
            with contextlib.suppress(Exception):
                await session.commit()
            raise
        final = await ingest.finish_run("completed", set_stats)
        await ingest.commit()
        stats["sets"][set_spec] = final
        for key in totals:
            totals[key] += final.get(key, 0) or 0
    # Retirement is only sound against the runs of THIS sweep: per-year sets
    # each get their own harvest_run, so retiring against only the last run
    # would retire every other year. It never fires on a partial harvest:
    # any failed set raised above, and the guards below refuse on the rest.
    stats["retired"] = 0
    if full_sweep:
        stats["retired"] = await _retire_swept(session, institution, years, run_ids, stats)
    await session.commit()
    stats.update(totals)
    return stats


async def _retire_swept(
    session: AsyncSession,
    institution,
    years: list[int],
    run_ids: list[int],
    stats: dict[str, Any],
) -> int:
    """Retire the institution's active works inside the swept year span
    that none of this sweep's runs saw — unless a guard refuses: a year
    set that returned no records while active works exist there, or an
    absent share over RETIRE_MAX_ABSENT_FRACTION. Refusals leave every
    retirement stamp off and name the reason in stats["retire_refused"]."""
    scope = (
        Work.institution_id == institution.id,
        Work.retired_at.is_(None),
        Work.year.between(min(years), max(years)),
    )
    active_scope = await session.scalar(select(func.count()).select_from(Work).where(*scope)) or 0
    if not active_scope:
        return 0
    absent = (
        await session.scalar(
            select(func.count()).select_from(Work).where(*scope, Work.last_seen_run.not_in(run_ids))
        )
        or 0
    )
    stats["retire_absent"] = absent
    for set_spec, final in sorted(stats["sets"].items()):
        if (final.get("records_seen") or 0) == 0:
            year = year_for_set(set_spec)
            if year is not None and (
                await session.scalar(
                    select(func.count()).select_from(Work).where(*scope, Work.year == year)
                )
            ):
                reason = (
                    f"{set_spec} completed without records while the institution holds "
                    "active works in that year; retirement refused"
                )
                logger.warning("retirement refused for %s: %s", institution.code, reason)
                stats["retire_refused"] = reason
                return 0
    fraction = absent / active_scope
    if fraction > RETIRE_MAX_ABSENT_FRACTION:
        reason = (
            f"{absent} of {active_scope} in-scope active works were absent from the sweep "
            f"({fraction:.1%} > {RETIRE_MAX_ABSENT_FRACTION:.0%} bound); retirement refused"
        )
        logger.warning("retirement refused for %s: %s", institution.code, reason)
        stats["retire_refused"] = reason
        return 0
    return await retire_absent(session, run_ids, institution.id, years=(min(years), max(years)))


async def harvest_pure_cerif(
    session: AsyncSession,
    institution,
    *,
    limit: int | None = None,
) -> dict[str, Any]:
    """Enrichment pass: openaire_cris_publications over oai_cerif_openaire.

    Stores records verbatim (entity_type=work_cerif) and backfills
    cerif_issn/publisher/doi/oa_status onto matching works rows.
    """
    base_url = institution.pure_oai_base_url
    if not base_url:
        raise ValueError(f"institution {institution.code!r} has no pure_oai_base_url")
    ingest = IngestSession(session)
    config = {"base_url": base_url, "metadata_prefix": PREFIX_CERIF}
    await ingest.start_run(
        SOURCE, "work_cerif", CRIS_PUBLICATIONS_SET, config, institution_id=institution.id
    )
    try:
        set_stats = await _harvest_set(
            ingest,
            CRIS_PUBLICATIONS_SET,
            PREFIX_CERIF,
            base_url=base_url,
            institution_id=institution.id,
            limit=limit,
        )
    except Exception as exc:
        await ingest.finish_run("failed", {"error": f"{type(exc).__name__}: {exc}"[:200]})
        with contextlib.suppress(Exception):
            await session.commit()
        raise
    final = await ingest.finish_run("completed", set_stats)
    await ingest.commit()
    return final
