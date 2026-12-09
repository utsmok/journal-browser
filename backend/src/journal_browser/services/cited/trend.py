"""Cited-works trend endpoint and CSV export."""

from collections import defaultdict
from dataclasses import replace
from typing import Any

from fastapi.responses import Response
from sqlalchemy import desc, distinct, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...models import CitedReferenceFact, CitedReferenceRollup, Institution
from ...queries import cache_epoch
from ...schemas import CitedOaShare, CitedTrendParts, CitedTrendResponse, CitedTrendSeries, OaGroups
from ..cache import FACET_CACHE, SNAPSHOT_TTL, cache_build
from ..concurrency import together
from ..export_cache import export_keep
from .common import (
    _F,
    _OA_N,
    _export,
    _join_authors,
    _oa_year_stmt,
    _pids_of,
    _publisher_names,
    _ratio,
    _raw_csv,
    _rollup_oa_year_stmt,
    _rollup_year_stmt,
    _series_year_stmt,
    _smooth,
    _year_totals,
)
from .filters import (
    OA_GROUPS,
    CitedFilters,
    can_use_rollup,
    conditions,
    rollup_conditions,
    rollup_count,
    rollup_need_condition,
    unit_count,
)


async def _per1000_denominators(
    session: AsyncSession, institution: Institution, filters: CitedFilters
) -> dict[int, int]:
    """Distinct citing works per year, before publisher filters."""
    stmt = select(_F.citing_year, func.count(distinct(_F.pure_uuid))).where(
        *conditions(institution, filters, drop="pub")
    )
    rows = await session.execute(stmt.group_by(_F.citing_year))
    return {int(year): int(n or 0) for year, n in rows}


async def _top_publisher_ids(
    session: AsyncSession, institution: Institution, filters: CitedFilters, unit: str, limit: int
) -> list[str]:
    """The largest publishers by the active unit metric in the filtered
    set; the unknown-publisher row never heads a series."""
    if can_use_rollup(filters, unit):
        stmt = (
            select(
                CitedReferenceRollup.top_publisher_id,
                rollup_count().label("n"),
            )
            .where(
                *rollup_conditions(institution, filters),
                CitedReferenceRollup.top_publisher_id.is_not(None),
            )
            .group_by(CitedReferenceRollup.top_publisher_id)
            .order_by(desc("n"), CitedReferenceRollup.top_publisher_id)
            .limit(limit)
        )
        return [row[0] for row in (await session.execute(stmt)).all() if row[0] is not None]

    join_authors = unit == "authors"
    stmt = (
        select(
            _F.top_publisher_id,
            unit_count(unit, author_joined=join_authors).label("n"),
        )
        .select_from(CitedReferenceFact)
        .where(*conditions(institution, filters), _F.top_publisher_id.is_not(None))
    )
    if join_authors:
        stmt = _join_authors(stmt, institution, filters, outer=True)
    stmt = stmt.group_by(_F.top_publisher_id).order_by(desc("n"), _F.top_publisher_id).limit(limit)
    return [row[0] for row in (await session.execute(stmt)).all() if row[0] is not None]


async def _trend_year_totals(
    session: AsyncSession, institution: Institution, filters: CitedFilters, unit: str
) -> dict[int, int]:
    if can_use_rollup(filters, unit):
        rows = await session.execute(_rollup_year_stmt(institution, filters))
        return {int(year): int(n or 0) for year, n in rows}
    return await _year_totals(session, institution, filters, unit)


async def _series_counts(
    session: AsyncSession,
    institution: Institution,
    filters: CitedFilters,
    unit: str,
    pids: list[str],
) -> dict[Any, dict[int, tuple[int, int]]]:
    per: dict[Any, dict[int, tuple[int, int]]] = defaultdict(dict)
    if can_use_rollup(filters, unit):
        if not pids:
            return per
        stmt = (
            select(
                CitedReferenceRollup.top_publisher_id,
                CitedReferenceRollup.citing_year,
                rollup_count(),
                rollup_count(rollup_need_condition(filters)),
            )
            .where(
                *rollup_conditions(institution, filters),
                CitedReferenceRollup.top_publisher_id.in_(pids),
            )
            .group_by(CitedReferenceRollup.top_publisher_id, CitedReferenceRollup.citing_year)
        )
    else:
        stmt = _series_year_stmt(institution, filters, unit, _F.top_publisher_id, pids)
    rows = await session.execute(stmt)
    for pid, year, n, needs in rows:
        per[pid][int(year)] = (int(n or 0), int(needs or 0))
    return per


async def _other_counts(
    session: AsyncSession,
    institution: Institution,
    filters: CitedFilters,
    unit: str,
    pids: list[str],
) -> dict[int, tuple[int, int]]:
    """(count, needs) per year for the references whose top publisher is
    not in `pids`."""
    if can_use_rollup(filters, unit):
        stmt = select(
            CitedReferenceRollup.citing_year,
            rollup_count(),
            rollup_count(rollup_need_condition(filters)),
        ).where(*rollup_conditions(institution, filters))
        if pids:
            stmt = stmt.where(
                or_(
                    CitedReferenceRollup.top_publisher_id.is_(None),
                    CitedReferenceRollup.top_publisher_id.not_in(pids),
                )
            )
        stmt = stmt.group_by(CitedReferenceRollup.citing_year)
    else:
        stmt = _series_year_stmt(institution, filters, unit, None, None, exclude_pids=pids)
    rows = await session.execute(stmt)
    return {int(year): (int(n or 0), int(needs or 0)) for year, n, needs in rows}


async def _split_parts(
    session: AsyncSession, institution: Institution, filters: CitedFilters, unit: str, split: str
) -> CitedTrendParts:
    """Per-year OA group counts for one publisher (`none` = no publisher)
    inside the filters."""
    scoped = replace(filters, pubs=(None if split == "none" else split,))
    years: list[int] = []
    parts: dict[OaGroups, list[int]] = {g: [] for g in OA_GROUPS}
    stmt = (
        _rollup_oa_year_stmt(institution, scoped)
        if can_use_rollup(scoped, unit)
        else _oa_year_stmt(institution, scoped, unit)
    )
    for row in await session.execute(stmt):
        years.append(int(row[0]))
        for gi in range(_OA_N):
            parts[OA_GROUPS[gi]].append(int(row[1 + gi] or 0))
    return CitedTrendParts(years=years, parts=parts)


def _measure_value(measure: str, refs: int, needs: int, year_total: int, per1000: int) -> float:
    if measure == "references":
        return float(refs)
    if measure == "share":
        return _ratio(refs, year_total)
    if measure == "per1000":
        return refs * 1000 / per1000 if per1000 else 0.0
    if measure == "needs":
        return float(needs)
    return _ratio(needs, refs)  # needs_share


async def _oa_counts(
    session: AsyncSession,
    institution: Institution,
    filters: CitedFilters,
    unit: str,
) -> dict[int, dict[str, int]]:
    """Per-year OA group counts."""
    stmt = (
        _rollup_oa_year_stmt(institution, filters)
        if can_use_rollup(filters, unit)
        else _oa_year_stmt(institution, filters, unit)
    )
    counts: dict[int, dict[str, int]] = defaultdict(dict)
    for row in await session.execute(stmt):
        year = int(row[0])
        counts[year] = {g: int(row[1 + gi] or 0) for gi, g in enumerate(OA_GROUPS)}
    return counts


async def trend(
    session: AsyncSession,
    institution: Institution,
    filters: CitedFilters,
    *,
    series: str,
    measure: str,
    smooth: int,
    unit: str,
    split: str | None = None,
    other: bool = False,
) -> CitedTrendResponse:
    """Yearly series per selected publisher in the chosen measure. `other`
    adds one series for every publisher outside the selection; `split`
    adds the per-year OA group counts of one publisher."""
    epoch = await cache_epoch(session)
    key = (
        "cited_trend",
        institution.id,
        filters,
        unit,
        series,
        measure,
        smooth,
        split,
        other,
        epoch,
    )

    async def _build() -> CitedTrendResponse:
        if series.startswith("top:"):
            selected = await _top_publisher_ids(
                session, institution, filters, unit, max(1, int(series[4:]))
            )
        else:
            selected = _pids_of(series)

        async def _empty_dict() -> dict[Any, Any]:
            return {}

        async def _none() -> None:
            return None

        (
            year_totals,
            names,
            per1000,
            oa_counts,
            series_map,
            other_map,
            split_parts,
        ) = await together(
            session,
            [
                lambda own: _trend_year_totals(own, institution, filters, unit),
                lambda own: _publisher_names(own, institution, filters, selected),
                (
                    (lambda own: _per1000_denominators(own, institution, filters))
                    if measure == "per1000"
                    else (lambda _own: _empty_dict())
                ),
                lambda own: _oa_counts(own, institution, filters, unit),
                lambda own: _series_counts(own, institution, filters, unit, selected),
                (
                    (lambda own: _other_counts(own, institution, filters, unit, selected))
                    if other
                    else (lambda _own: _empty_dict())
                ),
                (
                    (lambda own: _split_parts(own, institution, filters, unit, split))
                    if split
                    else (lambda _own: _none())
                ),
            ],
        )

        years = sorted(year_totals)
        oa_years = years
        oa_parts: dict[OaGroups, list[float]] = {
            g: [_ratio(oa_counts.get(y, {}).get(g, 0), year_totals.get(y, 0)) for y in oa_years]
            for g in OA_GROUPS
        }

        # smooth 0-3 maps to windows 1, 3, 5, 7 so every value is distinct.
        smooth_window = 2 * smooth + 1

        def values_for(per_year: dict[int, tuple[int, int]]) -> list[float]:
            return _smooth(
                [
                    _measure_value(
                        measure,
                        *per_year.get(year, (0, 0)),
                        year_totals.get(year, 0),
                        per1000.get(year, 0),
                    )
                    for year in years
                ],
                smooth_window,
            )

        built = [
            CitedTrendSeries(
                id=pid, name=names.get(pid), values=values_for(series_map.get(pid, {}))
            )
            for pid in selected
        ]
        return CitedTrendResponse(
            years=years,
            series=built,
            oa_share=CitedOaShare(years=oa_years, parts=oa_parts),
            other=CitedTrendSeries(id="other", values=values_for(other_map)) if other else None,
            split=split_parts,
        )

    return await cache_build(FACET_CACHE, key, SNAPSHOT_TTL, _build)


async def trend_csv(
    session: AsyncSession,
    institution: Institution,
    filters: CitedFilters,
    *,
    series: str,
    measure: str,
    smooth: int,
    unit: str,
    split: str | None = None,
    other: bool = False,
) -> Response:
    """Cached CSV export of the cited trend series."""
    key, kept = await _export(
        session, institution, "cited-trend", filters, series, measure, smooth, unit, split, other
    )
    if kept is not None:
        return kept
    data = await trend(
        session,
        institution,
        filters,
        series=series,
        measure=measure,
        smooth=smooth,
        unit=unit,
        split=split,
        other=other,
    )
    header = ["id", "name", *[str(y) for y in data.years]]
    rows: list[list[Any]] = [[s.id, s.name, *s.values] for s in data.series]
    if data.other is not None:
        rows.append(["other", "Other publishers", *data.other.values])
    if data.split is not None:
        split_idx = {y: i for i, y in enumerate(data.split.years)}
        for g, values in data.split.parts.items():
            aligned = [values[split_idx[y]] if y in split_idx else 0 for y in data.years]
            rows.append([f"split:{g}", g, *aligned])
    return export_keep(key, _raw_csv(institution, "cited-trend", header, rows))
