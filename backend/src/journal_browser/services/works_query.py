"""Shared author-works query fragments: joins, window bounds, strata, and
the OA year buckets. New queries touching author works import these; inline
copies get rejected in review."""

from collections.abc import Sequence
from typing import Any

from sqlalchemy import and_, false, or_
from sqlalchemy.sql.elements import ColumnElement

from ..models import Author, AuthorWork, Work

WORKS_STRATA = ("1-4", "5-19", "20-49", "50+")
_STRATA_BOUNDS = {"1-4": (1, 4), "5-19": (5, 19), "20-49": (20, 49)}  # 50+ = >= 50

#: Response buckets of works.oa_status (year splits carry all six).
YEAR_BUCKETS = ("gold", "green", "hybrid", "bronze", "closed", "diamond")

# 9999 as a SQL bound is byte-identical in effect to unbounded for year
# columns; an open window (NULL end) fills to it.
WINDOW_OPEN_END = 9999


def year_end(institution: Any) -> int:
    """Window end as a plain year; NULL (open) fills to WINDOW_OPEN_END."""
    end = institution.data_window_end
    return end if end is not None else WINDOW_OPEN_END


def clamped_year_range(
    institution: Any,
    year_from: int | None,
    year_to: int | None,
) -> tuple[int, int] | None:
    """Explicit publication-year range clamped inside the institution's
    data window; None when no bound was passed (the default view, exactly
    today's behavior).

    Both bounds come back concrete so callers can replace the window gates
    wholesale when a range is active. An open window end fills to
    WINDOW_OPEN_END like year_end; from > to raises ValueError (the
    app-level handler answers 400). A range entirely outside the data
    window also raises: clamping each bound independently would return an
    inverted (lo > hi) range that callers serve as an empty page without
    telling the user the filter did not apply."""
    if year_from is None and year_to is None:
        return None
    if year_from is not None and year_to is not None and year_from > year_to:
        raise ValueError("year_from must not be after year_to")
    start = institution.data_window_start
    end = year_end(institution)
    lo = start if year_from is None else max(year_from, start)
    hi = end if year_to is None else min(year_to, end)
    if lo > hi:
        raise ValueError(
            f"year range {year_from}-{year_to} lies outside the data window ({start}-{end})"
        )
    if lo == start and hi == end:
        return None
    return (lo, hi)


def author_works_join(institution_id: int, author_uuid: str) -> ColumnElement:
    """AuthorWork ↔ Work join for one author's works."""
    return and_(
        AuthorWork.institution_id == institution_id,
        AuthorWork.work_pure_uuid == Work.pure_uuid,
        AuthorWork.author_pure_uuid == author_uuid,
    )


def unit_author_join(institution_id: int) -> ColumnElement:
    """AuthorWork join keyed on each Author row (unit listings)."""
    return (AuthorWork.institution_id == institution_id) & (
        AuthorWork.author_pure_uuid == Author.pure_uuid
    )


def unit_work_join(institution_id: int) -> ColumnElement:
    """Work join completing unit_author_join."""
    return (Work.institution_id == institution_id) & (Work.pure_uuid == AuthorWork.work_pure_uuid)


def unit_key(level: str) -> Any:
    """Author column that names the unit at `level`: the research group,
    the institute (MESA+ / TechMed / DSI, not a faculty or a group), or
    the faculty."""
    if level == "group":
        return Author.research_group
    return Author.institute if level == "institute" else Author.faculty


def unit_work_conditions(institution: Any, level: str, names: Sequence[str] | None = None):
    """Conditions that tie a Work to one of the institution's authors and,
    with `names`, to a unit that author belongs to. Use them in a join of
    AuthorWork and Author onto Work; the author gate follows the
    institution's require_confirmed_affiliation."""
    return [
        Work.institution_id == AuthorWork.institution_id,
        Work.pure_uuid == AuthorWork.work_pure_uuid,
        AuthorWork.author_pure_uuid == Author.pure_uuid,
        Author.institution_id == AuthorWork.institution_id,
        *([Author.confirmed.is_(True)] if institution.require_confirmed_affiliation else []),
        *([unit_key(level).in_(list(names))] if names else []),
    ]


def work_window(institution: Any) -> tuple[ColumnElement, ColumnElement]:
    """(year >= start, year <= end); an open end bounds at WINDOW_OPEN_END."""
    return (
        Work.year >= institution.data_window_start,
        Work.year <= year_end(institution),
    )


def work_year_window(
    institution: Any, year_range: tuple[int, int] | None
) -> tuple[ColumnElement, ColumnElement]:
    """Work year bounds for the explicit clamped range, or work_window's
    default when no range is active. One definition for every works-list
    query the publication-year filter threads through."""
    if year_range is None:
        return work_window(institution)
    lo, hi = year_range
    return (Work.year >= lo, Work.year <= hi)


def strata_bound(column: Any, stratum: str) -> ColumnElement:
    """One stratum range condition; unknown strata raise (facet rebuilds
    iterate WORKS_STRATA, which is always valid)."""
    if stratum == "50+":
        return column >= 50
    return column.between(*_STRATA_BOUNDS[stratum])


def strata_cond(column: Any, values: list[str]) -> ColumnElement:
    """OR of stratum ranges; an unknown value matches nothing (no error)."""
    parts = []
    for value in values:
        if value == "50+":
            parts.append(column >= 50)
        elif bounds := _STRATA_BOUNDS.get(value):
            parts.append(column.between(*bounds))
    return or_(*parts) if parts else false()


def strata_match(n_works: int, values: list[str]) -> bool:
    """Python twin of strata_cond for snapshot-filtered serving; same
    unknown-value-matches-nothing rule."""
    for value in values:
        if value == "50+" and n_works >= 50:
            return True
        if (bounds := _STRATA_BOUNDS.get(value)) and bounds[0] <= n_works <= bounds[1]:
            return True
    return False


def empty_year_buckets() -> dict[str, int]:
    """Fresh per-year OA counter dict in canonical bucket order."""
    return dict.fromkeys(YEAR_BUCKETS, 0)


#: institution_works_stats sources, in the order the OA-over-time charts
#: prefer them.
STATS_SOURCES = ("pure_canon", "openalex_institution_filter")
PURE, OPENALEX = STATS_SOURCES


def _blank() -> dict[str, int]:
    return {"works_count": 0, **empty_year_buckets()}


def _sum_stats(rows: Sequence[Any]) -> dict[tuple[str, int], dict[str, int]]:
    """Sum institution_works_stats rows per (source, year).

    A publisher passes thousands of journals and a venue passes one, and
    both carry the same kind of rows, so summing is the one rule that serves
    both. Counts add up independently of the six OA buckets. Every year
    gets an entry for both sources, zeroed when it has no row."""
    sums: dict[tuple[str, int], dict[str, int]] = {}
    for s in rows:
        for key in ((PURE, s.year), (OPENALEX, s.year), (s.source, s.year)):
            sums.setdefault(key, _blank())
        acc = sums[(s.source, s.year)]
        acc["works_count"] += s.works_count
        for status in YEAR_BUCKETS:
            acc[status] += getattr(s, f"oa_{status}")
    return sums


def yearly_works(rows: Sequence[Any]) -> list[dict[str, Any]]:
    """OA-over-time rows for one venue or one publisher, oldest first.

    Each year takes the pure_canon row (the institution's own works) when
    it carries an OA split, else the OpenAlex institution-filter row. The
    count and the split come from that same row: the two sources count
    different populations (Pure works by their journal link, OpenAlex
    works by any author of the institution), so a count from one with the
    colours of the other drew a bar that its segments did not fill.

    A pure_canon row with a zero split was written by a build before the
    split existed. It cannot fill a bar, so such a year takes the OpenAlex
    row when there is one, and is served as it is otherwise.
    """
    sums = _sum_stats(rows)
    out: list[dict[str, Any]] = []
    for year in sorted({year for _, year in sums}):
        pure, openalex = sums[(PURE, year)], sums[(OPENALEX, year)]
        has_split = sum(pure[status] for status in YEAR_BUCKETS) > 0
        acc, source = (
            (openalex, OPENALEX) if not has_split and openalex["works_count"] else (pure, PURE)
        )
        out.append(
            {
                "year": year,
                "works_count": acc["works_count"],
                "works_count_source": source,
                **{f"oa_{status}": acc[status] for status in YEAR_BUCKETS},
            }
        )
    return out


def works_totals_by_source(rows: Sequence[Any]) -> dict[str, int]:
    """Total works_count per source over the given stats rows."""
    sums = _sum_stats(rows)
    return {
        source: sum(acc["works_count"] for (s, _), acc in sums.items() if s == source)
        for source in STATS_SOURCES
    }


def preferred_works_count(rows: Sequence[Any]) -> int:
    """Total works over the given stats rows: per year the count of the
    institution's own works (pure_canon) where they have a row, else the
    OpenAlex count. The works total of the journal card; it does not follow
    the chart's fallback for pure_canon rows without a split."""
    sums = _sum_stats(rows)
    return sum(
        sums[(PURE, year)]["works_count"] or sums[(OPENALEX, year)]["works_count"]
        for year in {year for _, year in sums}
    )
