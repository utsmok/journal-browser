"""Statement builders and small helpers shared by the cited-works
endpoints (services/cited/__init__.py keeps the endpoints themselves).
Nothing here answers a request on its own, so an endpoint family can
move to its own module later without an import cycle."""

import json
from typing import Any

from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel
from sqlalchemy import and_, case, distinct, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...models import (
    NO_PUBLISHER_ID,
    Author,
    AuthorWork,
    CitedReferenceFact,
    CitedReferenceRollup,
    CitedWork,
    CitedWorkUnit,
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
    CitedPublisherRow,
    CitedTrend,
)
from ..csv_export import csv_cells, csv_response, safe_filename
from ..deal_coverage import dj_scope
from ..export_cache import export_hit, export_key
from .filters import (
    OA_GROUPS,
    CitedFilters,
    author_joins,
    can_use_rollup,
    conditions,
    covered_need_condition,
    need_condition,
    oa_conditions,
    oa_split_counts,
    rollup_conditions,
    rollup_count,
    rollup_covered_need_condition,
    rollup_need_condition,
    rollup_oa_split_counts,
    rollup_uncovered_need_condition,
    uncovered_need_condition,
    unit_count,
    unit_key,
)


def _pid_cond(col: Any, pids: list[str | None]) -> Any:
    real_pids = [p for p in pids if p is not None]
    has_none = any(p is None for p in pids)
    if real_pids and has_none:
        return or_(col.in_(real_pids), col.is_(None))
    if real_pids:
        return col.in_(real_pids)
    return col.is_(None)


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


def _imprint_name_expr(source_name: Any = None) -> Any:
    """Imprint display name from the imprint facet's own value
    (host_org_id): the publisher table for P-ids, the cited work's
    source display name for the no-publisher bundle, whose host_org_id
    is a source id and whose host_org_name copy is the raw OpenAlex
    host organization (often an institution, not the repository).
    `source_name` is the CitedWork.source_name column of the joined
    table or narrow subquery; statements using this must outerjoin that
    column."""
    name = source_name if source_name is not None else CitedWork.source_name
    return case(
        (_F.top_publisher_id == NO_PUBLISHER_ID, name),
        else_=func.coalesce(OpenalexPublisher.display_name, _F.host_org_name),
    )


def _journal_name_expr(title: Any = None, source_name: Any = None) -> Any:
    """Journal display name, preferring the journals table. `title` and
    `source_name` are the joined (possibly narrow-subquery) columns."""
    t = title if title is not None else Journal.title
    name = source_name if source_name is not None else CitedWork.source_name
    return func.coalesce(t, name, _F.source_id)


def _cw_name_sq() -> Any:
    """(w_id, source_name) from cited_works, narrowed: the full row is
    ~400 bytes and a hash join over all of it costs seconds. OFFSET 0
    keeps the subquery a black box; without it the planner flattens it
    into a merge join that walks the whole cited_works index."""
    return select(CitedWork.w_id, CitedWork.source_name).offset(0).subquery()


def _journal_title_sq(conds: list[Any]) -> Any:
    """(openalex_id, title, issn_l) for the journals the filtered facts
    point at, via the distinct source ids; probing the journals index
    ~25k times beats hash-building the 709 MB table."""
    sids = select(_F.source_id).where(*conds).distinct().offset(0).subquery()
    # OFFSET 0 keeps the black-box shape: flattened, this degenerates
    # into a merge scan over the whole 709 MB journals table.
    return (
        select(Journal.openalex_id, Journal.title, Journal.issn_l)
        .join(sids, sids.c.source_id == Journal.openalex_id)
        .offset(0)
        .subquery()
    )


def _join_authors(
    stmt: Any,
    institution: Institution,
    filters: CitedFilters | None = None,
    *,
    outer: bool = False,
) -> Any:
    """Join author_works + authors for one institution. `outer` keeps the
    facts whose citing work has no linked author; a statement that adds
    breadth columns (citing authors, faculties) to a whole population
    needs it, or author-less references drop out of its counts. The
    units filter rides in conditions() (a cited_work_units IN on the
    facts' work id), so the join needs no unit predicate of its own."""
    aw_cond, author_cond = author_joins(institution)
    if outer:
        stmt = stmt.outerjoin(AuthorWork, aw_cond).outerjoin(Author, author_cond)
    else:
        stmt = stmt.join(AuthorWork, aw_cond).join(Author, author_cond)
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
    """CSV lines for model rows or for dicts in the model's field names."""
    for row in rows:
        dump = row.model_dump() if isinstance(row, BaseModel) else row
        yield csv_cells(_cells(dump, fields))


def csv_filename(institution: Institution, name: str) -> str:
    """The download name of one cited CSV export."""
    return f"{safe_filename(institution.code or 'cited')}-{name}.csv"


def _csv_of(rows: list[Any], model: Any, institution: Institution, name: str) -> StreamingResponse:
    fields = list(model.model_fields)
    return csv_response(csv_filename(institution, name), _model_lines(rows, fields), fields)


# --- shared aggregates ------------------------------------------------------


def _author_pairs_sq(institution: Institution) -> Any:
    """One row per (citing work, author) of the institution: `work` and
    `author`."""
    _, author_cond = author_joins(institution)
    return (
        select(AuthorWork.work_pure_uuid.label("work"), Author.pure_uuid.label("author"))
        .join(Author, author_cond)
        .where(AuthorWork.institution_id == institution.id)
        .subquery()
    )


def _unit_rows_sq(
    where: list[Any], unit: str, flag_conds: list[Any | None], *group_cols: Any
) -> Any:
    """The filtered facts grouped by `unit_key(unit)` and `group_cols`,
    with one bool_or flag per condition (`f{i}` for `flag_conds[i]`; a
    None condition gets no column). A row then stands for one `citing`
    or `cited` unit, with a flag set when any of its facts passes, so
    the counts above it are FILTER counts over few rows instead of one
    count(DISTINCT ...) per condition over every fact row. `authors`
    joins its authors above it, one row per (work, author) instead of
    one per fact."""
    key = unit_key(unit)
    flags = [
        func.bool_or(cond).label(f"f{i}") for i, cond in enumerate(flag_conds) if cond is not None
    ]
    return (
        select(key.label("key"), *group_cols, *flags)
        .where(*where)
        .group_by(key, *group_cols)
        .subquery()
    )


def _unit_counts_stmt(
    sq: Any, flag_conds: list[Any | None], unit: str, institution: Institution, *group_cols: Any
) -> Any:
    """One row per `group_cols` of `_unit_rows_sq` (one row in all without
    them), with per condition the number of units whose flag is set.
    `authors` joins the author pairs under the counts and counts those
    distinctly; every other unit is one row of `sq` already."""
    if unit == "authors":
        pairs = _author_pairs_sq(institution)
        counted = func.count(distinct(pairs.c.author))
        stmt = select(*group_cols).select_from(sq).join(pairs, pairs.c.work == sq.c.key)
    else:
        counted = func.count()
        stmt = select(*group_cols).select_from(sq)
    stmt = stmt.add_columns(
        *(
            counted if cond is None else counted.filter(sq.c[f"f{i}"])
            for i, cond in enumerate(flag_conds)
        )
    )
    return stmt.group_by(*group_cols) if group_cols else stmt


def _totals_stmt(
    institution: Institution, filters: CitedFilters, unit: str, *, drop: str | None = None
) -> Any:
    """count, needs_access, in_deal, OA split, needs_covered, needs_uncovered,
    in_read in one pass over the filtered facts.
    Column order: 0 count, 1 needs, 2 in_deal, 3..9 OA, 10 covered,
    11 uncovered, 12 in_read.

    The units with a distinct target count rows of `_unit_rows_sq`: 13
    count(DISTINCT author) aggregates over the joined facts took about
    50 s for UT, the grouped form about one second."""
    # The condition behind each column; None is the unrestricted count.
    flag_conds = [
        None,
        need_condition(filters),
        _F.deal_id.is_not(None),
        *oa_conditions(),
        covered_need_condition(filters),
        uncovered_need_condition(filters),
        _F.read_deal_id.is_not(None),
    ]
    where = conditions(institution, filters, drop=drop)
    if unit != "references":
        sq = _unit_rows_sq(where, unit, flag_conds)
        return _unit_counts_stmt(sq, flag_conds, unit, institution)
    return select(*(unit_count(unit, cond) for cond in flag_conds)).where(*where)


def _rollup_totals_stmt(
    institution: Institution, filters: CitedFilters, *, drop: str | None = None
) -> Any:
    """Rollup-backed equivalent of `_totals_stmt` (same 13-column layout)."""
    return select(
        rollup_count(),
        rollup_count(rollup_need_condition(filters)),
        rollup_count(CitedReferenceRollup.deal_id.is_not(None)),
        *rollup_oa_split_counts(),
        rollup_count(rollup_covered_need_condition(filters)),
        rollup_count(rollup_uncovered_need_condition(filters)),
        rollup_count(CitedReferenceRollup.read_deal_id.is_not(None)),
    ).where(*rollup_conditions(institution, filters, drop=drop))


def _rows_sq(institution: Institution, filters: CitedFilters, cols: tuple[Any, ...]) -> Any:
    """The filtered facts as rows for medians and percentiles. The facts
    are unique on (institution, pure_uuid, cited_w_id), and the units
    filter no longer joins the author tables, so no DISTINCT is needed."""
    stmt = select(*cols).where(*conditions(institution, filters))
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
    join_authors = unit == "authors"
    cols = [_F.citing_year, unit_count(unit, author_joined=join_authors)]
    if needs:
        cols.append(unit_count(unit, need_condition(filters), author_joined=join_authors))
    stmt = select(*cols).where(*conditions(institution, filters, drop=drop))
    if join_authors:
        stmt = _join_authors(stmt, institution, filters)
    return stmt.group_by(_F.citing_year)


def _oa_year_stmt(
    institution: Institution, filters: CitedFilters, unit: str, *, drop: str | None = None
) -> Any:
    """Per-citing-year OA split: (year, count per OA group...)."""
    join_authors = unit == "authors"
    stmt = select(_F.citing_year, *oa_split_counts(unit, author_joined=join_authors)).where(
        *conditions(institution, filters, drop=drop)
    )
    if join_authors:
        stmt = _join_authors(stmt, institution, filters)
    return stmt.group_by(_F.citing_year).order_by(_F.citing_year)


def _rollup_year_stmt(
    institution: Institution,
    filters: CitedFilters,
    *,
    drop: str | None = None,
    needs: bool = False,
) -> Any:
    """Rollup-backed per-citing-year counts: (year, count[, needs])."""
    cols: list[Any] = [CitedReferenceRollup.citing_year, rollup_count()]
    if needs:
        cols.append(rollup_count(rollup_need_condition(filters)))
    return (
        select(*cols)
        .where(*rollup_conditions(institution, filters, drop=drop))
        .group_by(CitedReferenceRollup.citing_year)
    )


def _rollup_oa_year_stmt(
    institution: Institution, filters: CitedFilters, *, drop: str | None = None
) -> Any:
    """Rollup-backed per-citing-year OA split: (year, count per OA group...)."""
    return (
        select(CitedReferenceRollup.citing_year, *rollup_oa_split_counts())
        .where(*rollup_conditions(institution, filters, drop=drop))
        .group_by(CitedReferenceRollup.citing_year)
        .order_by(CitedReferenceRollup.citing_year)
    )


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
    join_authors = unit == "authors"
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
        stmt = _join_authors(stmt, institution, filters)
    return stmt.group_by(*([] if dimension is None else [dimension]), _F.citing_year)


def _imprint_stmts(
    institution: Institution,
    filters: CitedFilters,
    unit: str,
    *,
    pids: list[str | None] | None = None,
) -> list[Any]:
    """Per (publisher, imprint) aggregates for the list rows, as two
    statements: one for facts with a real top publisher (no cited_works
    lookup needed; rollup-backed when `can_use_rollup` holds) and one for
    the unknown-publisher facts, whose name comes from the cited work's
    source. Columns in each: 0 pid, 1 imprint id, 2 name, 3 refs, 4 needs,
    5.. OA."""
    if pids is not None and not pids:
        return []
    join_authors = unit == "authors"
    use_rollup = can_use_rollup(filters, unit)
    cw = _cw_name_sq()
    counts = [
        unit_count(unit, author_joined=join_authors),
        unit_count(unit, need_condition(filters), author_joined=join_authors),
        *oa_split_counts(unit, author_joined=join_authors),
    ]

    def _build(unknown: bool) -> Any:
        if not unknown and use_rollup:
            r_col = CitedReferenceRollup
            r_pub_cond = and_(
                r_col.top_publisher_id != NO_PUBLISHER_ID, r_col.top_publisher_id.is_not(None)
            )
            r_iname = func.coalesce(OpenalexPublisher.display_name, r_col.host_org_name)
            r_counts = [
                rollup_count(),
                rollup_count(rollup_need_condition(filters)),
                *rollup_oa_split_counts(),
            ]
            r_conds = [*rollup_conditions(institution, filters), r_pub_cond]
            if pids is not None:
                r_conds.append(_pid_cond(r_col.top_publisher_id, pids))
            return (
                select(r_col.top_publisher_id, r_col.host_org_id, r_iname, *r_counts)
                .where(*r_conds)
                .outerjoin(OpenalexPublisher, OpenalexPublisher.openalex_id == r_col.host_org_id)
                .group_by(r_col.top_publisher_id, r_col.host_org_id, r_iname)
            )
        # Facts with a NULL top publisher belong to the unknown side:
        # `pid != 'no-publisher'` is not true for them, so statement A
        # would silently drop the whole NULL bundle without the OR.
        pub_cond = (
            or_(_F.top_publisher_id == NO_PUBLISHER_ID, _F.top_publisher_id.is_(None))
            if unknown
            else and_(_F.top_publisher_id != NO_PUBLISHER_ID, _F.top_publisher_id.is_not(None))
        )
        # Statement A never reads the cited-work source name (its facts
        # all have a real publisher), so its label is the coalesce only;
        # statement B gets the full case with the narrow join's column.
        iname = (
            func.coalesce(OpenalexPublisher.display_name, _F.host_org_name)
            if not unknown
            else _imprint_name_expr(cw.c.source_name)
        )
        f_conds = [*conditions(institution, filters), pub_cond]
        if pids is not None:
            f_conds.append(_pid_cond(_F.top_publisher_id, pids))
        stmt = select(_F.top_publisher_id, _F.host_org_id, iname, *counts).where(*f_conds)
        stmt = stmt.outerjoin(OpenalexPublisher, OpenalexPublisher.openalex_id == _F.host_org_id)
        if unknown:
            stmt = stmt.outerjoin(cw, cw.c.w_id == _F.cited_w_id)
        if join_authors:
            stmt = _join_authors(stmt, institution, filters)
        return stmt.group_by(_F.top_publisher_id, _F.host_org_id, iname)

    out = [_build(False)]
    if pids is None or any(p in (NO_PUBLISHER_ID, None) for p in pids):
        out.append(_build(True))
    return out


async def _journal_deal_rows(
    session: AsyncSession,
    institution: Institution,
    filters: CitedFilters,
    *,
    drop: str | None,
    issns: list[str] | None = None,
) -> list[Any]:
    """(issn_l, deal_id, name, consortium, status, start_year, end_year)
    per current deal covering a journal of the filtered facts (or restricted
    to `issns` when provided). Names come from the deal's publisher."""
    if issns is not None:
        if not issns:
            return []
        issn_col = DealJournal.issn_l
        stmt = (
            select(
                issn_col,
                Deal.id,
                Publisher.name,
                Deal.consortium,
                Deal.status,
                Deal.start_year,
                Deal.end_year,
            )
            .select_from(DealJournal)
            .join(Deal, Deal.id == DealJournal.deal_id)
            .join(DealInstitution, DealInstitution.deal_id == Deal.id)
            .outerjoin(Publisher, Publisher.id == Deal.publisher_id)
            .where(
                DealJournal.issn_l.in_(issns),
                Deal.status == "current",
                DealJournal.excluded.is_(False),
                DealInstitution.institution_id == institution.id,
                dj_scope(institution.id),
            )
            .order_by(issn_col, Deal.id)
        )
        return list((await session.execute(stmt)).all())

    issn_sq = select(_F.journal_issn_l).where(
        *conditions(institution, filters, drop=drop), _F.journal_issn_l.is_not(None)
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
    # Deterministic order: _best_deal keeps the first row among ties on
    # end_year, so the deal a journal reports must not depend on the
    # query plan.
    stmt = stmt.order_by(issn_sq.c.journal_issn_l, Deal.id)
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
# grouped queries. Each keeps one row per (group, author) before the outer
# count(distinct ...), so that count never sorts the joined rows.


def _distinct_by_group(
    institution: Institution,
    filters: CitedFilters,
    group_col: Any,
    value_cols: tuple[Any, ...],
    extra_conds: list[Any] | None = None,
) -> Any:
    """Per `group_col`: the distinct count of each `Author` column in
    `value_cols` over the citing works of the filtered facts; null values
    (author-less rows) stay uncounted. Columns: 0 group, then one count
    per value column, in order. The facts dedupe on (group, citing work)
    before the join, so the hash aggregate sees about two rows per citing
    work instead of one per reference; with a units filter, the author
    side only keeps unit-qualifying authors, matching the counts the
    units filter selects."""
    conds = [*conditions(institution, filters), *(extra_conds or [])]
    # OFFSET 0 keeps this a black box: without it the planner flattens
    # the subquery and falls back to a per-row author probe over every
    # citing-work row (2M+ index scans, seconds each run).
    facts_sq = (
        select(group_col, _F.pure_uuid, _F.institution_id)
        .where(*conds)
        .group_by(group_col, _F.pure_uuid, _F.institution_id)
        .offset(0)
    ).subquery()
    # The author side is a black box too, for the opposite reason: the
    # facts subquery hides its row count, so a plain join makes the
    # planner expect a few thousand rows and probe `authors` once per
    # author-work row (about 0.5M index scans). A subquery has no index
    # probe, so it hash-joins the few thousand authors instead.
    author_sq = (
        select(
            Author.institution_id,
            Author.pure_uuid,
            *[value.label(f"val{i}") for i, value in enumerate(value_cols)],
        )
        .where(
            Author.institution_id == institution.id,
            *([Author.confirmed.is_(True)] if institution.require_confirmed_affiliation else []),
        )
        .offset(0)
        .subquery()
    )
    vals = [author_sq.c[f"val{i}"] for i in range(len(value_cols))]
    sq = (
        select(facts_sq.c[0], *vals)
        .select_from(facts_sq)
        .join(
            AuthorWork,
            and_(
                AuthorWork.institution_id == facts_sq.c.institution_id,
                AuthorWork.work_pure_uuid == facts_sq.c.pure_uuid,
            ),
        )
        .join(
            author_sq,
            and_(
                author_sq.c.institution_id == AuthorWork.institution_id,
                author_sq.c.pure_uuid == AuthorWork.author_pure_uuid,
            ),
        )
        .group_by(facts_sq.c[0], *vals)
        .subquery()
    )
    # Count through `sq`'s own columns: naming `author_sq` here would add
    # it to the outer FROM list as an unjoined second table.
    return select(
        sq.c[0], *(func.count(distinct(sq.c[f"val{i}"])) for i in range(len(vals)))
    ).group_by(sq.c[0])


def _distinct_facts_count_stmt(group_col: Any, value_col: Any, conds: list[Any]) -> Any:
    """count of distinct `value_col` per `group_col` over the filtered
    facts, as a two-level hash group-by: a direct count(distinct ...)
    makes the planner sort the whole scan (about 3 s on the live facts).
    Columns: 0 group, 1 count."""
    sq = select(group_col, value_col).where(*conds).group_by(group_col, value_col).subquery()
    return select(sq.c[0], func.count()).group_by(sq.c[0])


def _publisher_breadth_stmt(
    institution: Institution, filters: CitedFilters, *, pids: list[str | None] | None = None
) -> Any:
    """Per top publisher: distinct citing authors, then distinct work-level
    units (cited_work_units) at the filter's level; works without a unit
    at that level stay uncounted in the unit column."""
    fact_conds = [*conditions(institution, filters)]
    if pids is not None:
        fact_conds.append(_pid_cond(_F.top_publisher_id, pids))
    facts_sq = (
        select(_F.top_publisher_id, _F.pure_uuid, _F.institution_id)
        .where(*fact_conds)
        .group_by(_F.top_publisher_id, _F.pure_uuid, _F.institution_id)
        .offset(0)
    ).subquery()
    author_sq = (
        select(Author.institution_id, Author.pure_uuid)
        .where(
            Author.institution_id == institution.id,
            *([Author.confirmed.is_(True)] if institution.require_confirmed_affiliation else []),
        )
        .offset(0)
        .subquery()
    )
    wu_sq = (
        select(CitedWorkUnit.institution_id, CitedWorkUnit.pure_uuid, CitedWorkUnit.unit)
        .where(CitedWorkUnit.institution_id == institution.id, CitedWorkUnit.level == filters.level)
        .offset(0)
        .subquery()
    )
    pairs = (
        select(
            facts_sq.c.top_publisher_id.label("grp"),
            author_sq.c.pure_uuid.label("av"),
            wu_sq.c.unit.label("uv"),
        )
        .select_from(facts_sq)
        .join(
            AuthorWork,
            and_(
                AuthorWork.institution_id == facts_sq.c.institution_id,
                AuthorWork.work_pure_uuid == facts_sq.c.pure_uuid,
            ),
        )
        .join(
            author_sq,
            and_(
                author_sq.c.institution_id == AuthorWork.institution_id,
                author_sq.c.pure_uuid == AuthorWork.author_pure_uuid,
            ),
        )
        .outerjoin(
            wu_sq,
            and_(
                wu_sq.c.institution_id == facts_sq.c.institution_id,
                wu_sq.c.pure_uuid == facts_sq.c.pure_uuid,
            ),
        )
        .group_by(facts_sq.c.top_publisher_id, author_sq.c.pure_uuid, wu_sq.c.unit)
        .subquery()
    )
    return select(
        pairs.c.grp, func.count(distinct(pairs.c.av)), func.count(distinct(pairs.c.uv))
    ).group_by(pairs.c.grp)


def _journal_authors_stmt(institution: Institution, filters: CitedFilters) -> Any:
    """Per source: distinct citing authors."""
    return _distinct_by_group(
        institution, filters, func.coalesce(_F.source_id, "none"), (Author.pure_uuid,)
    )


def _work_authors_stmt(
    institution: Institution, filters: CitedFilters, w_ids: list[str] | None = None
) -> Any:
    """Per cited work: distinct citing authors, optionally restricted to
    `w_ids` (a page). The author side is deduped to (work, author) pairs
    first, then joined to the facts; the OFFSET 0 in the facts subquery
    stops the planner from flattening it and falling back to a
    row-by-row index probe per author-work row."""
    au_sq = (
        select(AuthorWork.work_pure_uuid, AuthorWork.author_pure_uuid)
        .join(
            Author,
            and_(
                Author.institution_id == AuthorWork.institution_id,
                Author.pure_uuid == AuthorWork.author_pure_uuid,
                *(
                    [Author.confirmed.is_(True)]
                    if institution.require_confirmed_affiliation
                    else []
                ),
            ),
        )
        .where(AuthorWork.institution_id == institution.id)
        .subquery()
    )
    facts_sq = (
        select(_F.cited_w_id, _F.pure_uuid)
        .where(
            *conditions(institution, filters),
            *([_F.cited_w_id.in_(w_ids)] if w_ids is not None else []),
        )
        .offset(0)
        .subquery()
    )
    pairs = (
        select(facts_sq.c.cited_w_id, au_sq.c.author_pure_uuid.label("val"))
        .join(au_sq, au_sq.c.work_pure_uuid == facts_sq.c.pure_uuid)
        .group_by(facts_sq.c.cited_w_id, au_sq.c.author_pure_uuid)
        .subquery()
    )
    return select(pairs.c.cited_w_id, func.count()).group_by(pairs.c.cited_w_id)


def _order_rows(
    rows: list[Any],
    sort: str,
    direction: str | None,
    keys: dict[str, Any],
    name_of: Any,
    unknown_of: Any,
    id_of: Any,
) -> None:
    """In-place sort: value key first (nulls last either way), then a
    stable pass that keeps the unknown-publisher/source row at the end.
    id_of breaks ties, so rows with equal keys always come out in the same
    order (the rows arrive in whatever order the database produced)."""
    direction = direction or ("asc" if sort == "name" else "desc")
    if sort == "name":
        if direction == "desc":
            rows.sort(key=lambda r: (name_of(r) or "", id_of(r)), reverse=True)
            rows.sort(key=lambda r: name_of(r) is None)
        else:
            rows.sort(key=lambda r: (name_of(r) is None, name_of(r) or "", id_of(r)))
    else:

        def key(row: Any) -> tuple[int, float, Any]:
            value = keys[sort](row)
            if value is None:
                return (1, 0.0, id_of(row))
            return (0, -float(value) if direction == "desc" else float(value), id_of(row))

        rows.sort(key=key)
    if sort == "name":
        rows.sort(key=unknown_of)


def _order_publishers(rows: list[CitedPublisherRow], sort: str, direction: str | None) -> None:
    _order_rows(
        rows,
        sort,
        direction,
        {
            "uncovered": lambda r: r.needs_access_uncovered,
            "needs": lambda r: r.needs_access,
            "references": lambda r: r.references,
            "share": lambda r: r.share,
            "deal": lambda r: r.in_deal_share,
            "breadth": lambda r: r.citing_authors,
            "age": lambda r: r.median_age,
            "growth": lambda r: r.growth,
            "name": lambda r: r.publisher_name,
        },
        lambda r: r.publisher_name,
        lambda r: r.publisher_id is None,
        lambda r: r.publisher_id or "",
    )


def _order_journals(rows: list[dict[str, Any]], sort: str, direction: str | None) -> None:
    """In-place sort of the journal list's rows, plain dicts in
    CitedJournalRow's field names (_journal_rows)."""
    _order_rows(
        rows,
        sort,
        direction,
        {
            "uncovered": lambda r: r["needs_access_uncovered"],
            "needs": lambda r: r["needs_access"],
            "references": lambda r: r["references"],
            "share": lambda r: r["share"],
            "deal": lambda r: r["in_deal_share"],
            "breadth": lambda r: r["citing_works"],
            "age": lambda r: r["median_age"],
            "name": lambda r: r["name"],
        },
        lambda r: r["name"],
        lambda r: r["source_id"] == "none",
        lambda r: r["source_id"] or "",
    )


async def _year_totals(
    session: AsyncSession, institution: Institution, filters: CitedFilters, unit: str
) -> dict[int, int]:
    rows = await session.execute(_year_stmt(institution, filters, unit))
    return {int(year): int(n or 0) for year, n in rows}


async def _publisher_names(
    session: AsyncSession, institution: Institution, filters: CitedFilters, pids: list[str]
) -> dict[str, str | None]:
    if not pids:
        return {}
    stmt = (
        select(_F.top_publisher_id, _publisher_name_expr())
        .outerjoin(OpenalexPublisher, OpenalexPublisher.openalex_id == _F.top_publisher_id)
        .where(*conditions(institution, filters), _F.top_publisher_id.in_(pids))
        .group_by(_F.top_publisher_id, _publisher_name_expr())
    )
    return {row[0]: row[1] for row in await session.execute(stmt)}


def _raw_csv(
    institution: Institution, name: str, fields: list[str], rows: list[list[Any]]
) -> StreamingResponse:
    async def _lines():
        for row in rows:
            yield csv_cells(_cells(dict(zip(fields, row, strict=True)), fields))

    return csv_response(csv_filename(institution, name), _lines(), fields)


async def _export(
    session: AsyncSession, institution: Institution, name: str, *parts: Any
) -> tuple[tuple, Response | None]:
    """(key, kept response) of one cited CSV export. The response is None
    when the caller must build the document and hand it to export_keep()
    under the key (export_cache.py)."""
    key = await export_key(session, name, institution.id, *parts)
    return key, await export_hit(key, csv_filename(institution, name))
