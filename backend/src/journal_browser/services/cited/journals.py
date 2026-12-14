"""Cited-works journal/source list and CSV export."""

import asyncio
from collections import defaultdict
from collections.abc import AsyncIterator
from dataclasses import replace
from typing import Any

from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import and_, distinct, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...models import (
    Author,
    AuthorWork,
    CitedReferenceFact,
    CitedWork,
    Institution,
    Journal,
    OpenalexPublisher,
    ReadDeal,
)
from ...queries import cache_epoch
from ...schemas import CitedJournalRow, CitedJournalsResponse
from ..cache import FACET_CACHE, SNAPSHOT_TTL, cache_build
from ..concurrency import together
from ..csv_export import csv_cells, csv_response
from ..export_cache import export_keep
from .common import (
    _F,
    _as_float,
    _best_deal,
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
    _rollup_year_stmt,
    _rows_sq,
    _series_year_stmt,
    _totals_stmt,
    _trend,
    _year_totals,
    csv_filename,
)
from .filters import (
    OA_GROUPS,
    CitedFilters,
    author_joins,
    can_use_rollup,
    conditions,
    need_condition,
    oa_split_counts,
    uncovered_need_condition,
    unit_count,
)

_PAGE_FIRST_SORTS = frozenset({"uncovered", "needs", "references", "share", "deal"})

_JOURNAL_CSV_FIELDS = [
    "source_id",
    "issn_l",
    "name",
    "source_type",
    "publisher_id",
    "publisher_name",
    "references",
    "share",
    "needs_access",
    "needs_access_share",
    "needs_access_uncovered",
    "needs_access_uncovered_share",
    "in_deal",
    "in_deal_share",
    "deal_name",
    "deal_end_year",
    "read_deal_name",
    "in_read",
    "in_read_share",
    "citing_works",
    "citing_authors",
    "median_age",
    "in_app",
    "relative_share",
    "oa_gold",
    "oa_hybrid",
    "oa_diamond",
    "oa_bronze",
    "oa_green",
    "oa_closed",
    "oa_unknown",
]


def _oa_group_cond(group: str) -> Any:
    if group == "unknown":
        return _F.oa_status.is_(None)
    return _F.oa_status == group


#: Journals with fewer references in the selection get no relative
#: share (the number is noise below this floor).
RELATIVE_SHARE_MIN = 20


def _relative_share(
    refs: int, total_sel: int, refs_inst: int | None, total_inst: int | None
) -> float | None:
    """Row share within the selection over row share for the whole
    institution, same filters minus units; None without a units filter,
    when either side is empty, or when the journal has fewer than
    RELATIVE_SHARE_MIN references in the selection."""
    if refs < RELATIVE_SHARE_MIN:
        return None
    if not total_sel or not total_inst or refs_inst is None:
        return None
    inst_share = _ratio(refs_inst, total_inst)
    return _ratio(refs, total_sel) / inst_share if inst_share else None


def _lean_journal_agg_stmt(institution: Institution, filters: CitedFilters, unit: str) -> Any:
    """Lean per-source aggregate over cited_reference_facts with NO joins
    to journals, cited_works, or openalex_publishers during the full scan.
    For unit='authors', uses a two-level (sid, pure_uuid) subquery before
    joining AuthorWork/Author so it finishes in <1s.
    Columns: 0 sid, 1 source_type, 2 pid, 3 pname, 4 journal_issn_l,
    5 refs, 6 needs, 7 uncovered, 8 in_deal, 9..15 oa_gold..oa_unknown,
    16 in_read."""
    conds = list(conditions(institution, filters))
    sid = func.coalesce(_F.source_id, "none").label("sid")

    if unit == "authors":
        l1 = (
            select(
                sid,
                _F.pure_uuid,
                func.min(_F.source_type).label("stype"),
                func.min(_F.top_publisher_id).label("pid"),
                func.min(_F.top_publisher_name).label("pname"),
                func.min(_F.journal_issn_l).label("jissn"),
                func.bool_or(need_condition(filters)).label("is_need"),
                func.bool_or(uncovered_need_condition(filters)).label("is_uncovered"),
                func.bool_or(_F.deal_id.is_not(None)).label("is_deal"),
                *[func.bool_or(_oa_group_cond(g)).label(f"oa_{g}") for g in OA_GROUPS],
                func.bool_or(_F.read_deal_id.is_not(None)).label("is_read"),
            )
            .select_from(CitedReferenceFact)
            .where(*conds)
            .group_by(sid, _F.pure_uuid)
            .subquery()
        )
        _, author_cond = author_joins(institution)
        aw_cond = and_(
            AuthorWork.work_pure_uuid == l1.c.pure_uuid,
            AuthorWork.institution_id == institution.id,
        )
        stmt = (
            select(
                l1.c.sid,
                func.min(l1.c.stype),
                func.min(l1.c.pid),
                func.min(l1.c.pname),
                func.min(l1.c.jissn),
                func.count(distinct(Author.pure_uuid)),
                func.count(distinct(Author.pure_uuid)).filter(l1.c.is_need),
                func.count(distinct(Author.pure_uuid)).filter(l1.c.is_uncovered),
                func.count(distinct(Author.pure_uuid)).filter(l1.c.is_deal),
                *[
                    func.count(distinct(Author.pure_uuid)).filter(getattr(l1.c, f"oa_{g}"))
                    for g in OA_GROUPS
                ],
                func.count(distinct(Author.pure_uuid)).filter(l1.c.is_read),
            )
            .select_from(l1)
            .outerjoin(AuthorWork, aw_cond)
            .outerjoin(Author, author_cond)
        )
        return stmt.group_by(l1.c.sid)

    return (
        select(
            sid,
            func.min(_F.source_type),
            func.min(_F.top_publisher_id),
            func.min(_F.top_publisher_name),
            func.min(_F.journal_issn_l),
            unit_count(unit),
            unit_count(unit, need_condition(filters)),
            unit_count(unit, uncovered_need_condition(filters)),
            unit_count(unit, _F.deal_id.is_not(None)),
            *oa_split_counts(unit),
            unit_count(unit, _F.read_deal_id.is_not(None)),
        )
        .select_from(CitedReferenceFact)
        .where(*conds)
        .group_by(sid)
    )


class _LeanJournalsDoc(BaseModel):
    total_refs: int
    rows: list[dict[str, Any]]


async def _lean_journals_bundle(
    session: AsyncSession, institution: Institution, filters: CitedFilters, unit: str
) -> _LeanJournalsDoc:
    epoch = await cache_epoch(session)
    key = ("cited_journals_lean", institution.id, filters, unit, epoch)

    async def _build() -> _LeanJournalsDoc:
        if unit == "references":
            agg_rows = list(
                (await session.execute(_lean_journal_agg_stmt(institution, filters, unit))).all()
            )
            total_refs = sum(int(row[5] or 0) for row in agg_rows)
        else:

            async def _q_agg(own: AsyncSession) -> list[Any]:
                return list(
                    (await own.execute(_lean_journal_agg_stmt(institution, filters, unit))).all()
                )

            async def _q_total(own: AsyncSession) -> Any:
                return (await own.execute(_totals_stmt(institution, filters, unit))).one()

            agg_rows, totals = await together(
                session,
                [lambda own: _q_agg(own), lambda own: _q_total(own)],
            )
            total_refs = int(totals[0] or 0)
        inst_rows: dict[Any, Any] = {}
        inst_total: int | None = None
        if filters.units:
            inst_filters = replace(filters, units=None)
            inst_rows = {
                row[0]: int(row[5] or 0)
                for row in (
                    await session.execute(_lean_journal_agg_stmt(institution, inst_filters, unit))
                ).all()
            }
            inst_total = (
                sum(inst_rows.values())
                if unit == "references"
                else int(
                    (await session.execute(_totals_stmt(institution, inst_filters, unit))).one()[0]
                    or 0
                )
            )
        rows: list[dict[str, Any]] = []
        for row in agg_rows:
            refs = int(row[5] or 0)
            needs = int(row[6] or 0)
            uncovered = int(row[7] or 0)
            in_deal = int(row[8] or 0)
            in_read = int(row[16] or 0)
            rows.append(
                {
                    "source_id": row[0],
                    "source_type": row[1],
                    "publisher_id": row[2],
                    "publisher_name": row[3] if row[2] is not None else None,
                    "journal_issn_l": row[4],
                    "references": refs,
                    "share": _ratio(refs, total_refs),
                    "needs_access": needs,
                    "needs_access_share": _ratio(needs, refs),
                    "needs_access_uncovered": uncovered,
                    "needs_access_uncovered_share": _ratio(uncovered, refs),
                    "in_deal": in_deal,
                    "in_deal_share": _ratio(in_deal, refs),
                    "oa": _oa_split(row, 9).model_dump(),
                    "in_read": in_read,
                    "in_read_share": _ratio(in_read, refs),
                    "relative_share": _relative_share(
                        refs, total_refs, inst_rows.get(row[0]), inst_total
                    ),
                }
            )
        return _LeanJournalsDoc(total_refs=total_refs, rows=rows)

    return await cache_build(FACET_CACHE, key, SNAPSHOT_TTL, _build)


async def _read_deal_names_by_sid(
    session: AsyncSession, conds: list[Any], sid_expr: Any, extra_conds: tuple[Any, ...] = ()
) -> dict[Any, str | None]:
    """Per coalesced source id: the name of the current read deal covering
    the most of the source's filtered references, or None."""
    votes = (
        await session.execute(
            select(sid_expr, _F.read_deal_id, func.count())
            .where(*conds, *extra_conds, _F.read_deal_id.is_not(None))
            .group_by(sid_expr, _F.read_deal_id)
        )
    ).all()
    counts: dict[Any, tuple[int, int]] = {}
    for sidv, read_deal_id, n in votes:
        current = counts.get(sidv)
        if current is None or n > current[0]:
            counts[sidv] = (int(n), int(read_deal_id))
    if not counts:
        return {}
    names = {
        row[0]: row[1]
        for row in await session.execute(
            select(ReadDeal.id, ReadDeal.name).where(
                ReadDeal.id.in_({c[1] for c in counts.values()})
            )
        )
    }
    return {sidv: names.get(deal_id) for sidv, (_n, deal_id) in counts.items()}


def _sid_filter(page_sids: list[str]) -> Any:
    has_none = "none" in page_sids
    non_none = [s for s in page_sids if s != "none"]
    if has_none and non_none:
        return or_(_F.source_id.is_(None), _F.source_id.in_(non_none))
    if has_none:
        return _F.source_id.is_(None)
    return _F.source_id.in_(non_none)


async def _enrich_page_journals(
    session: AsyncSession,
    institution: Institution,
    filters: CitedFilters,
    unit: str,
    page_rows: list[dict[str, Any]],
) -> list[CitedJournalRow]:
    if not page_rows:
        return []
    page_sids = [r["source_id"] for r in page_rows]
    non_none_sids = [s for s in page_sids if s != "none"]
    page_pids = list({r["publisher_id"] for r in page_rows if r["publisher_id"] is not None})
    conds = list(conditions(institution, filters))
    sid_cond = _sid_filter(page_sids)
    sid_expr = func.coalesce(_F.source_id, "none").label("sid")

    async def _q_journals(own: AsyncSession) -> dict[str | None, tuple[str | None, str | None]]:
        if not non_none_sids:
            return {}
        stmt = select(Journal.openalex_id, Journal.title, Journal.issn_l).where(
            Journal.openalex_id.in_(non_none_sids)
        )
        return {r[0]: (r[1], r[2]) for r in (await own.execute(stmt)).all()}

    async def _q_cw_names(own: AsyncSession) -> dict[str, str | None]:
        stmt = (
            select(sid_expr, func.min(CitedWork.source_name))
            .select_from(CitedReferenceFact)
            .join(CitedWork, CitedWork.w_id == _F.cited_w_id)
            .where(*conds, sid_cond)
            .group_by(sid_expr)
        )
        return {r[0]: r[1] for r in (await own.execute(stmt)).all()}

    async def _q_pub_names(own: AsyncSession) -> dict[str, str | None]:
        if not page_pids:
            return {}
        stmt = select(OpenalexPublisher.openalex_id, OpenalexPublisher.display_name).where(
            OpenalexPublisher.openalex_id.in_(page_pids)
        )
        return {r[0]: r[1] for r in (await own.execute(stmt)).all()}

    async def _q_breadth(own: AsyncSession) -> dict[str, int]:
        stmt = _distinct_facts_count_stmt(sid_expr, _F.pure_uuid, [*conds, sid_cond])
        return {r[0]: int(r[1] or 0) for r in (await own.execute(stmt)).all()}

    async def _q_authors(own: AsyncSession) -> dict[str, int]:
        stmt = (
            _join_authors(
                select(sid_expr, func.count(distinct(Author.pure_uuid))).select_from(
                    CitedReferenceFact
                ),
                institution,
                filters,
            )
            .where(*conds, sid_cond)
            .group_by(sid_expr)
        )
        return {r[0]: int(r[1] or 0) for r in (await own.execute(stmt)).all()}

    async def _q_medians(own: AsyncSession) -> dict[str, Any]:
        # Facts are unique on (institution, pure_uuid, cited_w_id) and conds
        # does not join author tables, so no DISTINCT is needed.
        age_sq = select(sid_expr, _F.age_years).where(*conds, sid_cond).subquery()
        stmt = (
            select(
                age_sq.c.sid,
                func.percentile_cont(0.5).within_group(age_sq.c.age_years.asc()),
            )
            .where(age_sq.c.age_years.is_not(None))
            .group_by(age_sq.c.sid)
        )
        return {r[0]: r[1] for r in (await own.execute(stmt)).all()}

    async def _q_years(own: AsyncSession) -> dict[int, int]:
        if can_use_rollup(filters, unit):
            rows = await own.execute(_rollup_year_stmt(institution, filters))
            return {int(year): int(n or 0) for year, n in rows}
        return await _year_totals(own, institution, filters, unit)

    async def _q_series(own: AsyncSession) -> dict[str, dict[int, int]]:
        per: dict[str, dict[int, int]] = defaultdict(dict)
        stmt = _series_year_stmt(institution, filters, unit, sid_expr, None).where(sid_cond)
        for source, year, n, _needs in await own.execute(stmt):
            per[source][int(year)] = int(n or 0)
        return per

    async def _q_deals(own: AsyncSession) -> dict[str, list[Any]]:
        page_issns = [r["journal_issn_l"] for r in page_rows if r.get("journal_issn_l")]
        per: dict[str, list[Any]] = defaultdict(list)
        for row in await _journal_deal_rows(own, institution, filters, drop=None, issns=page_issns):
            per[row[0]].append(row)
        return per

    async def _q_read_deals(own: AsyncSession) -> dict[Any, str | None]:
        return await _read_deal_names_by_sid(own, conds, sid_expr, (sid_cond,))

    (
        jn_map,
        cw_map,
        pub_map,
        breadth_map,
        authors_map,
        medians_map,
        year_totals,
        series,
        deals,
        read_deals,
    ) = await together(
        session,
        [
            lambda own: _q_journals(own),
            lambda own: _q_cw_names(own),
            lambda own: _q_pub_names(own),
            lambda own: _q_breadth(own),
            lambda own: _q_authors(own),
            lambda own: _q_medians(own),
            lambda own: _q_years(own),
            lambda own: _q_series(own),
            lambda own: _q_deals(own),
            lambda own: _q_read_deals(own),
        ],
    )
    years = sorted(year_totals)
    out: list[CitedJournalRow] = []
    for r in page_rows:
        sid = r["source_id"]
        jn_title, jn_issn = jn_map.get(sid, (None, None))
        name = jn_title or cw_map.get(sid) or sid
        pid = r["publisher_id"]
        pname = (pub_map.get(pid) or r["publisher_name"]) if pid is not None else None
        jissn = r["journal_issn_l"]
        deal = _best_deal(deals.get(jissn, [])) if jissn else None
        out.append(
            CitedJournalRow(
                source_id=sid,
                issn_l=jn_issn,
                name=name,
                source_type=r["source_type"],
                publisher_id=pid,
                publisher_name=pname,
                references=r["references"],
                share=r["share"],
                needs_access=r["needs_access"],
                needs_access_share=r["needs_access_share"],
                needs_access_uncovered=r["needs_access_uncovered"],
                needs_access_uncovered_share=r["needs_access_uncovered_share"],
                oa=r["oa"],
                in_deal=r["in_deal"],
                in_deal_share=r["in_deal_share"],
                deal=deal,
                read_deal_name=read_deals.get(sid),
                in_read=r["in_read"],
                in_read_share=r["in_read_share"],
                relative_share=r.get("relative_share"),
                citing_authors=int(authors_map.get(sid) or 0),
                median_age=_as_float(medians_map.get(sid)),
                trend=_trend(years, series.get(sid, {})),
                in_app=jn_issn is not None,
                citing_works=int(breadth_map.get(sid) or 0),
            )
        )
    return out


def _journal_agg_stmt(institution: Institution, filters: CitedFilters, unit: str) -> Any:
    """Full-set per-source aggregates for name/breadth/age sorts and CSV.
    Columns: 0 sid, 1 issn_l, 2 name, 3 source_type, 4 pid, 5 pname,
    6 journal issn, 7 refs, 8 needs, 9 uncovered, 10 in_deal, 11.. OA,
    18 in_read."""
    join_authors = unit == "authors"
    conds = list(conditions(institution, filters))
    sid = func.coalesce(_F.source_id, "none")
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
        unit_count(unit, uncovered_need_condition(filters), author_joined=join_authors),
        unit_count(unit, _F.deal_id.is_not(None), author_joined=join_authors),
        *oa_split_counts(unit, author_joined=join_authors),
        unit_count(unit, _F.read_deal_id.is_not(None), author_joined=join_authors),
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
    """Full-set enrichment for name/breadth/age sorts and CSV export."""
    sid = func.coalesce(_F.source_id, "none").label("sid")
    age_sq = _rows_sq(institution, filters, (sid, _F.pure_uuid, _F.cited_w_id, _F.age_years))
    medians = (
        select(
            age_sq.c.sid,
            func.percentile_cont(0.5).within_group(age_sq.c.age_years.asc()),
        )
        .where(age_sq.c.age_years.is_not(None))
        .group_by(age_sq.c.sid)
    )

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

    async def _q_read_deals(own: AsyncSession) -> dict[Any, str | None]:
        return await _read_deal_names_by_sid(
            own, conditions(institution, filters), func.coalesce(_F.source_id, "none")
        )

    async def _q_total(own: AsyncSession) -> Any:
        return (await own.execute(_totals_stmt(institution, filters, unit))).one()

    async def _q_inst(own: AsyncSession) -> tuple[dict[Any, int], int | None]:
        """Per-source references and the total for the whole institution,
        same filters minus units, for the relative-share column."""
        if not filters.units:
            return {}, None
        inst_filters = replace(filters, units=None)
        rows = await own.execute(_journal_agg_stmt(institution, inst_filters, unit))
        per_source = {row[0]: int(row[7] or 0) for row in rows}
        total = int(
            (await own.execute(_totals_stmt(institution, inst_filters, unit))).one()[0] or 0
        )
        return per_source, total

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
        read_deals,
        totals,
        inst_bundle,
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
            lambda own: _q_read_deals(own),
            lambda own: _q_total(own),
            lambda own: _q_inst(own),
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
        "read_deals": read_deals,
        "total": int(totals[0] or 0),
        "inst_refs": inst_bundle[0],
        "inst_total": inst_bundle[1],
    }


def _journal_rows(bundle: dict[str, Any]) -> list[dict[str, Any]]:
    total = bundle["total"]
    years: list[int] = bundle["years"]
    rows = []
    for row in bundle["agg_rows"]:
        sid = row[0]
        refs = int(row[7] or 0)
        needs = int(row[8] or 0)
        uncovered = int(row[9] or 0)
        in_deal = int(row[10] or 0)
        in_read = int(row[18] or 0)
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
                "needs_access_uncovered": uncovered,
                "needs_access_uncovered_share": _ratio(uncovered, refs),
                "oa": _oa_split(row, 11).model_dump(),
                "in_deal": in_deal,
                "in_deal_share": _ratio(in_deal, refs),
                "deal": deal.model_dump() if deal is not None else None,
                "read_deal_name": bundle["read_deals"].get(sid),
                "in_read": in_read,
                "in_read_share": _ratio(in_read, refs),
                "relative_share": _relative_share(
                    refs, total, bundle["inst_refs"].get(sid), bundle["inst_total"]
                ),
                "citing_authors": int(bundle["authors"].get(sid) or 0),
                "median_age": _as_float(bundle["medians"].get(sid)),
                "trend": _trend(years, bundle["series"].get(sid, {})).model_dump(),
                "in_app": row[1] is not None,
                "citing_works": int(bundle["breadth"].get(sid) or 0),
            }
        )
    return rows


class _CitedJournalsDoc(BaseModel):
    total: int
    rows: list[dict[str, Any]]


async def _journals_bundle(
    session: AsyncSession, institution: Institution, filters: CitedFilters, unit: str
) -> _CitedJournalsDoc:
    epoch = await cache_epoch(session)
    key = ("cited_journals_doc", institution.id, filters, unit, epoch)

    async def _build() -> _CitedJournalsDoc:
        rows = await asyncio.to_thread(
            _journal_rows, await _journal_bundle(session, institution, filters, unit)
        )
        return _CitedJournalsDoc(total=len(rows), rows=rows)

    return await cache_build(FACET_CACHE, key, SNAPSHOT_TTL, _build)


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
    """Paged source aggregates under the selected unit and filters. The
    built page is kept in the SWR cache per (unit, sort, direction,
    offset, limit): the aggregates are shared across visitors, so repeat
    views of the same tab cost a cache read, not ten facts queries."""
    resolved_dir = direction or ("asc" if sort == "name" else "desc")
    epoch = await cache_epoch(session)
    key = (
        "cited_journals_page",
        institution.id,
        filters,
        unit,
        sort,
        resolved_dir,
        offset,
        limit,
        epoch,
    )

    async def _build() -> CitedJournalsResponse:
        if sort in _PAGE_FIRST_SORTS:
            lean = await _lean_journals_bundle(session, institution, filters, unit)
            rows = list(lean.rows)
            _order_journals(rows, sort, direction)
            page_rows = rows[offset : offset + limit]
            page = await _enrich_page_journals(session, institution, filters, unit, page_rows)
            return CitedJournalsResponse(total=len(rows), rows=page)
        bundle = await _journals_bundle(session, institution, filters, unit)
        rows = list(bundle.rows)
        _order_journals(rows, sort, direction)
        page = [CitedJournalRow.model_validate(r) for r in rows[offset : offset + limit]]
        return CitedJournalsResponse(total=bundle.total, rows=page)

    return await cache_build(FACET_CACHE, key, SNAPSHOT_TTL, _build)


def _flat_journal_row(r: dict[str, Any]) -> list[Any]:
    deal = r.get("deal") or {}
    oa = r.get("oa") or {}
    return [
        r["source_id"],
        r["issn_l"],
        r["name"],
        r["source_type"],
        r["publisher_id"],
        r["publisher_name"],
        r["references"],
        r["share"],
        r["needs_access"],
        r["needs_access_share"],
        r["needs_access_uncovered"],
        r["needs_access_uncovered_share"],
        r["in_deal"],
        r["in_deal_share"],
        deal.get("name"),
        deal.get("end_year"),
        r.get("read_deal_name"),
        r["in_read"],
        r["in_read_share"],
        r["citing_works"],
        r["citing_authors"],
        r["median_age"],
        r["in_app"],
        r.get("relative_share"),
        *(oa.get(g, 0) for g in OA_GROUPS),
    ]


async def journals_csv(
    session: AsyncSession,
    institution: Institution,
    filters: CitedFilters,
    *,
    unit: str,
) -> Response:
    """Cached flat CSV export of all filtered cited journals."""
    key, kept = await _export(session, institution, "cited-journals", filters, unit)
    if kept is not None:
        return kept
    bundle = await _journals_bundle(session, institution, filters, unit)
    rows = list(bundle.rows)
    _order_journals(rows, "uncovered", "desc")

    async def _lines() -> AsyncIterator[list[str]]:
        for r in rows:
            yield csv_cells(_flat_journal_row(r))

    return export_keep(
        key,
        csv_response(csv_filename(institution, "cited-journals"), _lines(), _JOURNAL_CSV_FIELDS),
    )
