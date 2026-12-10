"""Cited-works open-access trend: how much of what researchers cite is
open now, and how much reading depends on a read agreement."""

from datetime import date
from typing import Any, Literal

from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...models import (
    CitedReferenceFact,
    CitedReferenceRollup,
    CitedWorkUnit,
    Institution,
    ReadDeal,
)
from ...queries import cache_epoch
from ...schemas import (
    CitedOaSplit,
    CitedOaTrendPoint,
    CitedOaTrendResponse,
    CitedOaTrendRow,
)
from ..cache import FACET_CACHE, SNAPSHOT_TTL, cache_build
from ..concurrency import together
from .common import _F, _ratio
from .filters import (
    OA_GROUPS,
    CitedFilters,
    can_use_rollup,
    conditions,
    covered_need_condition,
    last_complete_citing_year,
    oa_split_counts,
    rollup_conditions,
    rollup_count,
    rollup_covered_need_condition,
    rollup_oa_split_counts,
    rollup_uncovered_need_condition,
    uncovered_need_condition,
    unit_count,
)

#: A row-year with fewer known references than this gets null shares.
MIN_KNOWN = 30

#: First publication year the published axis shows; older references land
#: in `earlier`.
PUBLISHED_FROM = 1990

#: The per-(row, year) aggregate tail of every rows statement:
#: references, known, needs_read, needs_uncovered.
_ROW_AGGS = (
    unit_count("references"),
    unit_count("references", _F.oa_status.is_not(None)),
)

OaTrendAxis = Literal["citing", "published"]
OaTrendRows = Literal["faculty", "group", "institute", "publisher", "agreement"]


def _facts_year_counts(
    institution: Institution,
    filters: CitedFilters,
    axis: OaTrendAxis,
    *,
    max_pub_year: int | None = None,
) -> Any:
    """(year, references, known, OA split..., needs_read, needs_uncovered)
    grouped by the axis year over the facts."""
    year_col = _F.publication_year if axis == "published" else _F.citing_year
    stmt = select(
        year_col,
        unit_count("references"),
        unit_count("references", _F.oa_status.is_not(None)),
        *oa_split_counts("references"),
        unit_count("references", covered_need_condition(filters)),
        unit_count("references", uncovered_need_condition(filters)),
    ).where(*conditions(institution, filters))
    if axis == "published":
        stmt = stmt.where(_F.publication_year >= PUBLISHED_FROM)
        if max_pub_year is not None:
            stmt = stmt.where(_F.publication_year <= max_pub_year)
    return stmt.group_by(year_col)


def _rollup_year_counts(institution: Institution, filters: CitedFilters) -> Any:
    """Rollup-backed citing-axis twin of `_facts_year_counts`."""
    return (
        select(
            CitedReferenceRollup.citing_year,
            rollup_count(),
            rollup_count(CitedReferenceRollup.oa_status.is_not(None)),
            *rollup_oa_split_counts(),
            rollup_count(rollup_covered_need_condition(filters)),
            rollup_count(rollup_uncovered_need_condition(filters)),
        )
        .where(*rollup_conditions(institution, filters))
        .group_by(CitedReferenceRollup.citing_year)
    )


def _series_from_rows(rows: Any) -> dict[int, dict[str, Any]]:
    """Per-year dicts from either year-count statement: (year,
    references, known, one OA count per group, needs_read,
    needs_uncovered)."""
    per: dict[int, dict[str, Any]] = {}
    for row in rows:
        per[int(row[0])] = {
            "references": int(row[1] or 0),
            "known": int(row[2] or 0),
            "oa": {group: int(row[3 + gi] or 0) for gi, group in enumerate(OA_GROUPS)},
            "needs_read": int(row[3 + len(OA_GROUPS)] or 0),
            "needs_uncovered": int(row[4 + len(OA_GROUPS)] or 0),
        }
    return per


def _rows_stmt(
    institution: Institution,
    filters: CitedFilters,
    rows: OaTrendRows,
    axis: OaTrendAxis,
    *,
    max_pub_year: int | None = None,
) -> Any:
    """Per (row key, name, year): references, known, needs_read,
    needs_uncovered. One CitedWorkUnit join at one level keeps every
    reference once per unit row; publisher and agreement rows group by
    the row key only."""
    year_col = _F.publication_year if axis == "published" else _F.citing_year
    stmt = select().select_from(CitedReferenceFact)
    group_by: list[Any]
    if rows in ("faculty", "group", "institute"):
        stmt = stmt.join(
            CitedWorkUnit,
            and_(
                CitedWorkUnit.institution_id == institution.id,
                CitedWorkUnit.pure_uuid == _F.pure_uuid,
                CitedWorkUnit.level == rows,
            ),
        )
        group_by = [CitedWorkUnit.unit]
        key_cols: list[Any] = [CitedWorkUnit.unit, CitedWorkUnit.unit]
    elif rows == "publisher":
        group_by = [_F.top_publisher_id, _F.top_publisher_name]
        key_cols = [_F.top_publisher_id, _F.top_publisher_name]
    else:
        stmt = stmt.join(ReadDeal, ReadDeal.id == _F.read_deal_id)
        group_by = [ReadDeal.id, ReadDeal.name]
        key_cols = [ReadDeal.id, ReadDeal.name]
    stmt = stmt.add_columns(
        *key_cols,
        year_col,
        unit_count("references"),
        unit_count("references", _F.oa_status.is_not(None)),
        unit_count("references", covered_need_condition(filters)),
        unit_count("references", uncovered_need_condition(filters)),
    ).where(*conditions(institution, filters))
    if axis == "published":
        stmt = stmt.where(_F.publication_year >= PUBLISHED_FROM)
        if max_pub_year is not None:
            stmt = stmt.where(_F.publication_year <= max_pub_year)
    return stmt.group_by(*group_by, year_col)


def _rollup_rows_stmt(institution: Institution, filters: CitedFilters, rows: OaTrendRows) -> Any:
    """Rollup-backed citing-axis twin of `_rows_stmt` for the publisher
    and agreement rows; the rollup has no work id, so unit rows always
    ride the facts."""
    aggs = (
        rollup_count(),
        rollup_count(CitedReferenceRollup.oa_status.is_not(None)),
        rollup_count(rollup_covered_need_condition(filters)),
        rollup_count(rollup_uncovered_need_condition(filters)),
    )
    if rows == "publisher":
        return (
            select(
                CitedReferenceRollup.top_publisher_id,
                CitedReferenceRollup.top_publisher_name,
                CitedReferenceRollup.citing_year,
                *aggs,
            )
            .where(*rollup_conditions(institution, filters))
            .group_by(
                CitedReferenceRollup.top_publisher_id,
                CitedReferenceRollup.top_publisher_name,
                CitedReferenceRollup.citing_year,
            )
        )
    return (
        select(ReadDeal.id, ReadDeal.name, CitedReferenceRollup.citing_year, *aggs)
        .join(ReadDeal, ReadDeal.id == CitedReferenceRollup.read_deal_id)
        .where(*rollup_conditions(institution, filters))
        .group_by(ReadDeal.id, ReadDeal.name, CitedReferenceRollup.citing_year)
    )


def _share(known: int, part: int) -> float | None:
    """Share of the known references, null below the row floor."""
    return _ratio(part, known) if known >= MIN_KNOWN else None


def _first_last(
    values: list[float | None],
    years: list[int],
    *,
    complete: int | None = None,
) -> tuple[float | None, float | None]:
    """Average of the first two and last two complete years; a null
    member keeps the average null. A year above `complete` (the last
    complete citing year) never counts, so an opt-in partial window does
    not swing the averages."""

    def avg(subset: list[float | None]) -> float | None:
        values = [v for v in subset if v is not None]
        if not subset or len(values) != len(subset):
            return None
        return sum(values) / len(values)

    if complete is None:
        complete = date.today().year - 1
    count = sum(1 for y in years if y <= complete)
    head = values[:2] if count >= 2 else []
    tail = values[count - 2 : count] if count >= 2 else []
    return avg(head), avg(tail)


def _build_row(
    key: str,
    name: str | None,
    total: int,
    years: list[int],
    per_year: dict[int, tuple[int, int, int, int]],
    *,
    complete: int,
) -> CitedOaTrendRow:
    """Assemble one row; per_year maps the year to (references, known,
    needs_read, needs_uncovered)."""
    open_share: list[float | None] = []
    reliance: list[float | None] = []
    for year in years:
        _, known, needs_read, needs_uncovered = per_year.get(year, (0, 0, 0, 0))
        open_share.append(_share(known, known - needs_read - needs_uncovered))
        reliance.append(_share(known, needs_read))
    open_first, open_last = _first_last(open_share, years, complete=complete)
    reliance_first, reliance_last = _first_last(reliance, years, complete=complete)
    return CitedOaTrendRow(
        key=key,
        name=name,
        references=total,
        open_share=open_share,
        reliance=reliance,
        open_first=open_first,
        open_last=open_last,
        reliance_first=reliance_first,
        reliance_last=reliance_last,
    )


def _rows_from_pairs(
    pairs: Any, years: list[int], limit: int, *, complete: int
) -> list[CitedOaTrendRow]:
    """Rows from (key, name, year, references, known, needs_read,
    needs_uncovered) tuples: ranked by references, the top `limit`."""
    agg: dict[str, dict[int, tuple[int, int, int, int]]] = {}
    names: dict[str, str | None] = {}
    totals: dict[str, int] = {}
    for key, name, year, refs, known, needs_read, needs_uncovered in pairs:
        # "none" is the API's sentinel for the null publisher.
        k = "none" if key is None else str(key)
        agg.setdefault(k, {})[int(year)] = (
            int(refs or 0),
            int(known or 0),
            int(needs_read or 0),
            int(needs_uncovered or 0),
        )
        if name is not None and names.get(k) is None:
            names[k] = str(name)
        totals[k] = totals.get(k, 0) + int(refs or 0)
    ranked = sorted(totals, key=lambda k: (-totals[k], k))[:limit]
    return [
        _build_row(k, names.get(k), totals[k], years, agg[k], complete=complete) for k in ranked
    ]


async def oa_trend(
    session: AsyncSession,
    institution: Institution,
    filters: CitedFilters,
    *,
    axis: OaTrendAxis = "citing",
    rows: OaTrendRows = "faculty",
    rows_limit: int = 25,
) -> CitedOaTrendResponse:
    """Per-year open-access split of the filtered references, with one
    rows table per unit level, publisher or read agreement."""
    epoch = await cache_epoch(session)
    complete = last_complete_citing_year()
    key = ("cited_oa_trend", institution.id, filters, axis, rows, rows_limit, complete, epoch)

    async def _build() -> CitedOaTrendResponse:
        rollup = axis == "citing" and can_use_rollup(filters, "references")
        rows_rollup = rollup and rows in ("publisher", "agreement")
        max_pub_year = complete if axis == "published" else None

        async def _series(own: AsyncSession) -> dict[int, dict[str, Any]]:
            stmt = (
                _rollup_year_counts(institution, filters)
                if rollup
                else _facts_year_counts(institution, filters, axis, max_pub_year=max_pub_year)
            )
            return _series_from_rows(list(await own.execute(stmt)))

        async def _earlier(own: AsyncSession) -> int:
            if axis != "published":
                return 0
            stmt = select(func.count()).where(
                *conditions(institution, filters), _F.publication_year < PUBLISHED_FROM
            )
            return int((await own.execute(stmt)).scalar() or 0)

        series, earlier = await together(session, [_series, _earlier])
        years = sorted(y for y in series if axis == "citing" or y <= complete)

        async def _rows(own: AsyncSession) -> list[CitedOaTrendRow]:
            stmt = (
                _rollup_rows_stmt(institution, filters, rows)
                if rows_rollup
                else _rows_stmt(institution, filters, rows, axis, max_pub_year=max_pub_year)
            )
            return _rows_from_pairs(
                list(await own.execute(stmt)), years, rows_limit, complete=complete
            )

        built_rows = (await together(session, [_rows]))[0]

        point_series = [
            CitedOaTrendPoint(
                year=year,
                references=series[year]["references"],
                known=series[year]["known"],
                oa=CitedOaSplit(**series[year]["oa"]),
                needs_read=series[year]["needs_read"],
                needs_uncovered=series[year]["needs_uncovered"],
            )
            for year in years
        ]
        return CitedOaTrendResponse(
            axis=axis,
            years=years,
            earlier=earlier,
            series=point_series,
            rows=built_rows,
        )

    return await cache_build(FACET_CACHE, key, SNAPSHOT_TTL, _build)
