"""Statement builders and small helpers shared by the cited-works
endpoints (services/cited/__init__.py keeps the endpoints themselves).
Nothing here answers a request on its own, so an endpoint family can
move to its own module later without an import cycle."""

import json
from typing import Any

from fastapi.responses import StreamingResponse
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...models import (
    Author,
    AuthorWork,
    CitedReferenceFact,
    CitedWork,
    Deal,
    DealInstitution,
    DealJournal,
    Institution,
    Journal,
    OpenalexPublisher,
    Publisher,
)
from ...schemas import (
    CitedDealBrief,
    CitedOaSplit,
    CitedTrend,
)
from ..csv_export import csv_cells, csv_response, safe_filename
from ..deal_coverage import dj_scope
from .filters import (
    OA_GROUPS,
    CitedFilters,
    author_joins,
    conditions,
    need_condition,
    needs_author_join,
    oa_split_counts,
    unit_count,
)

#: The facts table, under its short name in every statement.
_F = CitedReferenceFact
_OA_N = len(OA_GROUPS)
# --- small helpers ----------------------------------------------------------


def _oa_split(row: Any, offset: int) -> CitedOaSplit:
    """CitedOaSplit from _OA_N consecutive count columns at `offset`."""
    return CitedOaSplit(
        **dict(zip(OA_GROUPS, (int(v or 0) for v in row[offset : offset + _OA_N]), strict=True))
    )


def _publisher_name_expr() -> Any:
    return func.coalesce(OpenalexPublisher.display_name, _F.top_publisher_name)


def _imprint_name_expr() -> Any:
    return func.coalesce(OpenalexPublisher.display_name, _F.host_org_name)


def _journal_name_expr() -> Any:
    return func.coalesce(Journal.title, CitedWork.source_name, _F.source_id)


def _join_authors(stmt: Any, institution: Institution, *, outer: bool = False) -> Any:
    """Join author_works + authors for one institution. `outer` keeps the
    facts whose citing work has no linked author; a statement that adds
    breadth columns (citing authors, faculties) to a whole population
    needs it, or author-less references drop out of its counts."""
    aw_cond, author_cond = author_joins(institution)
    if outer:
        return stmt.outerjoin(AuthorWork, aw_cond).outerjoin(Author, author_cond)
    return stmt.join(AuthorWork, aw_cond).join(Author, author_cond)


def _authors_if_needed(
    stmt: Any, institution: Institution, filters: CitedFilters, *, drop: str | None = None
) -> Any:
    """Join author_works + authors when the remaining filters read the
    citing work's org unit: `conditions()` names `authors` columns then,
    and a statement that selects from the facts without the join gets a
    cross join against the whole authors table. Only statements whose
    aggregate is distinct-based (or grouped) may take the multiplying
    join; a plain count() would inflate."""
    if needs_author_join(filters, drop=drop):
        return _join_authors(stmt, institution)
    return stmt


def _ratio(part: Any, total: Any) -> float:
    total_i = int(total or 0)
    return int(part or 0) / total_i if total_i else 0.0


def _as_float(value: Any) -> float | None:
    return None if value is None else float(value)


def _pub_tuple(p_id: str) -> tuple[str | None, ...]:
    """The pubs tuple selecting one publisher (`none` = the null one)."""
    return (None,) if p_id == "none" else (p_id,)


def _pids_of(series: str) -> list[str]:
    return [p for p in series.split("|") if p]


def _trend(years: list[int], per_year: dict[int, Any]) -> CitedTrend:
    return CitedTrend(years=years, values=[float(per_year.get(y) or 0) for y in years])


def _smooth(values: list[float], window: int) -> list[float]:
    """Mean of each value and its neighbours (fewer terms at the edges)."""
    if window <= 1 or len(values) < 3:
        return values
    out = []
    for i in range(len(values)):
        neighbours = values[max(0, i - window // 2) : i + window // 2 + 1]
        out.append(sum(neighbours) / len(neighbours))
    return out


def _cells(dump: dict[str, Any], fields: list[str]) -> list[Any]:
    """One CSV row: model fields in order, dict/list cells as JSON."""
    out = []
    for field in fields:
        value = dump[field]
        if isinstance(value, (dict, list)):
            value = json.dumps(value, ensure_ascii=False, default=str)
        out.append(value)
    return out


async def _model_lines(rows: list[Any], fields: list[str]):
    for row in rows:
        yield csv_cells(_cells(row.model_dump(), fields))


def _csv_of(rows: list[Any], model: Any, institution: Institution, name: str) -> StreamingResponse:
    fields = list(model.model_fields)
    return csv_response(
        f"{safe_filename(institution.code or 'cited')}-{name}.csv",
        _model_lines(rows, fields),
        fields,
    )


# --- shared aggregates ------------------------------------------------------


def _totals_stmt(
    institution: Institution, filters: CitedFilters, unit: str, *, drop: str | None = None
) -> Any:
    """count, needs_access, in_deal and the OA split in one pass over the
    filtered facts. Column order: 0 count, 1 needs, 2 in_deal, 3.. OA."""
    join_authors = needs_author_join(filters, drop=drop) or unit == "authors"
    stmt = select(
        unit_count(unit, author_joined=join_authors),
        unit_count(unit, need_condition(filters), author_joined=join_authors),
        unit_count(unit, _F.deal_id.is_not(None), author_joined=join_authors),
        *oa_split_counts(unit, author_joined=join_authors),
    ).where(*conditions(institution, filters, drop=drop))
    if join_authors:
        stmt = _join_authors(stmt, institution)
    return stmt


def _rows_sq(institution: Institution, filters: CitedFilters, cols: tuple[Any, ...]) -> Any:
    """The filtered facts as unique rows: DISTINCT only when the author
    join multiplied them. Medians and percentiles read this subquery."""
    stmt = select(*cols).where(*conditions(institution, filters))
    if needs_author_join(filters):
        stmt = _join_authors(stmt, institution).distinct()
    return stmt.subquery()


def _year_stmt(
    institution: Institution,
    filters: CitedFilters,
    unit: str,
    *,
    drop: str | None = None,
    needs: bool = False,
) -> Any:
    """Per-citing-year counts: (year, count[, needs])."""
    join_authors = needs_author_join(filters, drop=drop) or unit == "authors"
    cols = [_F.citing_year, unit_count(unit, author_joined=join_authors)]
    if needs:
        cols.append(unit_count(unit, need_condition(filters), author_joined=join_authors))
    stmt = select(*cols).where(*conditions(institution, filters, drop=drop))
    if join_authors:
        stmt = _join_authors(stmt, institution)
    return stmt.group_by(_F.citing_year)


def _oa_year_stmt(
    institution: Institution, filters: CitedFilters, unit: str, *, drop: str | None = None
) -> Any:
    """Per-citing-year OA split: (year, count per OA group...)."""
    join_authors = needs_author_join(filters, drop=drop) or unit == "authors"
    stmt = select(_F.citing_year, *oa_split_counts(unit, author_joined=join_authors)).where(
        *conditions(institution, filters, drop=drop)
    )
    if join_authors:
        stmt = _join_authors(stmt, institution)
    return stmt.group_by(_F.citing_year)


def _series_year_stmt(
    institution: Institution,
    filters: CitedFilters,
    unit: str,
    dimension: Any,
    pids: list[str] | None,
    *,
    exclude_pids: list[str] | None = None,
) -> Any:
    """Per (dimension, citing-year) counts + needs counts. `dimension` is
    top_publisher_id (trend) or source_id (journal rows), or None for one
    total row per year; `pids` keeps the selected publishers and
    `exclude_pids` keeps everything else, publishers without an id
    included, which is the trend's "other publishers" line."""
    join_authors = needs_author_join(filters) or unit == "authors"
    stmt = select(
        *([] if dimension is None else [dimension]),
        _F.citing_year,
        unit_count(unit, author_joined=join_authors),
        unit_count(unit, need_condition(filters), author_joined=join_authors),
    ).where(*conditions(institution, filters))
    if pids is not None:
        stmt = stmt.where(_F.top_publisher_id.in_(pids))
    if exclude_pids:
        stmt = stmt.where(
            or_(_F.top_publisher_id.is_(None), _F.top_publisher_id.not_in(exclude_pids))
        )
    if join_authors:
        stmt = _join_authors(stmt, institution)
    return stmt.group_by(*([] if dimension is None else [dimension]), _F.citing_year)


def _publisher_imprint_stmt(institution: Institution, filters: CitedFilters, unit: str) -> Any:
    """Per (publisher, imprint) aggregates for the list rows. Columns:
    0 pid, 1 imprint id, 2 name, 3 refs, 4 needs, 5.. OA."""
    join_authors = needs_author_join(filters) or unit == "authors"
    stmt = select(
        _F.top_publisher_id,
        _F.host_org_id,
        _imprint_name_expr(),
        unit_count(unit, author_joined=join_authors),
        unit_count(unit, need_condition(filters), author_joined=join_authors),
        *oa_split_counts(unit, author_joined=join_authors),
    ).where(*conditions(institution, filters))
    stmt = stmt.outerjoin(OpenalexPublisher, OpenalexPublisher.openalex_id == _F.host_org_id)
    if join_authors:
        stmt = _join_authors(stmt, institution)
    return stmt.group_by(_F.top_publisher_id, _F.host_org_id, _imprint_name_expr())


async def _journal_deal_rows(
    session: AsyncSession, institution: Institution, filters: CitedFilters, *, drop: str | None
) -> list[Any]:
    """(issn_l, deal_id, name, consortium, status, start_year, end_year)
    per current deal covering a journal of the filtered facts. Names come
    from the deal's publisher, as the deals register shows them."""
    issn_sq = _authors_if_needed(
        select(_F.journal_issn_l).where(
            *conditions(institution, filters, drop=drop), _F.journal_issn_l.is_not(None)
        ),
        institution,
        filters,
        drop=drop,
    )
    issn_sq = issn_sq.distinct().subquery()
    stmt = (
        select(
            issn_sq.c.journal_issn_l,
            Deal.id,
            Publisher.name,
            Deal.consortium,
            Deal.status,
            Deal.start_year,
            Deal.end_year,
        )
        .select_from(issn_sq)
        .join(DealJournal, DealJournal.issn_l == issn_sq.c.journal_issn_l)
        .join(Deal, Deal.id == DealJournal.deal_id)
        .join(DealInstitution, DealInstitution.deal_id == Deal.id)
        .outerjoin(Publisher, Publisher.id == Deal.publisher_id)
        .where(
            Deal.status == "current",
            DealJournal.excluded.is_(False),
            DealInstitution.institution_id == institution.id,
            dj_scope(institution.id),
        )
    )
    return list((await session.execute(stmt)).all())


def _best_deal(rows: list[Any]) -> CitedDealBrief | None:
    """The deal with the latest end_year among a set of deal rows."""
    if not rows:
        return None
    best = max(rows, key=lambda r: (r[6] is not None, r[6] or 0))
    return CitedDealBrief(id=int(best[1]), name=best[2], end_year=best[6])
