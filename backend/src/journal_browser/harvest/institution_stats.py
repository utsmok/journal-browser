"""Institution publication statistics (2020+ window, collect only).

One cursor-paged works harvest for the home institution with a minimal
select; payloads land in source_records, then per-journal x
year x OA-status counts and yearly trend totals are aggregated locally
(never per-request JSONB aggregation). Corresponding-author counts come
from native group_by-style count queries per year (keyless, kept as the
known approximation).
"""

import logging
from collections import Counter
from datetime import UTC, datetime
from typing import Any

from bibliofabric import ValidationError
from bibliofabric.openalex import OpenAlexClient
from sqlalchemy import delete, func, insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings, work_type_excluded
from ..ingest import IngestSession
from ..models import Institution, InstitutionTrend, InstitutionWorksStats, Journal, Work
from ..queries import work_type_not_excluded
from .common import (
    OA_STATUSES,
    openalex_budget_ok,
    openalex_work_payload,
    record_validation_failures,
    require_openalex_key,
)
from .openalex_journals import resolve_institution_openalex_id

logger = logging.getLogger(__name__)

SOURCE = "openalex"
ENTITY_TYPE = "works_stats"

PER_PAGE = 100


def openalex_id_to_pk(openalex_id: str | None) -> str:
    return (openalex_id or "").rsplit("/", 1)[-1]


def oa_status(work: dict[str, Any]) -> str:
    status = ((work.get("open_access") or {}).get("oa_status")) or "closed"
    return status if status in OA_STATUSES else "closed"


async def source_issn_map(session: AsyncSession) -> dict[str, str]:
    rows = await session.execute(select(Journal.openalex_id, Journal.issn_l))
    return {openalex_id_to_pk(s): issn_l for s, issn_l in rows.all() if s and issn_l}


async def harvest_institution_stats(
    session: AsyncSession, institution, limit: int | None = None
) -> dict[str, Any]:
    """One hosted institution's per-journal/year stats + trends from the
    OpenAlex works filter; window and ids come from the institution row."""
    skip_stats: dict[str, Any] = {}
    if not await openalex_budget_ok("institution_stats", skip_stats):
        skip_stats["skipped"] = (
            "openalex budget below the reserve (JB_OPENALEX_RESERVE_USD, resets 00:00 UTC)"
        )
        return skip_stats
    settings = get_settings()
    # The institution works filter is a cursor-priced listing; without a
    # key it would serve one page and finish 'completed' with partial
    # stats, so fail with the step named instead.
    require_openalex_key("institution_stats")
    client_kwargs: dict[str, Any] = {}
    if settings.openalex_api_key:
        client_kwargs["api_key"] = settings.openalex_api_key

    async with OpenAlexClient(**client_kwargs) as client:
        inst_id = await resolve_institution_openalex_id(client, session, institution)
        filter_set = f"institutions.id={inst_id}"
        await session.commit()

        window_from = f"{institution.data_window_start}-01-01"
        ingest = IngestSession(session)
        config = {"filter": filter_set, "from": window_from}
        await ingest.start_run(
            SOURCE, ENTITY_TYPE, filter_set, config, institution_id=institution.id
        )

        async def commit_page(_page: int, _cursor: str | None) -> None:
            await ingest.commit()

        issn_by_source = await source_issn_map(session)
        per_journal_year: Counter[tuple[str, int, str]] = Counter()
        per_year: Counter[tuple[int, str]] = Counter()
        unlinked = 0
        current_year = datetime.now(UTC).year

        # Field selection would drop keys the stored payload keeps; the full
        # work payload lands in source_records (shared store: an identical
        # payload re-harvested for another institution dedupes here; the
        # keys in ingest.PAYLOAD_DROP_KEYS are not kept).
        parse_failures: list[ValidationError] = []
        stats_stopped = False
        try:
            async for item in client.works.iterate(
                page_size=PER_PAGE,
                filters={
                    "institutions.id": inst_id,
                    "from_publication_date": window_from,
                    **(
                        {"to_publication_date": f"{institution.data_window_end}-12-31"}
                        if institution.data_window_end is not None
                        else {}
                    ),
                },
                on_page=commit_page,
                on_error="skip",
                failures=parse_failures,
            ):
                payload = openalex_work_payload(item)
                if not payload.get("id"):
                    await ingest.record_parse_failure(
                        {"source_pk": None, "reason": "work parse failure"}
                    )
                    continue
                await ingest.ingest_record(openalex_id_to_pk(payload.get("id")), payload)

                # Preprints/books are not journal output: out of every stat and
                # trend (the source record stays for provenance).
                if work_type_excluded(payload.get("type")):
                    continue

                year = payload.get("publication_year")
                if isinstance(year, int) and institution.data_window_start <= year <= (
                    institution.data_window_end
                    if institution.data_window_end is not None
                    else current_year
                ):
                    status = oa_status(payload)
                    per_year[(year, status)] += 1
                    source_pk = openalex_id_to_pk(
                        ((payload.get("primary_location") or {}).get("source") or {}).get("id")
                    )
                    issn_l = issn_by_source.get(source_pk)
                    if issn_l:
                        per_journal_year[(issn_l, year, status)] += 1
                    else:
                        unlinked += 1
                # Page-sized budget check: the works filter is a list-class,
                # credit-priced listing, so stop before spending the reserve.
                if ingest.records_seen % PER_PAGE == 0 and not await openalex_budget_ok(
                    "institution_stats"
                ):
                    stats_stopped = True
                    break
                if limit is not None and ingest.records_seen >= limit:
                    logger.info("Reached --limit %s", limit)
                    break
        except Exception as exc:
            # A listing that died mid-run: keep the payloads that landed,
            # close the run failed, and never full-replace the aggregates
            # from the partial stream. The raise fails the wave stage so
            # the scheduler reruns it.
            await record_validation_failures(ingest, parse_failures)
            await ingest.finish_run("failed", {"error": f"{type(exc).__name__}: {exc}"[:200]})
            await session.commit()
            raise

        await record_validation_failures(ingest, parse_failures)
        # Aggregates are a full replace of serving tables: they may only be
        # rewritten from a listing that ran to completion. A budget stop or
        # a --limit truncation leaves them at their previous values, and the
        # run is closed accordingly (failed for an unplanned budget stop;
        # completed-with-limit for the deliberate cap).
        if stats_stopped or limit is not None:
            if stats_stopped:
                finish: dict[str, Any] = {
                    "openalex_reserve_stop": 1,
                    "error": (
                        "OpenAlex budget reserve hit after "
                        f"{ingest.records_seen} records; aggregates left at their "
                        "previous values (rerun after the 00:00 UTC reset)"
                    ),
                }
                stats = await ingest.finish_run("failed", finish)
                await session.commit()
                return stats
            stats = await ingest.finish_run("completed", {"limit": limit})
            await session.commit()
            return stats

        finish = {"works_unlinked_to_journal": unlinked}
        stats = await ingest.finish_run("completed", finish)

        await write_journal_stats(session, institution.id, per_journal_year)
        corresponding = await _corresponding_counts(client, inst_id, institution)
        await _write_trends(session, institution.id, per_year, corresponding)
        await session.commit()
    return stats


def _zero_row(institution_id: int, keys: dict[str, Any]) -> dict[str, Any]:
    row = {f"oa_{s}": 0 for s in OA_STATUSES}
    row.update(institution_id=institution_id, **keys)
    return row


async def write_journal_stats(
    session: AsyncSession,
    institution_id: int,
    per_journal_year: Counter[tuple[str, int, str]],
    *,
    source: str = "openalex_institution_filter",
) -> None:
    """Full replace of this institution's per-journal stats rows."""
    rows: dict[tuple[str, int], dict[str, Any]] = {}
    for (issn_l, year, status), count in per_journal_year.items():
        row = rows.setdefault(
            (issn_l, year),
            _zero_row(institution_id, {"source": source, "issn_l": issn_l, "year": year}),
        )
        row[f"oa_{status}"] = count
    for row in rows.values():
        row["works_count"] = sum(row[f"oa_{s}"] for s in OA_STATUSES)
    await session.execute(
        delete(InstitutionWorksStats).where(
            InstitutionWorksStats.institution_id == institution_id,
            InstitutionWorksStats.source == source,
        )
    )
    if rows:
        await session.execute(insert(InstitutionWorksStats), list(rows.values()))
    logger.info("institution_works_stats[%s] rows: %d", source, len(rows))


async def write_pure_canon_stats(session: AsyncSession, institution: Institution) -> int:
    """Per-journal/year work counts straight from that institution's works.

    Window-bounded (institution.data_window_*): journal_flags.works_count,
    the has_works facet, and the detail-page totals describe the selected
    year span. Each row also carries the OA split of the counted works
    (works.oa_status, NULL counts as closed): the journal and publisher
    charts draw this row's split next to its count, so both must describe
    the same works. The split is only current after the OpenAlex canon sync
    has written works.oa_status, so build_openalex_works calls this again.
    """
    split = [
        func.count().filter(func.coalesce(Work.oa_status, "closed") == status).label(f"oa_{status}")
        for status in sorted(OA_STATUSES)
    ]
    rows = (
        await session.execute(
            select(
                Work.journal_issn_l.label("issn_l"),
                Work.year,
                func.count().label("works_count"),
                *split,
            )
            .where(
                Work.institution_id == institution.id,
                Work.retired_at.is_(None),
                Work.journal_issn_l.is_not(None),
                Work.year.between(
                    institution.data_window_start,
                    institution.data_window_end
                    if institution.data_window_end is not None
                    else 9999,
                ),
                # Same exclusion as the OpenAlex stats pass.
                work_type_not_excluded(Work.work_type),
            )
            .group_by(Work.journal_issn_l, Work.year)
        )
    ).all()
    payload = [
        {
            "institution_id": institution.id,
            "source": "pure_canon",
            "issn_l": row.issn_l,
            "year": row.year,
            "works_count": row.works_count,
            **{f"oa_{status}": getattr(row, f"oa_{status}") for status in sorted(OA_STATUSES)},
        }
        for row in rows
    ]
    await session.execute(
        delete(InstitutionWorksStats).where(
            InstitutionWorksStats.institution_id == institution.id,
            InstitutionWorksStats.source == "pure_canon",
        )
    )
    if payload:
        await session.execute(insert(InstitutionWorksStats), payload)
    logger.info("institution_works_stats[pure_canon] rows: %d", len(payload))
    return len(payload)


async def _corresponding_counts(
    client: OpenAlexClient, inst_id: str, institution
) -> dict[int, int]:
    """Native per-year corresponding-author counts (known approximation).

    One group_by request replaces the per-year count loop; the buckets
    only cover years the filter matches, so the window years it leaves out
    are genuinely zero and get filled in."""
    filters = {"institutions.id": inst_id, "authorships.is_corresponding": "true"}
    try:
        page = await client.works.group_by("publication_year", filters=filters)
    except Exception as exc:
        logger.warning("corresponding counts failed: %s", exc)
        return {}
    buckets: dict[int, int] = {}
    for bucket in page.results:
        if bucket.key is None:
            continue
        try:
            year = int(bucket.key)
        except (TypeError, ValueError):
            continue
        buckets[year] = bucket.count
    return {year: buckets.get(year, 0) for year in institution.window_years}


async def _write_trends(
    session: AsyncSession,
    institution_id: int,
    per_year: Counter[tuple[int, str]],
    corresponding: dict[int, int],
) -> None:
    """Full replace of the institution's yearly totals."""
    years = {year for (year, _status) in per_year} | set(corresponding)
    rows = [_zero_row(institution_id, {"year": year}) for year in sorted(years)]
    for row in rows:
        row["works_count"] = sum(
            count for (year, status), count in per_year.items() if year == row["year"]
        )
        row["corresponding_count"] = corresponding.get(row["year"])
    await session.execute(
        delete(InstitutionTrend).where(InstitutionTrend.institution_id == institution_id)
    )
    if rows:
        await session.execute(insert(InstitutionTrend), rows)
    logger.info("institution_trends years: %d", len(rows))
