"""Cited-works citation age profile endpoint and CSV export."""

from collections import defaultdict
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
    CitedReadSplit,
)
from ..cache import FACET_CACHE, SNAPSHOT_TTL, cache_build
from ..concurrency import together
from ..export_cache import export_keep
from .common import (
    _F,
    _OA_N,
    _as_float,
    _export,
    _join_authors,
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
    """count (non-null age), older count, closed-in-window count, window
    count in one pass. Column order: 0 den, 1 older, 2 window_closed, 3 window."""
    join_authors = unit == "authors"
    age = _F.age_years
    stmt = select(
        unit_count(unit, age.is_not(None), author_joined=join_authors),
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
    """Per-age OA splits + read-access splits for all non-null ages:
    (age, count per OA group..., covered, uncovered, open). covered and
    uncovered split the needs-access references by current read access;
    open counts references that need no access."""
    join_authors = unit == "authors"
    need = need_condition(filters)
    stmt = select(
        _F.age_years,
        *oa_split_counts(unit, author_joined=join_authors),
        unit_count(unit, and_(need, _F.read_deal_id.is_not(None)), author_joined=join_authors),
        unit_count(unit, and_(need, _F.read_deal_id.is_(None)), author_joined=join_authors),
        unit_count(unit, ~need, author_joined=join_authors),
    ).where(*conditions(institution, filters), _F.age_years.is_not(None))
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
    shares. Columns: 0 pid, 1 n, 2 older, 3 window_closed, 4 window, 5 non_null_n."""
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
            unit_count(unit, age_col.is_not(None), author_joined=join_authors),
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


def _age_top_publishers_stmt(institution: Institution, filters: CitedFilters, unit: str) -> Any:
    """Top publishers by the selected unit: (pid, n)."""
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
    return (
        stmt.group_by(_F.top_publisher_id)
        .order_by(desc("n"), _F.top_publisher_id)
        .limit(AGE_PUBLISHER_CAP)
    )


def _overall_by_age_stmt(institution: Institution, filters: CitedFilters) -> Any:
    """Per-age (count, need_count) for unit='references'."""
    return (
        select(
            _F.age_years,
            unit_count("references"),
            unit_count("references", need_condition(filters)),
        )
        .where(*conditions(institution, filters), _F.age_years.is_not(None))
        .group_by(_F.age_years)
    )


def _pub_by_age_stmt(institution: Institution, filters: CitedFilters, pids: list[str]) -> Any:
    """Per-(publisher, age) (count, need_count) for unit='references'."""
    return (
        select(
            _F.top_publisher_id,
            _F.age_years,
            unit_count("references"),
            unit_count("references", need_condition(filters)),
        )
        .where(
            *conditions(institution, filters),
            _F.top_publisher_id.in_(pids),
            _F.age_years.is_not(None),
        )
        .group_by(_F.top_publisher_id, _F.age_years)
    )


async def _build_age_base(
    session: AsyncSession,
    institution: Institution,
    filters: CitedFilters,
    unit: str,
) -> dict[str, Any]:
    """Build the threshold-independent age base."""
    age_sq = _rows_sq(institution, filters, (_F.pure_uuid, _F.cited_w_id, _F.age_years))
    percentiles = select(
        func.percentile_cont(0.5).within_group(age_sq.c.age_years.asc()),
        func.percentile_cont(0.25).within_group(age_sq.c.age_years.asc()),
        func.percentile_cont(0.75).within_group(age_sq.c.age_years.asc()),
    ).where(age_sq.c.age_years.is_not(None))
    cells_stmt, earlier_stmt = _heatmap_stmts(institution, filters, unit)

    async def _q_percentiles(own: AsyncSession) -> tuple[float | None, float | None, float | None]:
        r = (await own.execute(percentiles)).one()
        return (_as_float(r[0]), _as_float(r[1]), _as_float(r[2]))

    async def _q_histogram(own: AsyncSession) -> dict[int, tuple[int, ...]]:
        rows = await own.execute(_age_histogram_stmt(institution, filters, unit))
        return {int(r[0]): tuple(int(v or 0) for v in r[1:]) for r in rows}

    async def _q_cells(own: AsyncSession) -> dict[int, dict[int, int]]:
        per: dict[int, dict[int, int]] = defaultdict(dict)
        for year, pub_year, n in await own.execute(cells_stmt):
            per[int(year)][int(pub_year)] = int(n or 0)
        return per

    async def _q_earlier(own: AsyncSession) -> dict[int, int]:
        return {int(y): int(n or 0) for y, n in await own.execute(earlier_stmt)}

    async def _q_pub_order(own: AsyncSession) -> list[tuple[str, int]]:
        rows = (await own.execute(_age_top_publishers_stmt(institution, filters, unit))).all()
        return [(r[0], int(r[1] or 0)) for r in rows if r[0] is not None]

    async def _q_card_pct(
        own: AsyncSession,
    ) -> dict[Any, tuple[float | None, float | None, float | None]]:
        rows = await own.execute(_age_publisher_pct_stmt(institution, filters))
        return {r[0]: (_as_float(r[1]), _as_float(r[2]), _as_float(r[3])) for r in rows}

    async def _q_overall_by_age(own: AsyncSession) -> dict[int, tuple[int, int]]:
        rows = await own.execute(_overall_by_age_stmt(institution, filters))
        return {int(a): (int(c or 0), int(nc or 0)) for a, c, nc in rows}

    tasks: list[Any] = [
        lambda own: _q_percentiles(own),
        lambda own: _q_histogram(own),
        lambda own: _q_cells(own),
        lambda own: _q_earlier(own),
        lambda own: _q_pub_order(own),
        lambda own: _q_card_pct(own),
    ]
    if unit == "references":
        tasks.append(lambda own: _q_overall_by_age(own))

    results = await together(session, tasks)
    pct, hist_map, cells_map, earlier_map, pub_order, pct_map = results[:6]
    overall_by_age = results[6] if unit == "references" else None

    pids = [pid for pid, _ in pub_order]

    async def _q_pub_by_age(own: AsyncSession) -> dict[str, dict[int, tuple[int, int]]]:
        if not pids:
            return {}
        per: dict[str, dict[int, tuple[int, int]]] = defaultdict(dict)
        for pid, a, c, nc in await own.execute(_pub_by_age_stmt(institution, filters, pids)):
            per[pid][int(a)] = (int(c or 0), int(nc or 0))
        return per

    if unit == "references":
        names, pub_by_age = await together(
            session,
            [
                lambda own: _publisher_names(own, institution, filters, pids),
                lambda own: _q_pub_by_age(own),
            ],
        )
    else:
        names = await _publisher_names(session, institution, filters, pids)
        pub_by_age = None

    return {
        "pct": pct,
        "hist_map": hist_map,
        "cells_map": cells_map,
        "earlier_map": earlier_map,
        "pub_order": pub_order,
        "pct_map": pct_map,
        "names": names,
        "overall_by_age": overall_by_age,
        "pub_by_age": pub_by_age,
    }


async def _load_age_base(
    session: AsyncSession,
    institution: Institution,
    filters: CitedFilters,
    unit: str,
    epoch: Any,
) -> dict[str, Any]:
    """Load and cache the threshold-independent age base."""
    base_key = ("cited_age_base", institution.id, filters, unit, epoch)
    return await cache_build(
        FACET_CACHE,
        base_key,
        SNAPSHOT_TTL,
        lambda: _build_age_base(session, institution, filters, unit),
    )


def _hist_counts(counts: tuple[int, ...]) -> tuple[tuple[int, ...], int, int, int]:
    """(OA groups, covered, uncovered, open) from one histogram row."""
    oa = tuple(int(v or 0) for v in counts[:_OA_N])
    covered, uncovered, open_n = (int(v or 0) for v in counts[_OA_N : _OA_N + 3])
    return oa, covered, uncovered, open_n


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

    async def _build() -> CitedAgeResponse:
        base = await _load_age_base(session, institution, filters, unit, epoch)
        pct = base["pct"]
        hist_map: dict[int, tuple[int, ...]] = base["hist_map"]
        cells_map: dict[int, dict[int, int]] = base["cells_map"]
        earlier_map: dict[int, int] = base["earlier_map"]
        pub_order: list[tuple[str, int]] = base["pub_order"]
        pct_map: dict[Any, tuple[float | None, float | None, float | None]] = base["pct_map"]
        names: dict[str, str | None] = base["names"]

        hist_buckets = []
        under = CitedOaSplit()
        has_under = False
        under_read = CitedReadSplit()
        over = CitedOaSplit()
        over_read = CitedReadSplit()
        for age_value, counts in hist_map.items():
            oa, covered, uncovered, open_n = _hist_counts(counts)
            if age_value < 0:
                for gi, group in enumerate(OA_GROUPS):
                    if oa[gi] > 0:
                        has_under = True
                    setattr(under, group, getattr(under, group) + oa[gi])
                under_read = CitedReadSplit(
                    covered=under_read.covered + covered,
                    uncovered=under_read.uncovered + uncovered,
                    open=under_read.open + open_n,
                )
            elif age_value > HISTOGRAM_MAX_AGE:
                for gi, group in enumerate(OA_GROUPS):
                    setattr(over, group, getattr(over, group) + oa[gi])
                over_read = CitedReadSplit(
                    covered=over_read.covered + covered,
                    uncovered=over_read.uncovered + uncovered,
                    open=over_read.open + open_n,
                )
        if has_under:
            hist_buckets.append(CitedAgeBucket(label="<0", max_age=-1, oa=under, read=under_read))
        for age_value in range(0, HISTOGRAM_MAX_AGE + 1):
            counts = hist_map.get(age_value)
            if counts is not None:
                oa, covered, uncovered, open_n = _hist_counts(counts)
                bucket = CitedOaSplit(**dict(zip(OA_GROUPS, oa, strict=True)))
                read = CitedReadSplit(covered=covered, uncovered=uncovered, open=open_n)
            else:
                bucket = CitedOaSplit()
                read = CitedReadSplit()
            hist_buckets.append(
                CitedAgeBucket(label=str(age_value), max_age=age_value, oa=bucket, read=read)
            )
        hist_buckets.append(CitedAgeBucket(label="30+", max_age=None, oa=over, read=over_read))

        y_years = sorted(set(cells_map) | set(earlier_map))
        # The heatmap axis ends at the latest publication year with
        # references, so empty trailing columns do not stretch it to
        # today's calendar year.
        latest_pub_year = max(
            (pub_year for row in cells_map.values() for pub_year, n in row.items() if n),
            default=HEATMAP_FROM_YEAR,
        )
        x_years = list(range(HEATMAP_FROM_YEAR, max(latest_pub_year, HEATMAP_FROM_YEAR) + 1))
        x_index = {year: i for i, year in enumerate(x_years)}
        y_index = {year: i for i, year in enumerate(y_years)}
        cells = [[0] * len(x_years) for _ in y_years]
        earlier = [earlier_map.get(y, 0) for y in y_years]
        for year, row in cells_map.items():
            for pub_year, n in row.items():
                if pub_year in x_index:
                    cells[y_index[year]][x_index[pub_year]] = n

        if unit == "references":
            overall_by_age: dict[int, tuple[int, int]] = base["overall_by_age"]
            pub_by_age: dict[str, dict[int, tuple[int, int]]] = base["pub_by_age"]
            den = sum(c for c, _ in overall_by_age.values())
            older = sum(c for a, (c, _) in overall_by_age.items() if a > threshold)
            window = sum(c for a, (c, _) in overall_by_age.items() if a <= threshold)
            window_closed = sum(nc for a, (_, nc) in overall_by_age.items() if a <= threshold)
            card = []
            for pid, n in pub_order:
                p_ages = pub_by_age.get(pid, {})
                p_den = sum(c for c, _ in p_ages.values())
                p_older = sum(c for a, (c, _) in p_ages.items() if a > threshold)
                p_window = sum(c for a, (c, _) in p_ages.items() if a <= threshold)
                p_window_closed = sum(nc for a, (_, nc) in p_ages.items() if a <= threshold)
                pub_pct = pct_map.get(pid)
                card.append(
                    CitedAgePublisher(
                        publisher_id=pid,
                        publisher_name=names.get(pid),
                        references=n,
                        median=pub_pct[0] if pub_pct is not None else None,
                        p25=pub_pct[1] if pub_pct is not None else None,
                        p75=pub_pct[2] if pub_pct is not None else None,
                        older_share=_ratio(p_older, p_den),
                        window_closed_share=_ratio(p_window_closed, p_window),
                    )
                )
        else:
            shares, card_rows = await together(
                session,
                [
                    lambda own: own.execute(
                        _age_shares_stmt(institution, filters, unit, threshold)
                    ),
                    lambda own: own.execute(
                        _age_publisher_stmt(institution, filters, threshold, unit)
                    ),
                ],
            )
            shares_row = shares.one()
            den, older, window_closed, window = (
                int(shares_row[0] or 0),
                int(shares_row[1] or 0),
                int(shares_row[2] or 0),
                int(shares_row[3] or 0),
            )
            card = []
            for row in card_rows.all():
                pid = row[0]
                n = int(row[1] or 0)
                p_window = int(row[4] or 0)
                p_non_null_n = int(row[5] or 0)
                pub_pct = pct_map.get(pid)
                card.append(
                    CitedAgePublisher(
                        publisher_id=pid,
                        publisher_name=names.get(pid),
                        references=n,
                        median=pub_pct[0] if pub_pct is not None else None,
                        p25=pub_pct[1] if pub_pct is not None else None,
                        p75=pub_pct[2] if pub_pct is not None else None,
                        older_share=_ratio(row[2], p_non_null_n),
                        window_closed_share=_ratio(row[3], p_window),
                    )
                )

        return CitedAgeResponse(
            threshold=threshold,
            overall=CitedAgeStats(
                median=pct[0],
                p25=pct[1],
                p75=pct[2],
                older_share=_ratio(older, den),
                window_closed_share=_ratio(window_closed, window),
            ),
            histogram=hist_buckets,
            heatmap=CitedHeatmap(x_years=x_years, y_years=y_years, cells=cells, earlier=earlier),
            publishers=card,
        )

    return await cache_build(FACET_CACHE, key, SNAPSHOT_TTL, _build)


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
    header = [
        "label",
        "max_age",
        "total",
        *OA_GROUPS,
        "read_covered",
        "read_uncovered",
        "read_open",
    ]
    rows = [
        [
            b.label,
            b.max_age,
            sum(getattr(b.oa, g) for g in OA_GROUPS),
            *(getattr(b.oa, g) for g in OA_GROUPS),
            b.read.covered,
            b.read.uncovered,
            b.read.open,
        ]
        for b in data.histogram
    ]
    return export_keep(key, _raw_csv(institution, "cited-age", header, rows))
