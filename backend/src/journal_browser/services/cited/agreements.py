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
    CitedReferenceRollup,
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
from .common import _F, _as_float, _export, _join_authors, _ratio, _raw_csv
from .filters import (
    CitedFilters,
    can_use_rollup,
    conditions,
    need_condition,
    open_oa_condition,
    rollup_conditions,
    rollup_count,
    rollup_open_oa_condition,
    unit_count,
)
from .oa_trend import MIN_KNOWN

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
    join_authors = unit == "authors"
    stmt = (
        select(
            _F.read_deal_id,
            unit_count(unit, author_joined=join_authors),
            unit_count(unit, _served_cond(filters), author_joined=join_authors),
            func.count(distinct(_F.pure_uuid)),
        )
        .where(*conditions(institution, filters), _F.read_deal_id.is_not(None))
        .group_by(_F.read_deal_id)
        .offset(0)
    )
    if join_authors:
        stmt = _join_authors(stmt, institution, filters, outer=True)
    return stmt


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
    join_authors = unit == "authors"
    stmt = (
        select(
            _F.read_deal_id,
            _F.citing_year,
            unit_count(unit, _served_cond(filters), author_joined=join_authors),
        )
        .where(
            *conditions(institution, filters),
            _F.read_deal_id.is_not(None),
        )
        .group_by(_F.read_deal_id, _F.citing_year)
        .offset(0)
    )
    if join_authors:
        stmt = _join_authors(stmt, institution, filters, outer=True)
    return stmt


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
    """Per (read deal, top publisher): references under the deal (preferring
    needs-access rows, with all rows as fallback so open-only filters like
    oa=gold still resolve a publisher drawer)."""
    return (
        select(
            _F.read_deal_id,
            _F.top_publisher_id,
            func.count().filter(need_condition(filters)),
            func.count(),
        )
        .where(
            *conditions(institution, filters),
            _F.read_deal_id.is_not(None),
            _F.top_publisher_id.is_not(None),
        )
        .group_by(_F.read_deal_id, _F.top_publisher_id)
    )


def _publisher_by_deal(rows: list[Any]) -> dict[int, str | None]:
    """Top publisher per deal by served references (falling back to total
    references when served is zero); the no-publisher sentinel reads as None."""
    best: dict[int, tuple[tuple[int, int], str]] = {}
    for deal_id, pid, served_n, total_n in rows:
        key = None if pid == NO_PUBLISHER_ID else str(pid)
        if key is None:
            continue
        score = (int(served_n or 0), int(total_n or 0))
        cur = best.get(int(deal_id))
        if cur is None or score > cur[0]:
            best[int(deal_id)] = (score, key)
    return {deal_id: pid for deal_id, (_, pid) in best.items()}


def _publisher_open_facts_stmt(
    institution: Institution, filters: CitedFilters, unit: str, pids: list[str]
) -> Any:
    """Per (top publisher, citing year): every reference to the publisher
    in the selection and its open part. Not restricted to served rows:
    the OA columns answer "how much does this publisher offer without the
    agreement". Columns: 0 pid, 1 year, 2 refs, 3 open."""
    join_authors = unit == "authors"
    stmt = (
        select(
            _F.top_publisher_id,
            _F.citing_year,
            unit_count(unit, author_joined=join_authors),
            unit_count(unit, open_oa_condition(filters), author_joined=join_authors),
        )
        .where(*conditions(institution, filters), _F.top_publisher_id.in_(pids))
        .group_by(_F.top_publisher_id, _F.citing_year)
        .offset(0)
    )
    if join_authors:
        stmt = _join_authors(stmt, institution, filters, outer=True)
    return stmt


def _publisher_open_totals_stmt(
    institution: Institution, filters: CitedFilters, unit: str, pids: list[str]
) -> Any:
    """Whole-window totals per top publisher for non-additive units
    (cited, citing, authors), avoiding cross-year double-counting."""
    join_authors = unit == "authors"
    stmt = (
        select(
            _F.top_publisher_id,
            unit_count(unit, author_joined=join_authors),
            unit_count(unit, open_oa_condition(filters), author_joined=join_authors),
        )
        .where(*conditions(institution, filters), _F.top_publisher_id.in_(pids))
        .group_by(_F.top_publisher_id)
        .offset(0)
    )
    if join_authors:
        stmt = _join_authors(stmt, institution, filters, outer=True)
    return stmt


def _publisher_open_rollup_stmt(
    institution: Institution, filters: CitedFilters, pids: list[str]
) -> Any:
    """The rollup form of `_publisher_open_facts_stmt`."""
    return (
        select(
            CitedReferenceRollup.top_publisher_id,
            CitedReferenceRollup.citing_year,
            rollup_count(),
            rollup_count(rollup_open_oa_condition(filters)),
        )
        .where(
            *rollup_conditions(institution, filters),
            CitedReferenceRollup.top_publisher_id.in_(pids),
        )
        .group_by(CitedReferenceRollup.top_publisher_id, CitedReferenceRollup.citing_year)
        .offset(0)
    )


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

        # Open access per (top publisher, citing year) rides a second
        # batch: the publisher ids come from the served rows above.
        pids = sorted({pid for pid in top_pubs.values() if pid is not None})

        async def _q_pub_open(own: AsyncSession) -> dict[tuple[str, int], tuple[int, int]]:
            """(pid, year) -> (references, open references) for the rows'
            publishers, all references in the selection, served or not."""
            if not pids:
                return {}
            stmt = (
                _publisher_open_rollup_stmt(institution, filters, pids)
                if can_use_rollup(filters, unit)
                else _publisher_open_facts_stmt(institution, filters, unit, pids)
            )
            return {
                (str(row[0]), int(row[1])): (int(row[2] or 0), int(row[3] or 0))
                for row in await own.execute(stmt)
            }

        async def _q_pub_totals(own: AsyncSession) -> dict[str, tuple[int, int]]:
            if not pids or unit == "references":
                return {}
            stmt = _publisher_open_totals_stmt(institution, filters, unit, pids)
            return {
                str(row[0]): (int(row[1] or 0), int(row[2] or 0)) for row in await own.execute(stmt)
            }

        pub_open, pub_totals = await together(session, [_q_pub_open, _q_pub_totals])
        per_pid: dict[str, dict[int, tuple[int, int]]] = {}
        for (pid, year), counts in pub_open.items():
            per_pid.setdefault(pid, {})[year] = counts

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
            pid = top_pubs.get(deal_id)
            per_year = per_pid.get(pid, {}) if pid is not None else {}
            pub_years = sorted(per_year)
            if pid is not None and unit != "references":
                pub_refs, open_refs = pub_totals.get(pid, (0, 0))
            else:
                pub_refs = sum(r for r, _ in per_year.values())
                open_refs = sum(o for _, o in per_year.values())
            open_trend = (
                CitedTrend(
                    years=pub_years,
                    values=[
                        # A year stays empty below the row floor, like every
                        # per-year open share.
                        _ratio(o, r) if r >= MIN_KNOWN else None
                        for r, o in (per_year.get(y, (0, 0)) for y in pub_years)
                    ],
                )
                if pub_years
                else None
            )
            rows.append(
                CitedAgreementRow(
                    id=deal_id,
                    name=name,
                    kind=kind,
                    evidence=evidence,
                    publisher_name=publisher_name,
                    publisher_id=pid,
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
                    publisher_references=pub_refs,
                    open_references=open_refs,
                    open_share=_ratio(open_refs, pub_refs) if pub_refs else None,
                    open_trend=open_trend,
                )
            )
        rows.sort(key=lambda r: (r.needs_access_served, r.id), reverse=direction != "asc")
        return CitedAgreementsResponse(served_needs_access=total_served, rows=rows)

    return await cache_build(FACET_CACHE, key, SNAPSHOT_TTL, _build)
