"""Cited-works dashboards: summary, publisher/journal/work lists, trend,
age profile, publisher drawer, and the CSV exports.

Every number aggregates `cited_reference_facts` rows that pass the
filters, in the selected unit (references/cited/citing/authors), in one
GROUP BY pass in SQL — no per-row Python over the facts table. List and
profile answers live in FACET_CACHE and the drawer in SWR_CACHE, both
keyed on the harvest epoch, so the project step's bump invalidates them.
"""

import asyncio
from collections import defaultdict
from dataclasses import replace
from datetime import date
from typing import Any

from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel
from sqlalchemy import and_, desc, distinct, func, literal, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...config import get_settings
from ...models import (
    NO_PUBLISHER_ID,
    Author,
    AuthorWork,
    CitedReferenceFact,
    CitedWork,
    CitingWorkRef,
    Deal,
    DealInstitution,
    DealJournal,
    Institution,
    OpenalexPublisher,
    Publisher,
    Work,
    WorkIdentity,
    WorkReference,
)
from ...queries import cache_epoch
from ...schemas import (
    CitedAgeBucket,
    CitedAgePublisher,
    CitedAgeResponse,
    CitedAgeStats,
    CitedCoverage,
    CitedDealBrief,
    CitedDealRow,
    CitedDrawerImprint,
    CitedDrawerJournal,
    CitedFacets,
    CitedHeatmap,
    CitedImprint,
    CitedJournalRow,
    CitedJournalsResponse,
    CitedOaShare,
    CitedOaSplit,
    CitedPublisherDetail,
    CitedPublisherRow,
    CitedPublishersResponse,
    CitedSummaryResponse,
    CitedTotals,
    CitedTrendParts,
    CitedTrendResponse,
    CitedTrendSeries,
    CitedUnit,
    CitedWorkRow,
    CitedWorksResponse,
    CitedYearRange,
    FacetCount,
    OaGroups,
)
from ..cache import (
    FACET_CACHE,
    SNAPSHOT_TTL,
    SWR_CACHE,
    cache_fetch,
    cache_put,
    swr_fetch,
    swr_put,
    swr_schedule,
)
from ..concurrency import together
from ..csv_export import csv_cells, csv_response, csv_stream
from ..deal_coverage import dj_scope
from ..export_cache import export_hit, export_keep, export_key
from . import facets as cited_facets
from .common import (
    _F,
    _OA_N,
    _as_float,
    _best_deal,
    _best_deal_weighted,
    _cells,
    _csv_of,
    _cw_name_sq,
    _distinct_facts_count_stmt,
    _imprint_name_expr,
    _imprint_stmts,
    _join_authors,
    _journal_authors_stmt,
    _journal_deal_rows,
    _journal_name_expr,
    _journal_title_sq,
    _oa_split,
    _oa_year_stmt,
    _order_journals,
    _order_publishers,
    _pids_of,
    _pub_tuple,
    _publisher_breadth_stmts,
    _publisher_name_expr,
    _ratio,
    _rows_sq,
    _series_year_stmt,
    _smooth,
    _totals_stmt,
    _trend,
    _work_authors_stmt,
    _year_stmt,
    csv_filename,
)
from .filters import (
    OA_GROUPS,
    CitedFilters,
    author_unit_condition,
    conditions,
    need_condition,
    oa_split_counts,
    unit_count,
)

__all__ = [
    "age",
    "age_csv",
    "journals",
    "journals_csv",
    "publisher_detail",
    "publishers",
    "publishers_csv",
    "summary",
    "trend",
    "trend_csv",
    "works",
    "works_csv",
]

#: Drawer and card caps.
DETAIL_JOURNAL_CAP = 10
DETAIL_FACULTY_CAP = 10
LIST_IMPRINT_CAP = 5
AGE_PUBLISHER_CAP = 25
HEATMAP_FROM_YEAR = 1990
HISTOGRAM_MAX_AGE = 29

FACETS = (
    "pub",
    "imprint",
    "src",
    "stype",
    "wtype",
    "oa",
    "lic",
    "field",
    "deal",
    "lang",
    "ctype",
    "units",
)

#: Lifetime of the summary's coverage block, short so "fetched N of M"
#: advances while the metadata backfill runs.
COVERAGE_TTL = 300


# --- summary ----------------------------------------------------------------


async def _coverage(session: AsyncSession, institution: Institution) -> CitedCoverage:
    """Harvest coverage of the citable population; ignores the filters."""
    from_year = get_settings().cited_works_from_year
    live = [
        Work.institution_id == institution.id,
        Work.retired_at.is_(None),
        Work.year >= from_year,
    ]
    confirmed = [WorkIdentity.source == "openalex", WorkIdentity.status == "confirmed"]

    async def _q_pure(own: AsyncSession) -> int:
        return int(
            await own.scalar(
                select(func.count()).where(Work.institution_id == institution.id, *live)
            )
            or 0
        )

    async def _q_matched(own: AsyncSession) -> int:
        stmt = (
            select(func.count(distinct(WorkIdentity.work_id)))
            .join(
                Work,
                (Work.institution_id == WorkIdentity.institution_id)
                & (Work.pure_uuid == WorkIdentity.work_id),
            )
            .where(WorkIdentity.institution_id == institution.id, *live, *confirmed)
        )
        return int(await own.scalar(stmt) or 0)

    async def _q_with_refs(own: AsyncSession) -> int:
        return int(
            await own.scalar(
                select(func.count(distinct(WorkReference.pure_uuid))).where(
                    WorkReference.institution_id == institution.id
                )
            )
            or 0
        )

    async def _q_ref_status(own: AsyncSession) -> tuple[int, int]:
        row = (
            await own.execute(
                select(
                    func.count().filter(CitingWorkRef.status == "pending"),
                    func.count().filter(CitingWorkRef.status == "failed"),
                ).where(CitingWorkRef.institution_id == institution.id)
            )
        ).one()
        return int(row[0] or 0), int(row[1] or 0)

    async def _q_cited_queue(own: AsyncSession) -> tuple[int, int, Any]:
        row = (
            await own.execute(
                select(
                    func.count(),
                    func.count().filter(CitedWork.status.in_(("ok", "not_found"))),
                    func.max(CitedWork.fetched_at),
                )
            )
        ).one()
        return int(row[0] or 0), int(row[1] or 0), row[2]

    (
        pure,
        matched,
        with_refs,
        (pending, failed),
        (cited_total, cited_fetched, fetched_at),
    ) = await together(
        session,
        [
            lambda own: _q_pure(own),
            lambda own: _q_matched(own),
            lambda own: _q_with_refs(own),
            lambda own: _q_ref_status(own),
            lambda own: _q_cited_queue(own),
        ],
    )
    return CitedCoverage(
        from_year=from_year,
        pure_works=pure,
        matched_works=matched,
        citing_works_with_refs=with_refs,
        refs_pending=pending,
        refs_failed=failed,
        cited_total=cited_total,
        cited_fetched=cited_fetched,
        backfill_complete=cited_total > 0 and cited_fetched == cited_total,
        fetched_at=fetched_at,
    )


async def _citing_authors(
    session: AsyncSession, institution: Institution, filters: CitedFilters
) -> int:
    unit_cond = author_unit_condition(filters)
    ac = and_(
        Author.institution_id == AuthorWork.institution_id,
        Author.pure_uuid == AuthorWork.author_pure_uuid,
        *([Author.confirmed.is_(True)] if institution.require_confirmed_affiliation else []),
        *([unit_cond] if unit_cond is not None else []),
    )
    works = select(_F.pure_uuid).where(*conditions(institution, filters)).offset(0).subquery()
    stmt = (
        select(func.count(distinct(Author.pure_uuid)))
        .select_from(works)
        .join(AuthorWork, AuthorWork.work_pure_uuid == works.c.pure_uuid)
        .join(Author, ac)
    )
    return int(await session.scalar(stmt) or 0)


async def summary(
    session: AsyncSession, institution: Institution, filters: CitedFilters, unit: CitedUnit
) -> CitedSummaryResponse:
    epoch = await cache_epoch(session)
    cov_key = ("cited_coverage", institution.id)
    coverage = await cache_fetch(FACET_CACHE, cov_key, COVERAGE_TTL)
    rest_key = ("cited_summary_rest", institution.id, filters, unit, epoch)
    parts: dict[str, Any] | None = await cache_fetch(FACET_CACHE, rest_key, SNAPSHOT_TTL)
    if coverage is None or parts is None:

        async def _q_totals(own: AsyncSession) -> Any:
            return (await own.execute(_totals_stmt(institution, filters, unit))).one()

        async def _q_counts(own: AsyncSession) -> tuple[int, int]:
            conds = [*conditions(institution, filters)]
            by_work = select(_F.cited_w_id).where(*conds).group_by(_F.cited_w_id).subquery()
            by_pub = (
                select(_F.top_publisher_id)
                .where(*conds, _F.top_publisher_id.is_not(None))
                .group_by(_F.top_publisher_id)
                .subquery()
            )
            row = (
                await own.execute(
                    select(
                        select(func.count()).select_from(by_work).scalar_subquery(),
                        select(func.count()).select_from(by_pub).scalar_subquery(),
                    )
                )
            ).one()
            return int(row[0] or 0), int(row[1] or 0)

        async def _q_years(own: AsyncSession) -> Any:
            return (
                await own.execute(
                    select(func.min(_F.citing_year), func.max(_F.citing_year)).where(
                        _F.institution_id == institution.id
                    )
                )
            ).one()

        if parts is None:
            (
                totals,
                (cited_works, publisher_count),
                years,
                citing_authors,
                *facet_rows,
            ) = await together(
                session,
                [
                    lambda own: _q_totals(own),
                    lambda own: _q_counts(own),
                    lambda own: _q_years(own),
                    lambda own: _citing_authors(own, institution, filters),
                    # Every facet is its own query in the same concurrent
                    # batch: six grouped scans with the author join took
                    # 13 s in a row.
                    *(
                        lambda own, dim=dim: cited_facets.facet_counts(
                            own, institution, filters, dim, unit
                        )
                        for dim in FACETS
                    ),
                ],
            )
            facets = CitedFacets(**dict(zip(FACETS, facet_rows, strict=True)))
            count = int(totals[0] or 0)
            parts = {
                "totals": CitedTotals(
                    unit=unit,
                    count=count,
                    cited_works=cited_works,
                    needs_access=int(totals[1] or 0),
                    needs_access_share=_ratio(totals[1], count),
                    in_deal=int(totals[2] or 0),
                    in_deal_share=_ratio(totals[2], count),
                    oa=_oa_split(totals, 3),
                    citing_authors=citing_authors,
                    publishers=publisher_count,
                ),
                "year_range": CitedYearRange(min=years[0], max=years[1]),
                "facets": facets,
            }
            cache_put(FACET_CACHE, rest_key, parts)
        if coverage is None:
            # Own short TTL, and no epoch in the key: the fetched-N-of-M
            # line must advance while the metadata backfill runs, between
            # project steps.
            coverage = await _coverage(session, institution)
            cache_put(FACET_CACHE, cov_key, coverage)
    return CitedSummaryResponse(coverage=coverage, **parts)


# --- publishers -------------------------------------------------------------


async def _publisher_pieces(
    session: AsyncSession, institution: Institution, filters: CitedFilters, unit: str
) -> dict[str, Any]:
    """Everything one publishers answer needs, in bounded concurrent
    queries. The aggregate row layout: 0 pid, 1 name, 2 refs, 3 citing
    works, 4 cited works, 5 needs, 6 in_deal, 7.. OA. The breadth
    columns (citing authors, faculties) come from their own grouped
    query so the main aggregate skips the multiplying author join."""
    join_authors = unit == "authors"
    conds = conditions(institution, filters)
    oa_cols = oa_split_counts(unit, author_joined=join_authors)
    inner = (
        select(
            _F.top_publisher_id,
            _F.top_publisher_name,
            unit_count(unit, author_joined=join_authors).label("refs"),
            unit_count(unit, need_condition(filters), author_joined=join_authors).label("needs"),
            unit_count(unit, _F.deal_id.is_not(None), author_joined=join_authors).label("in_deal"),
            *[c.label(f"oa{i}") for i, c in enumerate(oa_cols)],
        )
        .where(*conds)
        .select_from(CitedReferenceFact)
    )
    if join_authors:
        inner = _join_authors(inner, institution, outer=True)
    # The aggregate groups on the bare columns; the display name resolves
    # from the publisher table in the outer join. The distinct citing
    # works / cited works counts ride in separate two-level queries, so
    # the scan stays free of the sort a count(distinct ...) forces.
    sq = inner.group_by(_F.top_publisher_id, _F.top_publisher_name).subquery()
    name = func.coalesce(OpenalexPublisher.display_name, sq.c.top_publisher_name)
    agg = select(
        sq.c.top_publisher_id,
        name,
        sq.c.refs,
        sq.c.needs,
        sq.c.in_deal,
        *[sq.c[f"oa{i}"] for i in range(len(oa_cols))],
    ).select_from(sq)
    agg = agg.outerjoin(OpenalexPublisher, OpenalexPublisher.openalex_id == sq.c.top_publisher_id)
    pub_key = func.coalesce(_F.top_publisher_id, "none")
    citing_works_stmt = _distinct_facts_count_stmt(pub_key, _F.pure_uuid, conds)
    cited_works_stmt = _distinct_facts_count_stmt(pub_key, _F.cited_w_id, conds)

    age_sq = _rows_sq(
        institution, filters, (_F.top_publisher_id, _F.pure_uuid, _F.cited_w_id, _F.age_years)
    )
    medians = (
        select(
            age_sq.c.top_publisher_id,
            func.percentile_cont(0.5).within_group(age_sq.c.age_years.asc()),
        )
        .where(age_sq.c.age_years.is_not(None))
        .group_by(age_sq.c.top_publisher_id)
    )

    async def _q_agg(own: AsyncSession) -> list[Any]:
        return list((await own.execute(agg)).all())

    async def _q_breadth(own: AsyncSession, stmt: Any) -> dict[Any, int]:
        return {r[0]: int(r[1] or 0) for r in await own.execute(stmt)}

    authors_stmt, faculties_stmt = _publisher_breadth_stmts(institution, filters)

    async def _q_citing_works(own: AsyncSession) -> dict[Any, int]:
        return {r[0]: int(r[1] or 0) for r in await own.execute(citing_works_stmt)}

    async def _q_cited_works(own: AsyncSession) -> dict[Any, int]:
        return {r[0]: int(r[1] or 0) for r in await own.execute(cited_works_stmt)}

    async def _q_medians(own: AsyncSession) -> dict[Any, Any]:
        return {r[0]: r[1] for r in (await own.execute(medians)).all()}

    async def _q_pub_years(own: AsyncSession) -> dict[Any, dict[int, Any]]:
        per: dict[Any, dict[int, Any]] = defaultdict(dict)
        for pid, year, n, _needs in await own.execute(
            _series_year_stmt(institution, filters, unit, _F.top_publisher_id, None)
        ):
            per[pid][int(year)] = int(n or 0)
        return per

    async def _q_year_totals(own: AsyncSession) -> dict[int, Any]:
        rows = await own.execute(_year_stmt(institution, filters, unit, needs=True))
        return {int(year): int(count or 0) for year, count, _needs in rows}

    async def _q_imprints(own: AsyncSession) -> dict[Any, list[Any]]:
        per: dict[Any, list[Any]] = defaultdict(list)
        # Two statements: the cited_works join rides only in the
        # unknown-publisher one, whose rows cannot collide with the
        # others (the top publisher id differs).
        for stmt in _imprint_stmts(institution, filters, unit):
            for row in await own.execute(stmt):
                per[row[0]].append(row)
        return per

    async def _q_total(own: AsyncSession) -> Any:
        return (await own.execute(_totals_stmt(institution, filters, unit))).one()

    (
        agg_rows,
        authors_map,
        faculties_map,
        citing_works_map,
        cited_works_map,
        medians_map,
        pub_years,
        year_totals,
        imprints_by_pid,
        deals_by_pid,
        totals,
    ) = await together(
        session,
        [
            lambda own: _q_agg(own),
            lambda own: _q_breadth(own, authors_stmt),
            lambda own: _q_breadth(own, faculties_stmt),
            lambda own: _q_citing_works(own),
            lambda own: _q_cited_works(own),
            lambda own: _q_medians(own),
            lambda own: _q_pub_years(own),
            lambda own: _q_year_totals(own),
            lambda own: _q_imprints(own),
            lambda own: _deals_with_pids(own, institution, filters, unit),
            lambda own: _q_total(own),
        ],
    )
    return {
        "agg_rows": agg_rows,
        "authors": authors_map,
        "faculties": faculties_map,
        "medians": medians_map,
        "pub_years": pub_years,
        "years": sorted(year_totals),
        "year_totals": year_totals,
        "imprints": imprints_by_pid,
        "deals": deals_by_pid,
        "citing_works": citing_works_map,
        "cited_works": cited_works_map,
        "total": int(totals[0] or 0),
    }


async def _deals_with_pids(
    session: AsyncSession,
    institution: Institution,
    filters: CitedFilters,
    unit: str = "references",
) -> dict[Any, list[Any]]:
    """Deal rows keyed by the top publisher of the journal's facts, with
    how many of the publisher's references each deal covers, via a
    (publisher, issn) count subquery. Row layout: 0 pid, 1 deal id,
    2 name, 3 consortium, 4 status, 5 start_year, 6 end_year, 7 refs."""
    join_authors = unit == "authors"
    pair_sq = (
        select(
            _F.top_publisher_id,
            _F.journal_issn_l,
            unit_count(unit, author_joined=join_authors).label("n"),
        )
        .where(*conditions(institution, filters), _F.journal_issn_l.is_not(None))
        .group_by(_F.top_publisher_id, _F.journal_issn_l)
    )
    if join_authors:
        pair_sq = _join_authors(pair_sq, institution, outer=True)
    pair_sq = pair_sq.subquery()
    stmt = (
        select(
            pair_sq.c.top_publisher_id,
            Deal.id,
            Publisher.name,
            Deal.consortium,
            Deal.status,
            Deal.start_year,
            Deal.end_year,
            func.sum(pair_sq.c.n),
        )
        .select_from(pair_sq)
        .join(DealJournal, DealJournal.issn_l == pair_sq.c.journal_issn_l)
        .join(Deal, Deal.id == DealJournal.deal_id)
        .join(DealInstitution, DealInstitution.deal_id == Deal.id)
        .outerjoin(Publisher, Publisher.id == Deal.publisher_id)
        .where(
            Deal.status == "current",
            DealJournal.excluded.is_(False),
            DealInstitution.institution_id == institution.id,
            dj_scope(institution.id),
        )
        .group_by(
            pair_sq.c.top_publisher_id,
            Deal.id,
            Publisher.name,
            Deal.consortium,
            Deal.status,
            Deal.start_year,
            Deal.end_year,
        )
    )
    per: dict[Any, list[Any]] = defaultdict(list)
    for row in (await session.execute(stmt)).all():
        per[row[0]].append(row)
    return per


def _growth(
    per_year: dict[int, Any], years: list[int], year_totals: dict[int, Any]
) -> float | None:
    """Share of the row in the last two citing years minus its share in
    the first two; None with fewer than three citing years."""
    if len(years) < 3:
        return None
    first, last = years[:2], years[-2:]
    first_total = sum(year_totals.get(y, 0) for y in first)
    last_total = sum(year_totals.get(y, 0) for y in last)
    first_own = sum(int(per_year.get(y) or 0) for y in first)
    last_own = sum(int(per_year.get(y) or 0) for y in last)
    return _ratio(last_own, last_total) - _ratio(first_own, first_total)


def _publisher_rows(pieces: dict[str, Any]) -> list[CitedPublisherRow]:
    total = pieces["total"]
    years: list[int] = pieces["years"]
    citing_works_map: dict[Any, int] = pieces["citing_works"]
    cited_works_map: dict[Any, int] = pieces["cited_works"]
    rows = []
    for row in pieces["agg_rows"]:
        pid = row[0]
        refs = int(row[2] or 0)
        per_year = pieces["pub_years"].get(pid, {})
        imprint_rows = sorted(
            pieces["imprints"].get(pid, []),
            key=lambda r: int(r[3] or 0),
            reverse=True,
        )[:LIST_IMPRINT_CAP]
        key = pid if pid is not None else "none"
        breadth = (
            pieces["authors"].get(pid),
            pieces["faculties"].get(pid),
        )
        rows.append(
            CitedPublisherRow(
                publisher_id=pid,
                publisher_name=row[1] if pid is not None else None,
                references=refs,
                share=_ratio(refs, total),
                citing_works=int(citing_works_map.get(key, 0)),
                cited_works=int(cited_works_map.get(key, 0)),
                needs_access=int(row[3] or 0),
                needs_access_share=_ratio(row[3], refs),
                oa=_oa_split(row, 5),
                in_deal=int(row[4] or 0),
                in_deal_share=_ratio(row[4], refs),
                deal=None
                if pid == NO_PUBLISHER_ID
                else _best_deal_weighted(pieces["deals"].get(pid, [])),
                citing_authors=int(breadth[0] or 0),
                faculties=int(breadth[1] or 0),
                median_age=_as_float(pieces["medians"].get(pid)),
                trend=_trend(years, per_year),
                growth=_growth(per_year, years, pieces["year_totals"]),
                imprints=[
                    CitedImprint(
                        id=imp[1],
                        name=imp[2] if imp[1] is not None else None,
                        references=int(imp[3] or 0),
                        needs_access=int(imp[4] or 0),
                        oa=_oa_split(imp, 5),
                    )
                    for imp in imprint_rows
                ],
            )
        )
    return rows


async def _publishers_bundle(
    session: AsyncSession, institution: Institution, filters: CitedFilters, unit: str
) -> CitedPublishersResponse:
    """The full publisher list, cached once; both the JSON endpoint and
    the CSV sort and slice copies of its rows."""
    epoch = await cache_epoch(session)
    key = ("cited_publishers", institution.id, filters, unit, epoch)
    hit = await cache_fetch(FACET_CACHE, key, SNAPSHOT_TTL)
    if hit is None:
        rows = _publisher_rows(await _publisher_pieces(session, institution, filters, unit))
        _order_publishers(rows, "needs", "desc")
        hit = CitedPublishersResponse(total=len(rows), rows=rows)
        cache_put(FACET_CACHE, key, hit)
    return hit


async def publishers(
    session: AsyncSession,
    institution: Institution,
    filters: CitedFilters,
    *,
    sort: str,
    direction: str | None,
    offset: int,
    limit: int,
    unit: str,
) -> CitedPublishersResponse:
    bundle = await _publishers_bundle(session, institution, filters, unit)
    rows = list(bundle.rows)
    _order_publishers(rows, sort, direction)
    return CitedPublishersResponse(total=bundle.total, rows=rows[offset : offset + limit])


async def publishers_csv(
    session: AsyncSession, institution: Institution, filters: CitedFilters, *, unit: str
) -> Response:
    key, kept = await _export(session, institution, "cited-publishers", filters, unit)
    if kept is not None:
        return kept
    bundle = await _publishers_bundle(session, institution, filters, unit)
    rows = list(bundle.rows)
    _order_publishers(rows, "needs", "desc")
    return export_keep(key, _csv_of(rows, CitedPublisherRow, institution, "cited-publishers"))


# --- publisher drawer -------------------------------------------------------


def _detail_factory(iid: int, scoped: CitedFilters, p_id: str, unit: str) -> Any:
    async def _factory() -> Any:
        from sqlalchemy.ext.asyncio import async_sessionmaker

        from ...db import get_engine

        async with async_sessionmaker(get_engine(), expire_on_commit=False)() as session:
            inst = await session.get(Institution, iid)
            if inst is None:
                return await cache_epoch(session), None
            return await _build_detail(session, inst, scoped, p_id, unit)

    return _factory


async def publisher_detail(
    session: AsyncSession, institution: Institution, filters: CitedFilters, p_id: str, unit: str
) -> CitedPublisherDetail | None:
    scoped = replace(filters, pubs=_pub_tuple(p_id))
    swr_key = ("cited_publisher", institution.id, scoped, unit)
    epoch = await cache_epoch(session)
    fresh, bundle = await swr_fetch(SWR_CACHE, swr_key, epoch)
    if fresh:
        return bundle
    if bundle is not None:
        swr_schedule(SWR_CACHE, swr_key, _detail_factory(institution.id, scoped, p_id, unit))
        return bundle
    epoch, built = await _build_detail(session, institution, scoped, p_id, unit)
    swr_put(SWR_CACHE, swr_key, epoch, built)
    return built


def _drawer_bucket_expr() -> tuple[Any, Any]:
    """Drawer histogram bucket over age_years: label 0-4, 5-9, ..., 25-29
    and the bucket's max age; negative ages stay out of the buckets."""
    base = func.floor(_F.age_years / 5) * 5
    return func.concat(base, "-", base + 4), base + 4


async def _build_detail(
    session: AsyncSession,
    institution: Institution,
    scoped: CitedFilters,
    p_id: str,
    unit: str,
) -> tuple[Any, CitedPublisherDetail | None]:
    """The drawer bundle; None when the publisher has no filtered rows
    (the router answers 404)."""
    conds = conditions(institution, scoped)
    exists = await session.scalar(select(_F.cited_w_id).where(*conds).limit(1))
    if exists is None:
        return await cache_epoch(session), None

    join_authors = unit == "authors"
    header = select(
        unit_count(unit, author_joined=join_authors),
        unit_count(unit, need_condition(scoped), author_joined=join_authors),
        unit_count(unit, _F.deal_id.is_not(None), author_joined=join_authors),
        *oa_split_counts(unit, author_joined=join_authors),
    ).where(*conds)
    if join_authors:
        header = _join_authors(header, institution)

    trend_stmt = _oa_year_stmt(institution, scoped, unit)
    # Narrow joins only: cited_works columns shrink to (w_id,
    # source_name) and journals come in per distinct source id, so the
    # statements hash small subqueries instead of the base tables.
    cw = _cw_name_sq()
    jn = _journal_title_sq(list(conds))
    iname = _imprint_name_expr(cw.c.source_name)
    imprint_stmt = select(
        _F.host_org_id,
        iname,
        unit_count(unit, author_joined=join_authors),
        unit_count(unit, need_condition(scoped), author_joined=join_authors),
        *oa_split_counts(unit, author_joined=join_authors),
    ).where(*conds)
    imprint_stmt = imprint_stmt.outerjoin(
        OpenalexPublisher, OpenalexPublisher.openalex_id == _F.host_org_id
    )
    # The imprint label needs the cited work's source display name for
    # the no-publisher bundle (a 1:1 join, so no row multiplication).
    imprint_stmt = imprint_stmt.outerjoin(cw, cw.c.w_id == _F.cited_w_id)
    if join_authors:
        imprint_stmt = _join_authors(imprint_stmt, institution, scoped)
    imprint_stmt = imprint_stmt.group_by(_F.host_org_id, iname)

    # Journals without an OpenAlex source id group under "none", as in
    # the journals table; the drawer row type needs a string.
    sid = func.coalesce(_F.source_id, "none")
    journal_stmt = select(
        sid,
        _journal_name_expr(jn.c.title, cw.c.source_name),
        jn.c.issn_l,
        _F.journal_issn_l,
        unit_count(unit, author_joined=join_authors),
        unit_count(unit, need_condition(scoped), author_joined=join_authors),
        *oa_split_counts(unit, author_joined=join_authors),
    ).where(*conds)
    journal_stmt = journal_stmt.outerjoin(jn, jn.c.openalex_id == _F.source_id)
    journal_stmt = journal_stmt.outerjoin(cw, cw.c.w_id == _F.cited_w_id)
    if join_authors:
        journal_stmt = _join_authors(journal_stmt, institution, scoped)
    jname = _journal_name_expr(jn.c.title, cw.c.source_name)
    journal_stmt = journal_stmt.group_by(
        sid,
        jname,
        jn.c.issn_l,
        _F.journal_issn_l,
    )

    # Imprint cards need their journals per host organization; one source
    # can sit under two imprints, so this groups by (imprint, source).
    imprint_journal_stmt = select(
        _F.host_org_id,
        sid,
        _journal_name_expr(jn.c.title, cw.c.source_name),
        jn.c.issn_l,
        _F.journal_issn_l,
        unit_count(unit, author_joined=join_authors),
        unit_count(unit, need_condition(scoped), author_joined=join_authors),
        *oa_split_counts(unit, author_joined=join_authors),
    ).where(*conds)
    imprint_journal_stmt = imprint_journal_stmt.outerjoin(jn, jn.c.openalex_id == _F.source_id)
    imprint_journal_stmt = imprint_journal_stmt.outerjoin(cw, cw.c.w_id == _F.cited_w_id)
    if join_authors:
        imprint_journal_stmt = _join_authors(imprint_journal_stmt, institution, scoped)
    ijname = _journal_name_expr(jn.c.title, cw.c.source_name)
    imprint_journal_stmt = imprint_journal_stmt.group_by(
        _F.host_org_id,
        sid,
        ijname,
        jn.c.issn_l,
        _F.journal_issn_l,
    )

    bucket_label, bucket_max = _drawer_bucket_expr()
    histogram_stmt = select(
        bucket_max,
        *oa_split_counts(unit, author_joined=join_authors),
    ).where(*conds, _F.age_years >= 0)
    if join_authors:
        histogram_stmt = _join_authors(histogram_stmt, institution)
    histogram_stmt = histogram_stmt.group_by(bucket_label, bucket_max)

    async def _q_header(own: AsyncSession) -> Any:
        return (await own.execute(header)).one()

    async def _q_share(own: AsyncSession) -> Any:
        return (await own.execute(_totals_stmt(institution, scoped, unit, drop="pub"))).one()

    async def _q_trend(own: AsyncSession) -> tuple[list[int], dict[OaGroups, list[int]]]:
        years: list[int] = []
        parts: dict[OaGroups, list[int]] = {g: [] for g in OA_GROUPS}
        for row in await own.execute(trend_stmt):
            years.append(int(row[0]))
            for gi in range(_OA_N):
                parts[OA_GROUPS[gi]].append(int(row[1 + gi] or 0))
        return years, parts

    async def _q_imprints(own: AsyncSession) -> list[Any]:
        return list((await own.execute(imprint_stmt)).all())

    async def _q_journals(own: AsyncSession) -> tuple[list[Any], list[Any]]:
        return (
            list((await own.execute(journal_stmt)).all()),
            list((await own.execute(imprint_journal_stmt)).all()),
        )

    async def _q_histogram(own: AsyncSession) -> dict[int, Any]:
        return {int(r[0]): r for r in await own.execute(histogram_stmt)}

    async def _q_deals(own: AsyncSession) -> list[Any]:
        return await _journal_deal_rows(own, institution, scoped, drop=None)

    async def _q_faculties(own: AsyncSession) -> list[FacetCount]:
        return await cited_facets.facet_counts(own, institution, scoped, "units", unit)

    (
        header_row,
        share_row,
        (years, parts),
        imprint_rows,
        (journal_rows, imprint_journal_rows),
        hist_map,
        deal_rows,
        faculties,
    ) = await together(
        session,
        [
            lambda own: _q_header(own),
            lambda own: _q_share(own),
            lambda own: _q_trend(own),
            lambda own: _q_imprints(own),
            lambda own: _q_journals(own),
            lambda own: _q_histogram(own),
            lambda own: _q_deals(own),
            lambda own: _q_faculties(own),
        ],
    )

    refs = int(header_row[0] or 0)
    total = int(share_row[0] or 0)
    pub_name = None
    if p_id not in ("none", NO_PUBLISHER_ID):
        pub_name = await session.scalar(
            select(_publisher_name_expr())
            .select_from(CitedReferenceFact)
            .outerjoin(OpenalexPublisher, OpenalexPublisher.openalex_id == _F.top_publisher_id)
            .where(*conds)
            .limit(1)
        )

    deals_by_issn: dict[str, list[Any]] = defaultdict(list)
    for row in deal_rows:
        deals_by_issn[row[0]].append(row)

    def journal_deal(j_issn: str | None) -> CitedDealBrief | None:
        return _best_deal(deals_by_issn.get(j_issn, [])) if j_issn else None

    def _source_journal(row: Any) -> CitedDrawerJournal:
        # journal_stmt layout: 0 sid, 1 name, 2 issn_l, 3 j_issn,
        # 4 refs, 5 needs, 6.. OA.
        return CitedDrawerJournal(
            source_id=row[0],
            issn_l=row[2],
            name=row[1],
            references=int(row[4] or 0),
            needs_access=int(row[5] or 0),
            oa=_oa_split(row, 6),
            deal=journal_deal(row[3]),
        )

    def drawer_journal(row: Any) -> CitedDrawerJournal:
        # imprint_journal_stmt layout: 0 host, 1 sid, 2 name, 3 issn_l,
        # 4 j_issn, 5 refs, 6 needs, 7.. OA.
        return CitedDrawerJournal(
            source_id=row[1],
            issn_l=row[3],
            name=row[2],
            references=int(row[5] or 0),
            needs_access=int(row[6] or 0),
            oa=_oa_split(row, 7),
            deal=journal_deal(row[4]),
        )

    journals_by_imprint: dict[Any, list[Any]] = defaultdict(list)
    journals_by_source: dict[str, list[Any]] = {}
    for row in imprint_journal_rows:
        journals_by_imprint[row[0]].append(row)
    for row in journal_rows:
        journals_by_source.setdefault(row[0], row)

    def _journal_order(j: CitedDrawerJournal) -> tuple[int, int]:
        return (j.needs_access, j.references)

    imprint_models = []
    for row in sorted(imprint_rows, key=lambda r: int(r[3] or 0), reverse=True):
        host = row[0]
        inner = sorted(
            (drawer_journal(r) for r in journals_by_imprint.get(host, [])),
            key=_journal_order,
            reverse=True,
        )[:DETAIL_JOURNAL_CAP]
        imprint_models.append(
            CitedDrawerImprint(
                id=host,
                name=row[1] if host is not None else None,
                references=int(row[2] or 0),
                needs_access=int(row[3] or 0),
                oa=_oa_split(row, 4),
                journals=inner,
            )
        )

    top_journals = sorted(
        (_source_journal(first) for first in journals_by_source.values()),
        key=_journal_order,
        reverse=True,
    )[:DETAIL_JOURNAL_CAP]

    histogram = []
    for base in (0, 5, 10, 15, 20, 25):
        row = hist_map.get(base + 4)
        histogram.append(
            CitedAgeBucket(
                label=f"{base}-{base + 4}",
                max_age=base + 4,
                oa=_oa_split(row, 1) if row is not None else CitedOaSplit(),
            )
        )
    over = CitedOaSplit()
    for max_age, row in hist_map.items():
        if max_age >= 30 + 4:  # buckets covering age 30 and up
            for gi, group in enumerate(OA_GROUPS):
                setattr(over, group, getattr(over, group) + int(row[1 + gi] or 0))
    histogram.append(CitedAgeBucket(label="30+", max_age=None, oa=over))

    deal_counts: dict[int, CitedDealRow] = {}
    for row in deal_rows:
        deal_id = int(row[1])
        current = deal_counts.get(deal_id)
        if current is None:
            deal_counts[deal_id] = CitedDealRow(
                id=deal_id,
                name=row[2],
                consortium=row[3],
                status=row[4],
                start_year=row[5],
                end_year=row[6],
                journals=1,
            )
        else:
            current.journals += 1

    detail = CitedPublisherDetail(
        publisher_id=_pub_tuple(p_id)[0],
        publisher_name=pub_name,
        references=refs,
        share=_ratio(refs, total),
        oa=_oa_split(header_row, 3),
        needs_access=int(header_row[1] or 0),
        in_deal=int(header_row[2] or 0),
        in_deal_share=_ratio(header_row[2], refs),
        trend=CitedTrendParts(years=years, parts=parts),
        imprints=imprint_models,
        journals=top_journals,
        age_histogram=histogram,
        faculties=faculties[:DETAIL_FACULTY_CAP],
        deals=sorted(
            deal_counts.values(),
            key=lambda d: (d.end_year is not None, d.end_year or 0),
            reverse=True,
        ),
    )
    return await cache_epoch(session), detail


# --- trend ------------------------------------------------------------------


async def _year_totals(
    session: AsyncSession, institution: Institution, filters: CitedFilters, unit: str
) -> dict[int, int]:
    rows = await session.execute(_year_stmt(institution, filters, unit))
    return {int(year): int(n or 0) for year, n in rows}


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
    """The largest publishers by the references measure in the filtered
    set; the unknown-publisher row never heads a series."""
    stmt = select(
        _F.top_publisher_id,
        func.count().label("n"),
    ).where(*conditions(institution, filters), _F.top_publisher_id.is_not(None))
    stmt = stmt.group_by(_F.top_publisher_id).order_by(desc("n"), _F.top_publisher_id).limit(limit)
    return [row[0] for row in (await session.execute(stmt)).all() if row[0] is not None]


async def _series_counts(
    session: AsyncSession,
    institution: Institution,
    filters: CitedFilters,
    unit: str,
    pids: list[str],
) -> dict[Any, dict[int, tuple[int, int]]]:
    per: dict[Any, dict[int, tuple[int, int]]] = defaultdict(dict)
    rows = await session.execute(
        _series_year_stmt(institution, filters, unit, _F.top_publisher_id, pids)
    )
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
    for row in await session.execute(_oa_year_stmt(institution, scoped, unit)):
        years.append(int(row[0]))
        for gi in range(_OA_N):
            parts[OA_GROUPS[gi]].append(int(row[1 + gi] or 0))
    return CitedTrendParts(years=years, parts=parts)


async def _publisher_names(
    session: AsyncSession, institution: Institution, filters: CitedFilters, pids: list[str]
) -> dict[str, str | None]:
    stmt = (
        select(_F.top_publisher_id, _publisher_name_expr())
        .outerjoin(OpenalexPublisher, OpenalexPublisher.openalex_id == _F.top_publisher_id)
        .where(*conditions(institution, filters), _F.top_publisher_id.in_(pids))
        .group_by(_F.top_publisher_id, _publisher_name_expr())
    )
    return {row[0]: row[1] for row in await session.execute(stmt)}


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
    hit = await cache_fetch(FACET_CACHE, key, SNAPSHOT_TTL)
    if hit is not None:
        return hit

    if series.startswith("top:"):
        selected = await _top_publisher_ids(
            session, institution, filters, unit, max(1, int(series[4:]))
        )
    else:
        selected = _pids_of(series)

    # One year-totals scan feeds the measure values and the OA shares.
    year_totals = await _year_totals(session, institution, filters, unit)
    names, per1000, (oa_years, oa_parts) = await together(
        session,
        [
            lambda own: _publisher_names(own, institution, filters, selected),
            lambda own: _per1000_denominators(own, institution, filters),
            lambda own: _oa_share(own, institution, filters, unit, year_totals),
        ],
    )
    series_map = await _series_counts(session, institution, filters, unit, selected)
    other_map = await _other_counts(session, institution, filters, unit, selected) if other else {}
    split_parts = await _split_parts(session, institution, filters, unit, split) if split else None

    years = sorted(year_totals)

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
        CitedTrendSeries(id=pid, name=names.get(pid), values=values_for(series_map.get(pid, {})))
        for pid in selected
    ]
    built_response = CitedTrendResponse(
        years=years,
        series=built,
        oa_share=CitedOaShare(years=oa_years, parts=oa_parts),
        other=CitedTrendSeries(id="other", values=values_for(other_map)) if other else None,
        split=split_parts,
    )
    cache_put(FACET_CACHE, key, built_response)
    return built_response


async def _oa_share(
    session: AsyncSession,
    institution: Institution,
    filters: CitedFilters,
    unit: str,
    totals: dict[int, int],
) -> tuple[list[int], dict[str, list[float]]]:
    """Every OA group's share of the filtered rows per year, reusing the
    trend's year totals instead of repeating that scan."""
    years = sorted(totals)
    counts: dict[int, dict[str, int]] = defaultdict(dict)
    for row in await session.execute(_oa_year_stmt(institution, filters, unit)):
        year = int(row[0])
        counts[year] = {g: int(row[1 + gi] or 0) for gi, g in enumerate(OA_GROUPS)}
    parts = {
        g: [_ratio(counts.get(y, {}).get(g, 0), totals.get(y, 0)) for y in years] for g in OA_GROUPS
    }
    return years, parts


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
    rows: list[list[Any]] = [[s.id, s.name, s.values] for s in data.series]
    if data.other is not None:
        rows.append(["other", None, data.other.values])
    if data.split is not None:
        rows.extend([f"split:{g}", None, values] for g, values in data.split.parts.items())
    return export_keep(key, _raw_csv(institution, "cited-trend", ["id", "name", "values"], rows))


# --- age --------------------------------------------------------------------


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
            unit, and_(age <= threshold, _F.oa_status == "closed"), author_joined=join_authors
        ),
        unit_count(unit, age <= threshold, author_joined=join_authors),
    ).where(*conditions(institution, filters))
    if join_authors:
        stmt = _join_authors(stmt, institution)
    return stmt


def _age_histogram_stmt(institution: Institution, filters: CitedFilters, unit: str) -> Any:
    """Per-age OA splits for ages 0 and up: (age, count per group...)."""
    join_authors = unit == "authors"
    stmt = select(_F.age_years, *oa_split_counts(unit, author_joined=join_authors)).where(
        *conditions(institution, filters), _F.age_years >= 0
    )
    if join_authors:
        stmt = _join_authors(stmt, institution)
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
        cells = _join_authors(cells, institution)
        earlier = _join_authors(earlier, institution)
    return (
        cells.group_by(_F.citing_year, _F.publication_year),
        earlier.group_by(_F.citing_year),
    )


def _age_publisher_stmt(institution: Institution, filters: CitedFilters, threshold: int) -> Any:
    """Top publishers by references with their age profile, over unique
    rows (row lens, independent of the unit). Columns: 0 pid, 1 n,
    2 median, 3 p25, 4 p75, 5 older, 6 window_closed, 7 window."""
    sq = _rows_sq(
        institution,
        filters,
        (_F.top_publisher_id, _F.pure_uuid, _F.cited_w_id, _F.age_years, _F.oa_status),
    )
    age = sq.c.age_years
    stmt = select(
        sq.c.top_publisher_id,
        func.count().label("n"),
        func.percentile_cont(0.5).within_group(age.asc()),
        func.percentile_cont(0.25).within_group(age.asc()),
        func.percentile_cont(0.75).within_group(age.asc()),
        func.count().filter(age > threshold),
        func.count().filter(and_(age <= threshold, sq.c.oa_status == "closed")),
        func.count().filter(age <= threshold),
    ).where(sq.c.top_publisher_id.is_not(None))
    return stmt.group_by(sq.c.top_publisher_id).order_by(desc("n")).limit(AGE_PUBLISHER_CAP)


async def age(
    session: AsyncSession,
    institution: Institution,
    filters: CitedFilters,
    *,
    threshold: int,
    unit: str,
) -> CitedAgeResponse:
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
        return list((await own.execute(_age_publisher_stmt(institution, filters, threshold))).all())

    (
        pct,
        shares,
        hist_map,
        cells_map,
        earlier_map,
        card_rows,
    ) = await together(
        session,
        [
            lambda own: _q_percentiles(own),
            lambda own: _q_shares(own),
            lambda own: _q_histogram(own),
            lambda own: _q_cells(own),
            lambda own: _q_earlier(own),
            lambda own: _q_card(own),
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
        n = int(row[1] or 0)
        window = int(row[7] or 0)
        card.append(
            CitedAgePublisher(
                publisher_id=row[0],
                publisher_name=names.get(row[0]),
                references=n,
                median=_as_float(row[2]),
                p25=_as_float(row[3]),
                p75=_as_float(row[4]),
                older_share=_ratio(row[5], n),
                window_closed_share=_ratio(row[6], window),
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


# --- journals ---------------------------------------------------------------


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
    key, kept = await _export(session, institution, "cited-journals", filters, unit)
    if kept is not None:
        return kept
    bundle = await _journals_bundle(session, institution, filters, unit)
    rows = list(bundle.rows)
    _order_journals(rows, "needs", "desc")
    return export_keep(key, _csv_of(rows, CitedJournalRow, institution, "cited-journals"))


# --- works ------------------------------------------------------------------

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
    (probing 760k PKs on the live facts) only happens when the sort key
    lives on cited_works."""
    join_authors = unit == "authors"
    conds = list(conditions(institution, filters))
    if unit in ("references", "citing") and not join_authors:
        # One scan in two grouped levels: (cited work, citing work)
        # first, then the per-work rollup. No author join runs here, so
        # refs is a plain row count per work (the facts are unique on
        # (citing work, cited work)) and citing works is the number of
        # distinct citing works — the same scan answers both, where the
        # previous shape scanned the facts twice and count(DISTINCT)
        # sorted the whole result.
        l1 = (
            select(
                _F.cited_w_id,
                _F.pure_uuid,
                func.bool_or(_F.cited_is_own).label("is_own"),
                func.count().label("n"),
            )
            .select_from(CitedReferenceFact)
            .where(*conds)
            .group_by(_F.cited_w_id, _F.pure_uuid)
        )
        if filters.fetched:
            l1 = l1.join(CitedWork, CitedWork.w_id == _F.cited_w_id).where(CitedWork.status == "ok")
        l2 = l1.subquery()
        agg = (
            select(
                l2.c.cited_w_id,
                func.count().label("citing_works"),
                func.sum(l2.c.n).label("refs"),
                func.bool_or(l2.c.is_own).label("is_own"),
            )
            .group_by(l2.c.cited_w_id)
            .subquery()
        )
        stmt = select(agg.c.cited_w_id, agg.c.citing_works, agg.c.is_own, agg.c.refs).select_from(
            agg
        )
        if sort in ("year", "cited_by"):
            stmt = stmt.join(CitedWork, CitedWork.w_id == agg.c.cited_w_id).add_columns(
                CitedWork.publication_year, CitedWork.cited_by_count
            )
        else:
            stmt = stmt.add_columns(literal(None).label("publication_year"), literal(None))
        return stmt
    agg_inner = (
        select(
            _F.cited_w_id,
            func.bool_or(_F.cited_is_own).label("is_own"),
            unit_count(unit, author_joined=join_authors).label("refs"),
        )
        .select_from(CitedReferenceFact)
        .where(*conds)
    )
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
    if sort in ("year", "cited_by"):
        stmt = stmt.join(CitedWork, CitedWork.w_id == sq.c.cited_w_id).add_columns(
            CitedWork.publication_year, CitedWork.cited_by_count
        )
    else:
        stmt = stmt.add_columns(literal(None).label("publication_year"), literal(None))
    return stmt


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
    return (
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


def _work_total_stmt(institution: Institution, filters: CitedFilters) -> Any:
    """Distinct cited works behind the works list; the cited_works join
    only serves the `fetched` filter."""
    stmt = select(func.count(distinct(_F.cited_w_id))).where(*conditions(institution, filters))
    if filters.fetched:
        stmt = stmt.join(CitedWork, CitedWork.w_id == _F.cited_w_id).where(CitedWork.status == "ok")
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
