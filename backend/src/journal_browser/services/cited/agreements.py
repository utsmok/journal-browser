"""/cited/agreements: what each current read agreement serves.

All counts come from `cited_reference_facts` rows through the selected
unit (the facts carry read_deal_id; the rollup has no work id, so the
distinct citing works and the unit breadth need the facts anyway). A
read deal is current when its end_year is null or from the current year
on, the same rule the projection's read matching applies; deals that
serve nothing still get a row, so "which agreements serve little" reads
straight off the table.
"""

from datetime import date
from typing import Any

from fastapi.responses import Response
from sqlalchemy import and_, case, distinct, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...models import (
    NO_PUBLISHER_ID,
    CitedWorkUnit,
    Deal,
    Institution,
    Publisher,
    ReadDeal,
)
from ...queries import cache_epoch
from ...schemas import (
    CitedAgreementRow,
    CitedAgreementsResponse,
    CitedDealBrief,
    CitedTrend,
)
from ..cache import FACET_CACHE, SNAPSHOT_TTL, cache_build
from ..concurrency import together
from ..export_cache import export_keep
from .common import _F, _as_float, _export, _ratio, _raw_csv
from .filters import CitedFilters, conditions, need_condition, unit_count

#: Faculties and groups per row come from cited_work_units at these levels.
_BREADTH_LEVELS = ("faculty", "group")


def _current_deal_cond() -> Any:
    return ReadDeal.end_year.is_(None) | (ReadDeal.end_year >= date.today().year)


async def _read_deals(session: AsyncSession, institution: Institution) -> list[Any]:
    stmt = (
        select(
            ReadDeal.id,
            ReadDeal.name,
            ReadDeal.kind,
            ReadDeal.evidence,
            ReadDeal.publisher_name,
            ReadDeal.deal_id,
        )
        .where(ReadDeal.institution_id == institution.id, _current_deal_cond())
        .order_by(ReadDeal.id)
    )
    return list(await session.execute(stmt))


async def _deal_briefs(session: AsyncSession, deal_ids: list[int]) -> dict[int, CitedDealBrief]:
    """Linked publishing deal briefs (read_publish deals point at one),
    named by the deal's publisher like the publisher rows' deal briefs."""
    if not deal_ids:
        return {}
    stmt = (
        select(Deal.id, func.coalesce(Publisher.name, Deal.consortium), Deal.end_year)
        .outerjoin(Publisher, Publisher.id == Deal.publisher_id)
        .where(Deal.id.in_(deal_ids))
    )
    return {
        int(row[0]): CitedDealBrief(id=int(row[0]), name=row[1], end_year=row[2])
        for row in await session.execute(stmt)
    }


def _served_cond(filters: CitedFilters) -> Any:
    """Needs-access references this deal serves."""
    return need_condition(filters)


def _agg_stmt(institution: Institution, filters: CitedFilters, unit: str) -> Any:
    """Per read deal: references, needs-access served and distinct citing
    works. Columns: 0 deal_id, 1 refs, 2 served, 3 citing_works."""
    return (
        select(
            _F.read_deal_id,
            unit_count(unit),
            unit_count(unit, _served_cond(filters)),
            func.count(distinct(_F.pure_uuid)),
        )
        .where(*conditions(institution, filters), _F.read_deal_id.is_not(None))
        .group_by(_F.read_deal_id)
        .offset(0)
    )


def _breadth_stmt(institution: Institution, filters: CitedFilters) -> Any:
    """Per read deal: distinct faculties and groups of the citing works.
    The unit join runs over distinct (deal, work) pairs, so a work with
    several units never multiplies the reference counts of `_agg_stmt`.
    Columns: 0 deal_id, 1 faculties, 2 groups."""
    wu = CitedWorkUnit
    pairs = (
        select(_F.read_deal_id.label("deal_id"), _F.pure_uuid.label("pure_uuid"))
        .where(*conditions(institution, filters), _F.read_deal_id.is_not(None))
        .distinct()
        .subquery()
    )
    return (
        select(
            pairs.c.deal_id,
            func.count(distinct(case((wu.level == "faculty", wu.unit), else_=None))),
            func.count(distinct(case((wu.level == "group", wu.unit), else_=None))),
        )
        .select_from(pairs)
        .join(
            wu,
            and_(
                wu.institution_id == institution.id,
                wu.pure_uuid == pairs.c.pure_uuid,
                wu.level.in_(_BREADTH_LEVELS),
            ),
        )
        .group_by(pairs.c.deal_id)
        .offset(0)
    )


def _trend_stmt(institution: Institution, filters: CitedFilters, unit: str) -> Any:
    """Needs-access served per (read deal, citing year)."""
    return (
        select(
            _F.read_deal_id,
            _F.citing_year,
            unit_count(unit, _served_cond(filters)),
        )
        .where(
            *conditions(institution, filters),
            _F.read_deal_id.is_not(None),
        )
        .group_by(_F.read_deal_id, _F.citing_year)
        .offset(0)
    )


def _median_stmt(institution: Institution, filters: CitedFilters) -> Any:
    """Median age of the served references per read deal."""
    return (
        select(
            _F.read_deal_id,
            func.percentile_cont(0.5).within_group(_F.age_years.asc()),
        )
        .where(
            *conditions(institution, filters),
            _F.read_deal_id.is_not(None),
            _F.age_years.is_not(None),
        )
        .group_by(_F.read_deal_id)
    )


def _publisher_stmt(institution: Institution, filters: CitedFilters):
    """Per (read deal, top publisher): served references, so a row can
    open the drawer of its biggest served publisher."""
    return (
        select(_F.read_deal_id, _F.top_publisher_id, func.count())
        .where(
            *conditions(institution, filters),
            need_condition(filters),
            _F.read_deal_id.is_not(None),
            _F.top_publisher_id.is_not(None),
        )
        .group_by(_F.read_deal_id, _F.top_publisher_id)
    )


def _publisher_by_deal(rows: list[Any]) -> dict[int, str | None]:
    """Top publisher per deal by served references; the no-publisher
    sentinel reads as None (unknown publisher has no drawer)."""
    best: dict[int, tuple[int, str]] = {}
    for deal_id, pid, n in rows:
        key = None if pid == NO_PUBLISHER_ID else str(pid)
        if key is None:
            continue
        cur = best.get(int(deal_id))
        if cur is None or int(n) > cur[0]:
            best[int(deal_id)] = (int(n), key)
    return {deal_id: pid for deal_id, (_, pid) in best.items()}


async def agreements_csv(
    session: AsyncSession,
    institution: Institution,
    filters: CitedFilters,
    *,
    unit: str,
    direction: str = "desc",
) -> Response:
    """The agreements table as CSV, kept as a file after the first
    download (export_cache.py)."""
    key, kept = await _export(session, institution, "cited-agreements", filters, unit, direction)
    if kept is not None:
        return kept
    data = await agreements(session, institution, filters, unit=unit, direction=direction)
    fields = list(CitedAgreementRow.model_fields)
    rows = []
    for r in data.rows:
        dump = r.model_dump()
        rows.append([dump[f] for f in fields])
    return export_keep(key, _raw_csv(institution, "cited-agreements", fields, rows))


async def agreements(
    session: AsyncSession,
    institution: Institution,
    filters: CitedFilters,
    *,
    unit: str,
    direction: str = "desc",
) -> CitedAgreementsResponse:
    """One row per current read agreement, sorted by needs-access served."""
    epoch = await cache_epoch(session)
    key = ("cited_agreements", institution.id, filters, unit, direction, epoch)

    async def _build() -> CitedAgreementsResponse:
        async def _q_deals(own: AsyncSession) -> list[Any]:
            return await _read_deals(own, institution)

        async def _q_agg(own: AsyncSession) -> dict[Any, Any]:
            return {int(r[0]): r for r in await own.execute(_agg_stmt(institution, filters, unit))}

        async def _q_breadth(own: AsyncSession) -> dict[int, tuple[int, int]]:
            rows = await own.execute(_breadth_stmt(institution, filters))
            return {int(r[0]): (int(r[1] or 0), int(r[2] or 0)) for r in rows}

        async def _q_trend(own: AsyncSession) -> dict[Any, dict[int, Any]]:
            per: dict[Any, dict[int, Any]] = {}
            for deal_id, year, n in await own.execute(_trend_stmt(institution, filters, unit)):
                per.setdefault(deal_id, {})[int(year)] = int(n or 0)
            return per

        async def _q_medians(own: AsyncSession) -> dict[Any, Any]:
            return {int(r[0]): r[1] for r in await own.execute(_median_stmt(institution, filters))}

        async def _q_pubs(own: AsyncSession) -> dict[int, str | None]:
            return _publisher_by_deal(
                list(await own.execute(_publisher_stmt(institution, filters)))
            )

        async def _q_briefs(own: AsyncSession) -> dict[int, CitedDealBrief]:
            deals = await _read_deals(own, institution)
            return await _deal_briefs(own, [int(r[5]) for r in deals if r[5] is not None])

        deals_rows, agg, breadth, trends, medians, briefs, top_pubs = await together(
            session,
            [
                _q_deals,
                _q_agg,
                _q_breadth,
                _q_trend,
                _q_medians,
                _q_briefs,
                _q_pubs,
            ],
        )
        total_served = sum(int(agg[int(r[0])][2] or 0) for r in deals_rows if int(r[0]) in agg)
        years = sorted({y for per in trends.values() for y in per})
        rows: list[CitedAgreementRow] = []
        for deal in deals_rows:
            deal_id, name, kind, evidence, publisher_name, linked_deal_id = (
                int(deal[0]),
                deal[1],
                deal[2],
                deal[3],
                deal[4],
                deal[5],
            )
            a = agg.get(deal_id)
            refs = int(a[1] or 0) if a else 0
            served = int(a[2] or 0) if a else 0
            rows.append(
                CitedAgreementRow(
                    id=deal_id,
                    name=name,
                    kind=kind,
                    evidence=evidence,
                    publisher_name=publisher_name,
                    publisher_id=top_pubs.get(deal_id),
                    deal=briefs.get(int(linked_deal_id)) if linked_deal_id is not None else None,
                    references=refs,
                    needs_access_served=served,
                    share=_ratio(served, total_served),
                    citing_works=int(a[3] or 0) if a else 0,
                    faculties=breadth.get(deal_id, (0, 0))[0],
                    groups=breadth.get(deal_id, (0, 0))[1],
                    median_age=_as_float(medians.get(deal_id)),
                    trend=CitedTrend(
                        years=years,
                        values=[float(trends.get(deal_id, {}).get(y) or 0) for y in years],
                    ),
                )
            )
        rows.sort(key=lambda r: (r.needs_access_served, r.id), reverse=direction != "asc")
        return CitedAgreementsResponse(served_needs_access=total_served, rows=rows)

    return await cache_build(FACET_CACHE, key, SNAPSHOT_TTL, _build)
