"""Cited-works publisher list, CSV export, and publisher detail drawer."""

from collections import defaultdict
from dataclasses import replace
from typing import Any

from fastapi.responses import Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...models import (
    NO_PUBLISHER_ID,
    CitedReferenceFact,
    Deal,
    DealInstitution,
    DealJournal,
    Institution,
    OpenalexPublisher,
    Publisher,
)
from ...queries import cache_epoch
from ...schemas import (
    CitedAgeBucket,
    CitedDealBrief,
    CitedDealRow,
    CitedDrawerImprint,
    CitedDrawerJournal,
    CitedImprint,
    CitedOaSplit,
    CitedPublisherDetail,
    CitedPublisherRow,
    CitedPublishersResponse,
    CitedTrendParts,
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
from ..deal_coverage import dj_scope
from ..export_cache import export_keep
from . import facets as cited_facets
from .common import (
    _F,
    _OA_N,
    _as_float,
    _best_deal,
    _best_deal_weighted,
    _csv_of,
    _cw_name_sq,
    _distinct_facts_count_stmt,
    _export,
    _imprint_name_expr,
    _imprint_stmts,
    _join_authors,
    _journal_deal_rows,
    _journal_name_expr,
    _journal_title_sq,
    _oa_split,
    _oa_year_stmt,
    _order_publishers,
    _pub_tuple,
    _publisher_breadth_stmts,
    _publisher_name_expr,
    _ratio,
    _rows_sq,
    _series_year_stmt,
    _totals_stmt,
    _trend,
    _year_stmt,
)
from .filters import (
    OA_GROUPS,
    CitedFilters,
    conditions,
    need_condition,
    oa_split_counts,
    unit_count,
)

#: Drawer and card caps.
DETAIL_JOURNAL_CAP = 10
DETAIL_FACULTY_CAP = 10
LIST_IMPRINT_CAP = 5


async def _publisher_pieces(
    session: AsyncSession, institution: Institution, filters: CitedFilters, unit: str
) -> dict[str, Any]:
    """Everything one publishers answer needs, in bounded concurrent
    queries. The aggregate row layout: 0 pid, 1 name, 2 refs, 3 needs,
    4 in_deal, 5.. OA. The breadth columns (citing authors, faculties)
    come from their own grouped query so the main aggregate skips the
    multiplying author join."""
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
        inner = _join_authors(inner, institution, filters, outer=True)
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
    cited_works_stmt = _distinct_facts_count_stmt(
        pub_key, func.coalesce(_F.resolved_w_id, _F.cited_w_id), conds
    )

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
        pair_sq = _join_authors(pair_sq, institution, filters, outer=True)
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
    """Paged publisher aggregates under the selected unit and filters."""
    bundle = await _publishers_bundle(session, institution, filters, unit)
    rows = list(bundle.rows)
    _order_publishers(rows, sort, direction)
    return CitedPublishersResponse(total=bundle.total, rows=rows[offset : offset + limit])


async def publishers_csv(
    session: AsyncSession, institution: Institution, filters: CitedFilters, *, unit: str
) -> Response:
    """Cached CSV export of all filtered cited publishers."""
    key, kept = await _export(session, institution, "cited-publishers", filters, unit)
    if kept is not None:
        return kept
    bundle = await _publishers_bundle(session, institution, filters, unit)
    rows = list(bundle.rows)
    _order_publishers(rows, "needs", "desc")
    return export_keep(key, _csv_of(rows, CitedPublisherRow, institution, "cited-publishers"))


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
    """SWR-cached drawer detail for a single publisher or no-publisher bucket."""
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

    is_no_publisher = p_id in ("none", NO_PUBLISHER_ID)
    join_authors = unit == "authors"
    header = select(
        unit_count(unit, author_joined=join_authors),
        unit_count(unit, need_condition(scoped), author_joined=join_authors),
        unit_count(unit, _F.deal_id.is_not(None), author_joined=join_authors),
        *oa_split_counts(unit, author_joined=join_authors),
    ).where(*conds)
    if join_authors:
        header = _join_authors(header, institution, scoped)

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
        histogram_stmt = _join_authors(histogram_stmt, institution, scoped)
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

    tasks: list[Any] = [
        lambda own: _q_header(own),
        lambda own: _q_share(own),
        lambda own: _q_trend(own),
        lambda own: _q_imprints(own),
        lambda own: _q_journals(own),
        lambda own: _q_histogram(own),
        lambda own: _q_faculties(own),
    ]
    if not is_no_publisher:
        tasks.append(lambda own: _q_deals(own))
    (
        header_row,
        share_row,
        (years, parts),
        imprint_rows,
        (journal_rows, imprint_journal_rows),
        hist_map,
        faculties,
        *maybe_deals,
    ) = await together(session, tasks)
    deal_rows: list[Any] = maybe_deals[0] if maybe_deals else []

    refs = int(header_row[0] or 0)
    total = int(share_row[0] or 0)
    pub_name = None
    if not is_no_publisher:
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
        if is_no_publisher or not j_issn:
            return None
        return _best_deal(deals_by_issn.get(j_issn, []))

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
    journals_by_source: dict[str, Any] = {}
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

    in_deal = 0 if is_no_publisher else int(header_row[2] or 0)
    detail = CitedPublisherDetail(
        publisher_id=_pub_tuple(p_id)[0],
        publisher_name=pub_name,
        references=refs,
        share=_ratio(refs, total),
        oa=_oa_split(header_row, 3),
        needs_access=int(header_row[1] or 0),
        in_deal=in_deal,
        in_deal_share=_ratio(in_deal, refs),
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
