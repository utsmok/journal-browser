"""Cited-works citation age profile endpoint and CSV export."""

from collections import defaultdict
from datetime import date
from typing import Any

from fastapi.responses import Response
from sqlalchemy import and_, desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...models import CitedReferenceFact, Institution
from ...queries import cache_epoch
from ...schemas import (
    CitedAgeBucket,
    CitedAgePublisher,
    CitedAgeResponse,
    CitedAgeStats,
    CitedHeatmap,
    CitedOaSplit,
)
from ..cache import FACET_CACHE, SNAPSHOT_TTL, cache_fetch, cache_put
from ..concurrency import together
from ..export_cache import export_keep
from .common import (
    _F,
    _as_float,
    _export,
    _join_authors,
    _oa_split,
    _publisher_names,
    _ratio,
    _raw_csv,
    _rows_sq,
)
from .filters import (
    OA_GROUPS,
    CitedFilters,
    conditions,
    need_condition,
    oa_split_counts,
    unit_count,
)

AGE_PUBLISHER_CAP = 25
HEATMAP_FROM_YEAR = 1990
HISTOGRAM_MAX_AGE = 29


def _age_shares_stmt(
    institution: Institution, filters: CitedFilters, unit: str, threshold: int
) -> Any:
    """count, older count, closed-in-window count, window count in one
    pass. Column order: 0 den, 1 older, 2 window_closed, 3 window."""
    join_authors = unit == "authors"
    age = _F.age_years
    stmt = select(
        unit_count(unit, author_joined=join_authors),
        unit_count(unit, age > threshold, author_joined=join_authors),
        unit_count(
            unit, and_(age <= threshold, need_condition(filters)), author_joined=join_authors
        ),
        unit_count(unit, age <= threshold, author_joined=join_authors),
    ).where(*conditions(institution, filters))
    if join_authors:
        stmt = _join_authors(stmt, institution, filters)
    return stmt


def _age_histogram_stmt(institution: Institution, filters: CitedFilters, unit: str) -> Any:
    """Per-age OA splits for ages 0 and up: (age, count per group...)."""
    join_authors = unit == "authors"
    stmt = select(_F.age_years, *oa_split_counts(unit, author_joined=join_authors)).where(
        *conditions(institution, filters), _F.age_years >= 0
    )
    if join_authors:
        stmt = _join_authors(stmt, institution, filters)
    return stmt.group_by(_F.age_years)


def _heatmap_stmts(institution: Institution, filters: CitedFilters, unit: str) -> tuple[Any, Any]:
    """(cells, earlier): counts per (citing year, publication year >=
    1990) and per citing year for earlier publication years."""
    join_authors = unit == "authors"
    cells = select(
        _F.citing_year,
        _F.publication_year,
        unit_count(unit, author_joined=join_authors),
    ).where(*conditions(institution, filters), _F.publication_year >= HEATMAP_FROM_YEAR)
    earlier = select(_F.citing_year, unit_count(unit, author_joined=join_authors)).where(
        *conditions(institution, filters), _F.publication_year < HEATMAP_FROM_YEAR
    )
    if join_authors:
        cells = _join_authors(cells, institution, filters)
        earlier = _join_authors(earlier, institution, filters)
    return (
        cells.group_by(_F.citing_year, _F.publication_year),
        earlier.group_by(_F.citing_year),
    )


def _age_publisher_pct_stmt(institution: Institution, filters: CitedFilters) -> Any:
    """Per-publisher age percentiles over unique filtered facts."""
    sq = _rows_sq(institution, filters, (_F.top_publisher_id, _F.age_years))
    age_col = sq.c.age_years
    return (
        select(
            sq.c.top_publisher_id,
            func.percentile_cont(0.5).within_group(age_col.asc()),
            func.percentile_cont(0.25).within_group(age_col.asc()),
            func.percentile_cont(0.75).within_group(age_col.asc()),
        )
        .where(sq.c.top_publisher_id.is_not(None), age_col.is_not(None))
        .group_by(sq.c.top_publisher_id)
    )


def _age_publisher_stmt(
    institution: Institution, filters: CitedFilters, threshold: int, unit: str
) -> Any:
    """Top publishers by the selected unit with older and needs-in-window
    shares. Columns: 0 pid, 1 n, 2 older, 3 window_closed, 4 window."""
    join_authors = unit == "authors"
    age_col = _F.age_years
    stmt = (
        select(
            _F.top_publisher_id,
            unit_count(unit, author_joined=join_authors).label("n"),
            unit_count(unit, age_col > threshold, author_joined=join_authors),
            unit_count(
                unit,
                and_(age_col <= threshold, need_condition(filters)),
                author_joined=join_authors,
            ),
            unit_count(unit, age_col <= threshold, author_joined=join_authors),
        )
        .select_from(CitedReferenceFact)
        .where(*conditions(institution, filters), _F.top_publisher_id.is_not(None))
    )
    if join_authors:
        stmt = _join_authors(stmt, institution, filters, outer=True)
    return (
        stmt.group_by(_F.top_publisher_id)
        .order_by(desc("n"), _F.top_publisher_id)
        .limit(AGE_PUBLISHER_CAP)
    )


async def age(
    session: AsyncSession,
    institution: Institution,
    filters: CitedFilters,
    *,
    threshold: int,
    unit: str,
) -> CitedAgeResponse:
    """Citation age quantiles, histogram, heatmap, and top-publisher breakdown."""
    epoch = await cache_epoch(session)
    key = ("cited_age", institution.id, filters, unit, threshold, epoch)
    hit = await cache_fetch(FACET_CACHE, key, SNAPSHOT_TTL)
    if hit is not None:
        return hit

    age_sq = _rows_sq(institution, filters, (_F.pure_uuid, _F.cited_w_id, _F.age_years))
    percentiles = select(
        func.percentile_cont(0.5).within_group(age_sq.c.age_years.asc()),
        func.percentile_cont(0.25).within_group(age_sq.c.age_years.asc()),
        func.percentile_cont(0.75).within_group(age_sq.c.age_years.asc()),
    ).where(age_sq.c.age_years.is_not(None))
    cells_stmt, earlier_stmt = _heatmap_stmts(institution, filters, unit)

    async def _q_percentiles(own: AsyncSession) -> Any:
        return (await own.execute(percentiles)).one()

    async def _q_shares(own: AsyncSession) -> Any:
        return (await own.execute(_age_shares_stmt(institution, filters, unit, threshold))).one()

    async def _q_histogram(own: AsyncSession) -> dict[int, Any]:
        rows = await own.execute(_age_histogram_stmt(institution, filters, unit))
        return {int(r[0]): r for r in rows}

    async def _q_cells(own: AsyncSession) -> dict[int, dict[int, int]]:
        per: dict[int, dict[int, int]] = defaultdict(dict)
        for year, pub_year, n in await own.execute(cells_stmt):
            per[int(year)][int(pub_year)] = int(n or 0)
        return per

    async def _q_earlier(own: AsyncSession) -> dict[int, int]:
        return {int(y): int(n or 0) for y, n in await own.execute(earlier_stmt)}

    async def _q_card(own: AsyncSession) -> list[Any]:
        return list(
            (await own.execute(_age_publisher_stmt(institution, filters, threshold, unit))).all()
        )

    async def _q_card_pct(own: AsyncSession) -> dict[Any, Any]:
        return {r[0]: r for r in (await own.execute(_age_publisher_pct_stmt(institution, filters)))}

    (
        pct,
        shares,
        hist_map,
        cells_map,
        earlier_map,
        card_rows,
        pct_map,
    ) = await together(
        session,
        [
            lambda own: _q_percentiles(own),
            lambda own: _q_shares(own),
            lambda own: _q_histogram(own),
            lambda own: _q_cells(own),
            lambda own: _q_earlier(own),
            lambda own: _q_card(own),
            lambda own: _q_card_pct(own),
        ],
    )
    names = await _publisher_names(session, institution, filters, [row[0] for row in card_rows])

    hist_buckets = []
    over = CitedOaSplit()
    for age_value in range(0, HISTOGRAM_MAX_AGE + 1):
        row = hist_map.get(age_value)
        bucket = _oa_split(row, 1) if row is not None else CitedOaSplit()
        hist_buckets.append(CitedAgeBucket(label=str(age_value), max_age=age_value, oa=bucket))
    for age_value, row in hist_map.items():
        if age_value > HISTOGRAM_MAX_AGE:
            for gi, group in enumerate(OA_GROUPS):
                setattr(over, group, getattr(over, group) + int(row[1 + gi] or 0))
    hist_buckets.append(CitedAgeBucket(label="30+", max_age=None, oa=over))

    y_years = sorted(set(cells_map) | set(earlier_map))
    x_years = list(range(HEATMAP_FROM_YEAR, date.today().year + 1))
    x_index = {year: i for i, year in enumerate(x_years)}
    y_index = {year: i for i, year in enumerate(y_years)}
    cells = [[0] * len(x_years) for _ in y_years]
    earlier = [earlier_map.get(y, 0) for y in y_years]
    for year, row in cells_map.items():
        for pub_year, n in row.items():
            if pub_year in x_index:
                cells[y_index[year]][x_index[pub_year]] = n

    card = []
    for row in card_rows:
        pid = row[0]
        n = int(row[1] or 0)
        window = int(row[4] or 0)
        pub_pct = pct_map.get(pid)
        card.append(
            CitedAgePublisher(
                publisher_id=pid,
                publisher_name=names.get(pid),
                references=n,
                median=_as_float(pub_pct[1]) if pub_pct is not None else None,
                p25=_as_float(pub_pct[2]) if pub_pct is not None else None,
                p75=_as_float(pub_pct[3]) if pub_pct is not None else None,
                older_share=_ratio(row[2], n),
                window_closed_share=_ratio(row[3], window),
            )
        )

    built = CitedAgeResponse(
        threshold=threshold,
        overall=CitedAgeStats(
            median=_as_float(pct[0]),
            p25=_as_float(pct[1]),
            p75=_as_float(pct[2]),
            older_share=_ratio(shares[1], shares[0]),
            window_closed_share=_ratio(shares[2], shares[3]),
        ),
        histogram=hist_buckets,
        heatmap=CitedHeatmap(x_years=x_years, y_years=y_years, cells=cells, earlier=earlier),
        publishers=card,
    )
    cache_put(FACET_CACHE, key, built)
    return built


async def age_csv(
    session: AsyncSession,
    institution: Institution,
    filters: CitedFilters,
    *,
    threshold: int,
    unit: str,
) -> Response:
    """Cached CSV export of the cited age histogram."""
    key, kept = await _export(session, institution, "cited-age", filters, threshold, unit)
    if kept is not None:
        return kept
    data = await age(session, institution, filters, threshold=threshold, unit=unit)
    return export_keep(
        key,
        _raw_csv(
            institution,
            "cited-age",
            ["label", "max_age", "oa"],
            [[b.label, b.max_age, b.oa.model_dump()] for b in data.histogram],
        ),
    )
