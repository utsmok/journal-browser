"""Cited-works journal/source list and CSV export."""

import asyncio
from collections import defaultdict
from typing import Any

from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...models import CitedReferenceFact, Institution, OpenalexPublisher
from ...queries import cache_epoch
from ...schemas import CitedJournalRow, CitedJournalsResponse
from ..cache import FACET_CACHE, SNAPSHOT_TTL, cache_fetch, cache_put
from ..concurrency import together
from ..export_cache import export_keep
from .common import (
    _F,
    _as_float,
    _best_deal,
    _csv_of,
    _cw_name_sq,
    _distinct_facts_count_stmt,
    _export,
    _join_authors,
    _journal_authors_stmt,
    _journal_deal_rows,
    _journal_name_expr,
    _journal_title_sq,
    _oa_split,
    _order_journals,
    _publisher_name_expr,
    _ratio,
    _rows_sq,
    _series_year_stmt,
    _totals_stmt,
    _trend,
    _year_totals,
)
from .filters import CitedFilters, conditions, need_condition, oa_split_counts, unit_count


def _journal_agg_stmt(institution: Institution, filters: CitedFilters, unit: str) -> Any:
    """Per-source aggregates without the author join: references counts
    stay row counts and breadth (distinct citing works) rides in a
    separate two-level query, so only a units filter or unit=authors
    pulls the join in. Citing authors come from _journal_authors_stmt.
    Columns: 0 sid, 1 issn_l, 2 name, 3 source_type, 4 pid, 5 pname,
    6 journal issn, 7 refs, 8 needs, 9 in_deal, 10.. OA."""
    join_authors = unit == "authors"
    conds = list(conditions(institution, filters))
    sid = func.coalesce(_F.source_id, "none")
    # Narrow joins: journals per distinct source id, cited_works as
    # (w_id, source_name); no full-table hashes.
    jn = _journal_title_sq(conds)
    cw = _cw_name_sq()
    jname = _journal_name_expr(jn.c.title, cw.c.source_name)
    stmt = select(
        sid,
        jn.c.issn_l,
        jname,
        _F.source_type,
        _F.top_publisher_id,
        _publisher_name_expr(),
        _F.journal_issn_l,
        unit_count(unit, author_joined=join_authors),
        unit_count(unit, need_condition(filters), author_joined=join_authors),
        unit_count(unit, _F.deal_id.is_not(None), author_joined=join_authors),
        *oa_split_counts(unit, author_joined=join_authors),
    ).select_from(CitedReferenceFact)
    stmt = stmt.outerjoin(jn, jn.c.openalex_id == _F.source_id)
    stmt = stmt.outerjoin(cw, cw.c.w_id == _F.cited_w_id)
    stmt = stmt.outerjoin(OpenalexPublisher, OpenalexPublisher.openalex_id == _F.top_publisher_id)
    if join_authors:
        stmt = _join_authors(stmt, institution, filters, outer=True)
    stmt = stmt.where(*conds)
    return stmt.group_by(
        sid,
        jn.c.issn_l,
        jname,
        _F.source_type,
        _F.top_publisher_id,
        _publisher_name_expr(),
        _F.journal_issn_l,
    )


async def _journal_bundle(
    session: AsyncSession, institution: Institution, filters: CitedFilters, unit: str
) -> dict[str, Any]:
    """Everything one journals answer needs. The aggregate keeps the
    author join out (see _journal_agg_stmt); citing authors ride in
    their own grouped query, breadth is a distinct count in the
    aggregate itself."""
    sid = func.coalesce(_F.source_id, "none").label("sid")
    age_sq = _rows_sq(institution, filters, (sid, _F.pure_uuid, _F.cited_w_id, _F.age_years))
    medians = select(
        age_sq.c.sid,
        func.percentile_cont(0.5).within_group(age_sq.c.age_years.asc()),
    ).where(age_sq.c.age_years.is_not(None))
    medians = medians.group_by(age_sq.c.sid)

    async def _q_agg(own: AsyncSession) -> list[Any]:
        return list((await own.execute(_journal_agg_stmt(institution, filters, unit))).all())

    async def _q_authors(own: AsyncSession) -> dict[Any, Any]:
        return {
            r[0]: int(r[1] or 0)
            for r in await own.execute(_journal_authors_stmt(institution, filters))
        }

    async def _q_medians(own: AsyncSession) -> dict[Any, Any]:
        return {r[0]: r[1] for r in (await own.execute(medians)).all()}

    async def _q_years(own: AsyncSession) -> dict[int, int]:
        return await _year_totals(own, institution, filters, unit)

    async def _q_series(own: AsyncSession) -> dict[Any, dict[int, int]]:
        per: dict[Any, dict[int, int]] = defaultdict(dict)
        rows = await own.execute(
            _series_year_stmt(institution, filters, unit, func.coalesce(_F.source_id, "none"), None)
        )
        for source, year, n, _needs in rows:
            per[source][int(year)] = int(n or 0)
        return per

    async def _q_deals(own: AsyncSession) -> dict[str, list[Any]]:
        per: dict[str, list[Any]] = defaultdict(list)
        for row in await _journal_deal_rows(own, institution, filters, drop=None):
            per[row[0]].append(row)
        return per

    async def _q_total(own: AsyncSession) -> Any:
        return (await own.execute(_totals_stmt(institution, filters, unit))).one()

    async def _q_breadth(own: AsyncSession) -> dict[Any, int]:
        stmt = _distinct_facts_count_stmt(
            func.coalesce(_F.source_id, "none"), _F.pure_uuid, conditions(institution, filters)
        )
        return {r[0]: int(r[1] or 0) for r in await own.execute(stmt)}

    (
        agg_rows,
        authors_map,
        breadth_map,
        medians_map,
        year_totals,
        series,
        deals,
        totals,
    ) = await together(
        session,
        [
            lambda own: _q_agg(own),
            lambda own: _q_authors(own),
            lambda own: _q_breadth(own),
            lambda own: _q_medians(own),
            lambda own: _q_years(own),
            lambda own: _q_series(own),
            lambda own: _q_deals(own),
            lambda own: _q_total(own),
        ],
    )
    return {
        "agg_rows": agg_rows,
        "authors": authors_map,
        "breadth": breadth_map,
        "medians": medians_map,
        "years": sorted(year_totals),
        "series": series,
        "deals": deals,
        "total": int(totals[0] or 0),
    }


def _journal_rows(bundle: dict[str, Any]) -> list[dict[str, Any]]:
    """One dict per source, in CitedJournalRow's field names. The page's
    rows are validated into the model per request (40 of them): a bundle
    of 40,000 models cost half a second of validation at every start."""
    total = bundle["total"]
    years: list[int] = bundle["years"]
    rows = []
    for row in bundle["agg_rows"]:
        sid = row[0]
        refs = int(row[7] or 0)
        needs = int(row[8] or 0)
        in_deal = int(row[9] or 0)
        deal = _best_deal(bundle["deals"].get(row[6], [])) if row[6] else None
        rows.append(
            {
                "source_id": sid,
                "issn_l": row[1],
                "name": row[2],
                "source_type": row[3],
                "publisher_id": row[4],
                "publisher_name": row[5] if row[4] is not None else None,
                "references": refs,
                "share": _ratio(refs, total),
                "needs_access": needs,
                "needs_access_share": _ratio(needs, refs),
                "oa": _oa_split(row, 10).model_dump(),
                "in_deal": in_deal,
                "in_deal_share": _ratio(in_deal, refs),
                "deal": deal.model_dump() if deal is not None else None,
                "citing_authors": int(bundle["authors"].get(sid) or 0),
                "median_age": _as_float(bundle["medians"].get(sid)),
                "trend": _trend(years, bundle["series"].get(sid, {})).model_dump(),
                "in_app": row[1] is not None,
                "citing_works": int(bundle["breadth"].get(sid) or 0),
            }
        )
    return rows


class _CitedJournalsDoc(BaseModel):
    """What the journal list caches: its rows as CitedJournalRow's fields
    in plain dicts, read back at JSON speed."""

    total: int
    rows: list[dict[str, Any]]


async def _journals_bundle(
    session: AsyncSession, institution: Institution, filters: CitedFilters, unit: str
) -> _CitedJournalsDoc:
    """The full journal list in the aggregate's natural order, cached
    once; the JSON endpoint and the CSV sort copies of its rows."""
    epoch = await cache_epoch(session)
    # A new name with the dict rows: a stored row of the previous build
    # would come back as the old CitedJournalsResponse.
    key = ("cited_journals_doc", institution.id, filters, unit, epoch)
    hit = await cache_fetch(FACET_CACHE, key, SNAPSHOT_TTL)
    if hit is None:
        # About a second of Python over 40,000 rows: off the event loop.
        rows = await asyncio.to_thread(
            _journal_rows, await _journal_bundle(session, institution, filters, unit)
        )
        hit = _CitedJournalsDoc(total=len(rows), rows=rows)
        cache_put(FACET_CACHE, key, hit)
    return hit


async def journals(
    session: AsyncSession,
    institution: Institution,
    filters: CitedFilters,
    *,
    sort: str,
    direction: str | None,
    offset: int,
    limit: int,
    unit: str,
) -> CitedJournalsResponse:
    """Paged source aggregates under the selected unit and filters."""
    bundle = await _journals_bundle(session, institution, filters, unit)
    rows = list(bundle.rows)
    _order_journals(rows, sort, direction)
    page = [CitedJournalRow.model_validate(r) for r in rows[offset : offset + limit]]
    return CitedJournalsResponse(total=bundle.total, rows=page)


async def journals_csv(
    session: AsyncSession,
    institution: Institution,
    filters: CitedFilters,
    *,
    unit: str,
) -> Response:
    """Cached CSV export of all filtered cited journals."""
    key, kept = await _export(session, institution, "cited-journals", filters, unit)
    if kept is not None:
        return kept
    bundle = await _journals_bundle(session, institution, filters, unit)
    rows = list(bundle.rows)
    _order_journals(rows, "needs", "desc")
    return export_keep(key, _csv_of(rows, CitedJournalRow, institution, "cited-journals"))
