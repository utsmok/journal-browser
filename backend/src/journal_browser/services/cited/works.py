"""Cited-works work list endpoint and CSV export."""

from dataclasses import replace
from typing import Any

from fastapi.responses import Response
from sqlalchemy import distinct, func, literal, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...models import CitedReferenceFact, CitedWork, Institution, OpenalexPublisher
from ...queries import cache_epoch
from ...schemas import CitedWorkRow, CitedWorksResponse
from ..cache import FACET_CACHE, SNAPSHOT_TTL, cache_fetch, cache_put
from ..csv_export import csv_response, csv_stream
from ..export_cache import export_keep
from .common import _F, _export, _join_authors, _work_authors_stmt, csv_filename
from .filters import CitedFilters, conditions, unit_count

_WORK_FIELDS = (
    "w_id",
    "doi",
    "title",
    "publication_year",
    "work_type",
    "source_id",
    "source_name",
    "publisher_id",
    "publisher_name",
    "oa_status",
    "oa_url",
    "best_oa_license",
    "primary_license",
    "citing_works",
    "citing_authors",
    "is_own",
)

#: Aggregate columns 0-12 map 1:1 onto the first _WORK_FIELDS entries;
#: 14 is citing_works and 15 is_own, citing_authors comes from
#: _work_authors_stmt.
_WORK_CELLS = (*range(13), 14)


def _work_core(institution: Institution, filters: CitedFilters, unit: str, sort: str) -> Any:
    """Narrow per-work aggregate: facts grouped by cited_w_id, plus the
    distinct citing-works count in its own two-level subquery. Sorting
    and paging happen on this narrow result; the wide cited_works
    display columns join only afterwards (see _work_page_stmt), which
    keeps the big sort cheap. Columns: 0 w_id, 1 citing_works, 2 is_own,
    3 refs, 4 publication_year, 5 cited_by_count. The cited_works join
    (probing 760k PKs on the live facts) only runs for sort='cited_by';
    sort='year' reads cited_reference_facts.publication_year directly."""
    join_authors = unit == "authors"
    conds = list(conditions(institution, filters))
    if unit in ("references", "citing") and not join_authors:
        # One scan in two grouped levels: (cited work, citing work)
        # first, then the per-work rollup. No author join runs here, so
        # refs is a plain row count per work (the facts are unique on
        # (citing work, cited work)) and citing works is the number of
        # distinct citing works.
        l1_cols: list[Any] = [
            _F.cited_w_id,
            _F.pure_uuid,
            func.bool_or(_F.cited_is_own).label("is_own"),
            func.count().label("n"),
        ]
        if sort == "year":
            l1_cols.append(func.max(_F.publication_year).label("pub_year"))
        l1 = select(*l1_cols).select_from(CitedReferenceFact).where(*conds)
        if filters.fetched:
            l1 = l1.join(CitedWork, CitedWork.w_id == _F.cited_w_id).where(CitedWork.status == "ok")
        l2 = l1.group_by(_F.cited_w_id, _F.pure_uuid).subquery()
        agg_cols: list[Any] = [
            l2.c.cited_w_id,
            func.count().label("citing_works"),
            func.sum(l2.c.n).label("refs"),
            func.bool_or(l2.c.is_own).label("is_own"),
        ]
        if sort == "year":
            agg_cols.append(func.max(l2.c.pub_year).label("publication_year"))
        agg = select(*agg_cols).group_by(l2.c.cited_w_id).subquery()
        stmt = select(agg.c.cited_w_id, agg.c.citing_works, agg.c.is_own, agg.c.refs).select_from(
            agg
        )
        if sort == "year":
            stmt = stmt.add_columns(agg.c.publication_year, literal(None).label("cited_by_count"))
        elif sort == "cited_by":
            stmt = stmt.join(CitedWork, CitedWork.w_id == agg.c.cited_w_id).add_columns(
                literal(None).label("publication_year"), CitedWork.cited_by_count
            )
        else:
            stmt = stmt.add_columns(
                literal(None).label("publication_year"), literal(None).label("cited_by_count")
            )
        return stmt

    agg_cols_b: list[Any] = [
        _F.cited_w_id,
        func.bool_or(_F.cited_is_own).label("is_own"),
        unit_count(unit, author_joined=join_authors).label("refs"),
    ]
    if sort == "year":
        agg_cols_b.append(func.max(_F.publication_year).label("publication_year"))
    agg_inner = select(*agg_cols_b).select_from(CitedReferenceFact).where(*conds)
    cw_inner = select(_F.cited_w_id, _F.pure_uuid).select_from(CitedReferenceFact).where(*conds)
    if filters.fetched:
        agg_inner = agg_inner.join(CitedWork, CitedWork.w_id == _F.cited_w_id).where(
            CitedWork.status == "ok"
        )
        cw_inner = cw_inner.join(CitedWork, CitedWork.w_id == _F.cited_w_id).where(
            CitedWork.status == "ok"
        )
    if join_authors:
        agg_inner = _join_authors(agg_inner, institution, filters, outer=True)
    # A count(distinct ...) in the grouped aggregate makes the planner
    # sort the whole scan, so distinct citing works counts ride in their
    # own two-level subquery joined on the non-null cited_w_id.
    sq = agg_inner.group_by(_F.cited_w_id).subquery()
    cw_sq = cw_inner.group_by(_F.cited_w_id, _F.pure_uuid).subquery()
    cw_count = (
        select(cw_sq.c.cited_w_id, func.count().label("citing_works"))
        .group_by(cw_sq.c.cited_w_id)
        .subquery()
    )
    stmt = select(sq.c.cited_w_id, cw_count.c.citing_works, sq.c.is_own, sq.c.refs).select_from(sq)
    stmt = stmt.join(cw_count, cw_count.c.cited_w_id == sq.c.cited_w_id)
    if sort == "year":
        stmt = stmt.add_columns(sq.c.publication_year, literal(None).label("cited_by_count"))
    elif sort == "cited_by":
        stmt = stmt.join(CitedWork, CitedWork.w_id == sq.c.cited_w_id).add_columns(
            literal(None).label("publication_year"), CitedWork.cited_by_count
        )
    else:
        stmt = stmt.add_columns(
            literal(None).label("publication_year"), literal(None).label("cited_by_count")
        )
    return stmt


def _work_ordered(stmt: Any, sort: str, direction: str | None) -> Any:
    direction = direction or "desc"
    order_col: Any = {
        "citing_works": 1,
        "cited": 3,
        "year": 4,
        "cited_by": 5,
    }[sort]
    if isinstance(order_col, int):
        order_col = stmt.selected_columns[order_col]
    term = order_col.desc().nulls_last() if direction == "desc" else order_col.asc().nulls_last()
    return stmt.order_by(term, stmt.selected_columns[0].asc())


def _work_page_ordered(stmt: Any, core_sq: Any, sort: str, direction: str | None) -> Any:
    """Keep the outer joined query and CSV stream in the same sort order."""
    direction = direction or "desc"
    col_map = {
        "citing_works": core_sq.c.citing_works,
        "cited": core_sq.c.refs,
        "year": core_sq.c.publication_year,
        "cited_by": core_sq.c.cited_by_count,
    }
    order_col = col_map[sort]
    term = order_col.desc().nulls_last() if direction == "desc" else order_col.asc().nulls_last()
    return stmt.order_by(term, core_sq.c.cited_w_id.asc())


def _work_page_stmt(
    institution: Institution,
    filters: CitedFilters,
    unit: str,
    sort: str,
    direction: str | None,
    limit: int | None,
    offset: int = 0,
) -> Any:
    """The works list ordered on the narrow aggregate; the cited_works
    display columns join after sort and paging, so only the page rows
    carry the wide columns."""
    core = _work_ordered(_work_core(institution, filters, unit, sort), sort, direction)
    if limit is not None:
        core = core.offset(offset).limit(limit)
    core_sq = core.subquery()
    stmt = (
        select(
            core_sq.c.cited_w_id,
            CitedWork.doi_normalized,
            CitedWork.title,
            CitedWork.publication_year,
            CitedWork.work_type,
            CitedWork.source_id,
            CitedWork.source_name,
            CitedWork.top_publisher_id,
            func.coalesce(OpenalexPublisher.display_name, CitedWork.top_publisher_name),
            CitedWork.oa_status,
            CitedWork.oa_url,
            CitedWork.best_oa_license,
            CitedWork.primary_license,
            CitedWork.cited_by_count,
            core_sq.c.citing_works,
            core_sq.c.is_own,
            core_sq.c.refs,
        )
        .select_from(core_sq)
        .join(CitedWork, CitedWork.w_id == core_sq.c.cited_w_id)
        .outerjoin(OpenalexPublisher, OpenalexPublisher.openalex_id == CitedWork.top_publisher_id)
    )
    return _work_page_ordered(stmt, core_sq, sort, direction)


def _work_total_stmt(institution: Institution, filters: CitedFilters) -> Any:
    """Distinct cited works behind the works list; the cited_works join
    only serves the `fetched` filter."""
    stmt = select(func.count(distinct(_F.cited_w_id))).where(*conditions(institution, filters))
    if filters.fetched:
        stmt = stmt.join(CitedWork, CitedWork.w_id == _F.cited_w_id).where(CitedWork.status == "ok")
    return stmt


def _work_row(row: Any, authors: dict[str, int]) -> CitedWorkRow:
    values = list(row)
    return CitedWorkRow(
        w_id=values[0],
        doi=values[1],
        title=values[2],
        publication_year=values[3],
        work_type=values[4],
        source_id=values[5],
        source_name=values[6],
        publisher_id=values[7],
        publisher_name=values[8] if values[7] is not None else None,
        oa_status=values[9],
        oa_url=values[10],
        best_oa_license=values[11],
        primary_license=values[12],
        citing_works=int(values[14] or 0),
        citing_authors=int(authors.get(values[0]) or 0),
        is_own=bool(values[15]),
    )


async def works(
    session: AsyncSession,
    institution: Institution,
    filters: CitedFilters,
    *,
    sort: str,
    direction: str | None,
    offset: int,
    limit: int,
    unit: str,
    fetched: bool = False,
) -> CitedWorksResponse:
    """Paged cited works sorted by citations, year, or global cited_by_count."""
    if fetched:
        filters = replace(filters, fetched=True)
    epoch = await cache_epoch(session)
    key = ("cited_works", institution.id, filters, unit, sort, direction, offset, limit, epoch)
    hit = await cache_fetch(FACET_CACHE, key, SNAPSHOT_TTL)
    if hit is not None:
        return hit

    total = int(await session.scalar(_work_total_stmt(institution, filters)) or 0)
    paged = _work_page_stmt(institution, filters, unit, sort, direction, limit, offset)
    page = list((await session.execute(paged)).all())
    ids = [row[0] for row in page]
    authors: dict[str, int] = {}
    if ids:
        # One small per-page query for the authors, so the aggregate
        # over all facts stays free of the multiplying author join.
        authors = {
            r[0]: int(r[1] or 0)
            for r in await session.execute(_work_authors_stmt(institution, filters, ids))
        }
    built = CitedWorksResponse(total=total, rows=[_work_row(row, authors) for row in page])
    cache_put(FACET_CACHE, key, built)
    return built


async def works_csv(
    session: AsyncSession,
    institution: Institution,
    filters: CitedFilters,
    *,
    unit: str,
    fetched: bool = False,
) -> Response:
    """Every filtered cited work, kept as a file after the first download
    (export_cache.py)."""
    key, kept = await _export(session, institution, "cited-works", filters, unit, fetched)
    if kept is not None:
        return kept
    if fetched:
        filters = replace(filters, fetched=True)
    stmt = _work_page_stmt(institution, filters, unit, "citing_works", "desc", None)
    authors = {
        r[0]: int(r[1] or 0)
        for r in await session.execute(_work_authors_stmt(institution, filters))
    }

    def _line(row: Any) -> list[Any]:
        values = list(row)
        return [*[values[i] for i in _WORK_CELLS], authors.get(values[0], 0), values[15]]

    lines = await csv_stream(session, stmt, _line)
    return export_keep(
        key, csv_response(csv_filename(institution, "cited-works"), lines, list(_WORK_FIELDS))
    )
