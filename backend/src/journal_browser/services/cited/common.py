"""Statement builders and small helpers shared by the cited-works
endpoints (services/cited/__init__.py keeps the endpoints themselves).
Nothing here answers a request on its own, so an endpoint family can
move to its own module later without an import cycle."""

import json
from typing import Any

from fastapi.responses import StreamingResponse
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...models import (
    NO_PUBLISHER_ID,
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
from ..works_query import unit_key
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
    """Imprint display name from the imprint facet's own value
    (host_org_id): the publisher table for P-ids, the cited work's
    source display name for the no-publisher bundle, whose host_org_id
    is a source id and whose host_org_name copy is the raw OpenAlex
    host organization (often an institution, not the repository).
    Statements using this must outerjoin CitedWork."""
    return case(
        (_F.top_publisher_id == NO_PUBLISHER_ID, CitedWork.source_name),
        else_=func.coalesce(OpenalexPublisher.display_name, _F.host_org_name),
    )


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
    iname = _imprint_name_expr()
    stmt = select(
        _F.top_publisher_id,
        _F.host_org_id,
        iname,
        unit_count(unit, author_joined=join_authors),
        unit_count(unit, need_condition(filters), author_joined=join_authors),
        *oa_split_counts(unit, author_joined=join_authors),
    ).where(*conditions(institution, filters))
    stmt = stmt.outerjoin(OpenalexPublisher, OpenalexPublisher.openalex_id == _F.host_org_id)
    stmt = stmt.outerjoin(CitedWork, CitedWork.w_id == _F.cited_w_id)
    if join_authors:
        stmt = _join_authors(stmt, institution)
    return stmt.group_by(_F.top_publisher_id, _F.host_org_id, iname)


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


def _best_deal_weighted(rows: list[Any]) -> CitedDealBrief | None:
    """For a publisher row: the deal covering the most references of the
    publisher's facts, latest end_year only as tiebreaker. Rows carry the
    reference count in column 7 (single journals keep _best_deal)."""
    if not rows:
        return None
    best = max(rows, key=lambda r: (int(r[7] or 0), r[6] is not None, r[6] or 0))
    return CitedDealBrief(id=int(best[1]), name=best[2], end_year=best[6])


# --- breadth statements -----------------------------------------------------
# The author join multiplies rows, so the main aggregates keep it out and
# the breadth columns (citing authors, faculties) come from these separate
# grouped queries. Each is a two-level hash group-by: grouping by
# (row group, value) first keeps the outer count(distinct value) free of
# the sort a direct count(distinct ...) needs over the joined rows.


def _distinct_by_group(
    institution: Institution,
    filters: CitedFilters,
    group_col: Any,
    value_col: Any,
    extra_conds: list[Any] | None = None,
) -> Any:
    """distinct `value_col` per `group_col` over the filtered facts with
    the author join; null values (author-less rows) stay uncounted.
    Columns: 0 group, 1 count. Without a units filter the facts dedupe
    on (group, citing work) before the join, so the hash aggregate sees
    about two rows per citing work instead of one per reference."""
    conds = [*conditions(institution, filters), *(extra_conds or [])]
    if needs_author_join(filters):
        # The units filter reads the authors tables; the join multiplies
        # rows, so the (group, value) groups form after the join.
        sq = select(group_col, value_col.label("val")).where(*conds).group_by(group_col, value_col)
        sq = _join_authors(sq, institution, outer=True).subquery()
    else:
        facts_sq = (
            select(group_col, _F.pure_uuid, _F.institution_id)
            .where(*conds)
            .group_by(group_col, _F.pure_uuid, _F.institution_id)
        ).subquery()
        group_out = facts_sq.c[0]
        aw_sq = and_(
            AuthorWork.institution_id == facts_sq.c.institution_id,
            AuthorWork.work_pure_uuid == facts_sq.c.pure_uuid,
        )
        ac_sq = and_(
            Author.institution_id == AuthorWork.institution_id,
            Author.pure_uuid == AuthorWork.author_pure_uuid,
            *([Author.confirmed.is_(True)] if institution.require_confirmed_affiliation else []),
        )
        sq = (
            select(group_out, value_col.label("val"))
            .select_from(facts_sq)
            .join(AuthorWork, aw_sq)
            .join(Author, ac_sq)
            .group_by(group_out, value_col)
            .subquery()
        )
    return select(sq.c[0], func.count(sq.c.val)).group_by(sq.c[0])


def _distinct_facts_count_stmt(group_col: Any, value_col: Any, conds: list[Any]) -> Any:
    """count of distinct `value_col` per `group_col` over the filtered
    facts, as a two-level hash group-by: a direct count(distinct ...)
    makes the planner sort the whole scan (about 3 s on the live facts).
    Columns: 0 group, 1 count."""
    sq = select(group_col, value_col).where(*conds).group_by(group_col, value_col).subquery()
    return select(sq.c[0], func.count()).group_by(sq.c[0])


def _publisher_breadth_stmts(institution: Institution, filters: CitedFilters) -> tuple[Any, Any]:
    """Per top publisher: distinct citing authors, distinct org units."""
    return (
        _distinct_by_group(institution, filters, _F.top_publisher_id, AuthorWork.author_pure_uuid),
        _distinct_by_group(institution, filters, _F.top_publisher_id, unit_key(filters.level)),
    )


def _journal_authors_stmt(institution: Institution, filters: CitedFilters) -> Any:
    """Per source: distinct citing authors."""
    return _distinct_by_group(
        institution, filters, func.coalesce(_F.source_id, "none"), AuthorWork.author_pure_uuid
    )


def _work_authors_stmt(
    institution: Institution, filters: CitedFilters, w_ids: list[str] | None = None
) -> Any:
    """Per cited work: distinct citing authors, optionally restricted to
    `w_ids` (a page)."""
    return _distinct_by_group(
        institution,
        filters,
        _F.cited_w_id,
        AuthorWork.author_pure_uuid,
        [_F.cited_w_id.in_(w_ids)] if w_ids is not None else None,
    )
