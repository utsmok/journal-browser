"""Cited-works publisher list, CSV export, and publisher detail drawer."""

from collections import defaultdict
from dataclasses import replace
from typing import Any

from fastapi.responses import Response
from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...models import (
    NO_PUBLISHER_ID,
    CitedReferenceFact,
    CitedReferenceRollup,
    Deal,
    DealInstitution,
    DealJournal,
    Institution,
    OpenalexPublisher,
    Publisher,
    ReadDeal,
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
    CitedReadAgreementBrief,
    CitedScenarioExcluded,
    CitedScenarioResponse,
    CitedScenarioRow,
    CitedTrendParts,
    FacetCount,
    OaGroups,
)
from ..cache import (
    FACET_CACHE,
    SNAPSHOT_TTL,
    SWR_CACHE,
    cache_build,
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
    _pid_cond,
    _pub_tuple,
    _publisher_breadth_stmt,
    _publisher_name_expr,
    _ratio,
    _raw_csv,
    _rollup_oa_year_stmt,
    _rollup_totals_stmt,
    _rollup_year_stmt,
    _rows_sq,
    _series_year_stmt,
    _totals_stmt,
    _trend,
    _year_stmt,
)
from .filters import (
    OA_GROUPS,
    CitedFilters,
    can_use_rollup,
    conditions,
    last_complete_citing_year,
    need_condition,
    oa_split_counts,
    rollup_conditions,
    rollup_count,
    rollup_need_condition,
    rollup_oa_split_counts,
    rollup_uncovered_need_condition,
    uncovered_need_condition,
    unit_count,
)
from .journals import _read_deal_names_by_sid
from .summary import KIND_ORDER

#: Drawer and card caps.
DETAIL_JOURNAL_CAP = 10
DETAIL_FACULTY_CAP = 10
LIST_IMPRINT_CAP = 5

#: Publishers whose rows are enriched once per filter set, however the list
#: is then sorted or paged. They hold nearly all references, so enriching
#: them costs about the same as enriching one page of them; every other
#: publisher is small enough to enrich per page.
TOP_ENRICHED = 200

_R = CitedReferenceRollup
_FAST_SORTS = ("uncovered", "needs", "references", "share", "deal", "name")


def _publisher_agg_stmt(institution: Institution, filters: CitedFilters, unit: str) -> Any:
    """Lightweight publisher aggregate: 0 pid, 1 name, 2 refs, 3 needs,
    4 uncovered, 5 in_deal, 6.. OA, last in_read."""
    if can_use_rollup(filters, unit):
        oa_cols = rollup_oa_split_counts()
        inner = (
            select(
                _R.top_publisher_id,
                func.max(_R.top_publisher_name).label("top_publisher_name"),
                rollup_count().label("refs"),
                rollup_count(rollup_need_condition(filters)).label("needs"),
                rollup_count(rollup_uncovered_need_condition(filters)).label("uncovered"),
                rollup_count(_R.deal_id.is_not(None)).label("in_deal"),
                *[c.label(f"oa{i}") for i, c in enumerate(oa_cols)],
                rollup_count(_R.read_deal_id.is_not(None)).label("in_read"),
                rollup_count(
                    and_(
                        rollup_uncovered_need_condition(filters),
                        func.coalesce(_R.kind, "unknown") == "serial",
                    )
                ).label("uncovered_serial"),
            )
            .where(*rollup_conditions(institution, filters))
            .select_from(_R)
        )
        sq = inner.group_by(_R.top_publisher_id).subquery()
    else:
        join_authors = unit == "authors"
        conds = conditions(institution, filters)
        oa_cols = oa_split_counts(unit, author_joined=join_authors)
        inner = (
            select(
                _F.top_publisher_id,
                func.max(_F.top_publisher_name).label("top_publisher_name"),
                unit_count(unit, author_joined=join_authors).label("refs"),
                unit_count(unit, need_condition(filters), author_joined=join_authors).label(
                    "needs"
                ),
                unit_count(
                    unit, uncovered_need_condition(filters), author_joined=join_authors
                ).label("uncovered"),
                unit_count(unit, _F.deal_id.is_not(None), author_joined=join_authors).label(
                    "in_deal"
                ),
                *[c.label(f"oa{i}") for i, c in enumerate(oa_cols)],
                unit_count(unit, _F.read_deal_id.is_not(None), author_joined=join_authors).label(
                    "in_read"
                ),
                unit_count(
                    unit,
                    and_(
                        uncovered_need_condition(filters),
                        func.coalesce(_F.kind, "unknown") == "serial",
                    ),
                    author_joined=join_authors,
                ).label("uncovered_serial"),
            )
            .where(*conds)
            .select_from(CitedReferenceFact)
        )
        if join_authors:
            inner = _join_authors(inner, institution, filters, outer=True)
        sq = inner.group_by(_F.top_publisher_id).subquery()

    name = func.coalesce(OpenalexPublisher.display_name, sq.c.top_publisher_name)
    return (
        select(
            sq.c.top_publisher_id,
            name,
            sq.c.refs,
            sq.c.needs,
            sq.c.uncovered,
            sq.c.in_deal,
            *[sq.c[f"oa{i}"] for i in range(len(oa_cols))],
            sq.c.in_read,
            sq.c.uncovered_serial,
        )
        .select_from(sq)
        .outerjoin(OpenalexPublisher, OpenalexPublisher.openalex_id == sq.c.top_publisher_id)
    )


async def _publisher_agg_and_total(
    session: AsyncSession, institution: Institution, filters: CitedFilters, unit: str
) -> tuple[list[Any], int]:
    """Cached lightweight publisher aggregates + total count."""
    epoch = await cache_epoch(session)
    key = ("cited_publishers_agg", institution.id, filters, unit, epoch)

    async def _build() -> tuple[list[Any], int]:
        agg_stmt = _publisher_agg_stmt(institution, filters, unit)
        tot_stmt = (
            _rollup_totals_stmt(institution, filters)
            if can_use_rollup(filters, unit)
            else _totals_stmt(institution, filters, unit)
        )

        async def _q_agg(own: AsyncSession) -> list[Any]:
            return list((await own.execute(agg_stmt)).all())

        async def _q_tot(own: AsyncSession) -> Any:
            return (await own.execute(tot_stmt)).one()

        agg_rows, totals = await together(session, [_q_agg, _q_tot])
        return (agg_rows, int(totals[0] or 0))

    return await cache_build(FACET_CACHE, key, SNAPSHOT_TTL, _build)


async def _publisher_pieces(
    session: AsyncSession,
    institution: Institution,
    filters: CitedFilters,
    unit: str,
    *,
    pids: list[str | None] | None = None,
    agg_rows: list[Any] | None = None,
    total: int | None = None,
) -> dict[str, Any]:
    """Enrichment queries for publishers (either full-set or scoped to `pids`).
    The aggregate row layout: 0 pid, 1 name, 2 refs, 3 needs, 4 uncovered,
    5 in_deal, 6.. OA, last in_read."""
    conds = conditions(institution, filters)
    if pids is not None:
        conds = [*conds, _pid_cond(_F.top_publisher_id, pids)]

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
    if pids is not None:
        medians = medians.where(_pid_cond(age_sq.c.top_publisher_id, pids))

    async def _q_agg(own: AsyncSession) -> list[Any]:
        return list((await own.execute(_publisher_agg_stmt(institution, filters, unit))).all())

    async def _q_breadth(own: AsyncSession) -> dict[Any, tuple[int, int]]:
        return {r[0]: (int(r[1] or 0), int(r[2] or 0)) for r in await own.execute(breadth_stmt)}

    breadth_stmt = _publisher_breadth_stmt(institution, filters, pids=pids)

    async def _q_citing_works(own: AsyncSession) -> dict[Any, int]:
        return {r[0]: int(r[1] or 0) for r in await own.execute(citing_works_stmt)}

    async def _q_cited_works(own: AsyncSession) -> dict[Any, int]:
        return {r[0]: int(r[1] or 0) for r in await own.execute(cited_works_stmt)}

    async def _q_medians(own: AsyncSession) -> dict[Any, Any]:
        return {r[0]: r[1] for r in (await own.execute(medians)).all()}

    async def _q_pub_years(own: AsyncSession) -> dict[Any, dict[int, Any]]:
        per: dict[Any, dict[int, Any]] = defaultdict(dict)
        if can_use_rollup(filters, unit):
            r_conds = [*rollup_conditions(institution, filters)]
            if pids is not None:
                r_conds.append(_pid_cond(_R.top_publisher_id, pids))
            stmt = (
                select(_R.top_publisher_id, _R.citing_year, rollup_count())
                .where(*r_conds)
                .group_by(_R.top_publisher_id, _R.citing_year)
            )
            for pid, year, n in await own.execute(stmt):
                per[pid][int(year)] = int(n or 0)
            return per
        stmt = _series_year_stmt(institution, filters, unit, _F.top_publisher_id, None)
        if pids is not None:
            stmt = stmt.where(_pid_cond(_F.top_publisher_id, pids))
        for pid, year, n, _needs in await own.execute(stmt):
            per[pid][int(year)] = int(n or 0)
        return per

    async def _q_year_totals(own: AsyncSession) -> dict[int, Any]:
        stmt = (
            _rollup_year_stmt(institution, filters, needs=True)
            if can_use_rollup(filters, unit)
            else _year_stmt(institution, filters, unit, needs=True)
        )
        rows = await own.execute(stmt)
        return {int(year): int(count or 0) for year, count, _needs in rows}

    async def _q_imprints(own: AsyncSession) -> dict[Any, list[Any]]:
        per: dict[Any, list[Any]] = defaultdict(list)
        for stmt in _imprint_stmts(institution, filters, unit, pids=pids):
            for row in await own.execute(stmt):
                per[row[0]].append(row)
        return per

    async def _q_total(own: AsyncSession) -> Any:
        stmt = (
            _rollup_totals_stmt(institution, filters)
            if can_use_rollup(filters, unit)
            else _totals_stmt(institution, filters, unit)
        )
        return (await own.execute(stmt)).one()

    tasks: list[Any] = [
        lambda own: _q_breadth(own),
        lambda own: _q_citing_works(own),
        lambda own: _q_cited_works(own),
        lambda own: _q_medians(own),
        lambda own: _q_pub_years(own),
        lambda own: _q_year_totals(own),
        lambda own: _q_imprints(own),
        lambda own: _deals_with_pids(own, institution, filters, pids=pids),
    ]
    if agg_rows is None:
        tasks.append(_q_agg)
    if total is None:
        tasks.append(_q_total)

    results = await together(session, tasks)
    (
        breadth_map,
        citing_works_map,
        cited_works_map,
        medians_map,
        pub_years,
        year_totals,
        imprints_by_pid,
        deals_by_pid,
        *rest,
    ) = results
    idx = 0
    if agg_rows is None:
        agg_rows = rest[idx]
        idx += 1
    if total is None:
        total = int(rest[idx][0] or 0)

    return {
        "agg_rows": agg_rows,
        "breadth": breadth_map,
        "medians": medians_map,
        "pub_years": pub_years,
        "years": sorted(year_totals),
        "year_totals": year_totals,
        "imprints": imprints_by_pid,
        "deals": deals_by_pid,
        "citing_works": citing_works_map,
        "cited_works": cited_works_map,
        "total": total,
    }


async def _deals_with_pids(
    session: AsyncSession,
    institution: Institution,
    filters: CitedFilters,
    *,
    pids: list[str | None] | None = None,
) -> dict[Any, list[Any]]:
    """Deal rows keyed by the top publisher of the reference's journal, with
    how many of the publisher's references each deal covers. The count only
    ranks a publisher's deals (the brief carries no number), so it counts
    references in every counting unit.
    Row layout: 0 pid, 1 deal id, 2 name, 3 consortium, 4 status, 5 start_year,
    6 end_year, 7 refs."""
    if can_use_rollup(filters, "references"):
        stmt = (
            select(
                _R.top_publisher_id,
                Deal.id,
                Publisher.name,
                Deal.consortium,
                Deal.status,
                Deal.start_year,
                Deal.end_year,
                func.sum(_R.ref_count),
            )
            .select_from(_R)
            .join(Deal, Deal.id == _R.deal_id)
            .outerjoin(Publisher, Publisher.id == Deal.publisher_id)
            .where(*rollup_conditions(institution, filters), _R.deal_id.is_not(None))
        )
        if pids is not None:
            stmt = stmt.where(_pid_cond(_R.top_publisher_id, pids))
        stmt = stmt.group_by(
            _R.top_publisher_id,
            Deal.id,
            Publisher.name,
            Deal.consortium,
            Deal.status,
            Deal.start_year,
            Deal.end_year,
        )
        per: dict[Any, list[Any]] = defaultdict(list)
        for row in (await session.execute(stmt)).all():
            per[row[0]].append(row)
        return per

    pair_conds = [*conditions(institution, filters), _F.journal_issn_l.is_not(None)]
    if pids is not None:
        pair_conds.append(_pid_cond(_F.top_publisher_id, pids))
    pair_sq = (
        select(_F.top_publisher_id, _F.journal_issn_l, func.count().label("n"))
        .where(*pair_conds)
        .group_by(_F.top_publisher_id, _F.journal_issn_l)
        .subquery()
    )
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
    per = defaultdict(list)
    for row in (await session.execute(stmt)).all():
        per[row[0]].append(row)
    return per


def _growth(
    per_year: dict[int, Any], years: list[int], year_totals: dict[int, Any]
) -> float | None:
    """Share of the row in the last two complete citing years minus its
    share in the first two; None with fewer than three complete years.
    A year above the last complete citing year (a partial window's tail)
    never counts."""
    complete_year = last_complete_citing_year()
    complete = [y for y in years if y <= complete_year]
    if len(complete) < 3:
        return None
    first, last = complete[:2], complete[-2:]
    first_total = sum(year_totals.get(y, 0) for y in first)
    last_total = sum(year_totals.get(y, 0) for y in last)
    first_own = sum(int(per_year.get(y) or 0) for y in first)
    last_own = sum(int(per_year.get(y) or 0) for y in last)
    return _ratio(last_own, last_total) - _ratio(first_own, first_total)


def _light_publisher_rows(agg_rows: list[Any], total: int) -> list[CitedPublisherRow]:
    rows = []
    for row in agg_rows:
        pid = row[0]
        refs = int(row[2] or 0)
        needs = int(row[3] or 0)
        uncovered = int(row[4] or 0)
        in_deal = int(row[5] or 0)
        in_read = int(row[6 + _OA_N] or 0)
        rows.append(
            CitedPublisherRow(
                publisher_id=pid,
                publisher_name=row[1] if pid is not None else None,
                references=refs,
                share=_ratio(refs, total),
                needs_access=needs,
                needs_access_share=_ratio(needs, refs),
                needs_access_uncovered=uncovered,
                needs_access_uncovered_share=_ratio(uncovered, refs),
                oa=_oa_split(row, 6),
                in_deal=in_deal,
                in_deal_share=_ratio(in_deal, refs),
                in_read=in_read,
                in_read_share=_ratio(in_read, refs),
                citing_works=0,
                cited_works=0,
                citing_authors=0,
                faculties=0,
                trend=_trend([], {}),
            )
        )
    return rows


def _publisher_rows(pieces: dict[str, Any]) -> list[CitedPublisherRow]:
    total = pieces["total"]
    years: list[int] = pieces["years"]
    citing_works_map: dict[Any, int] = pieces["citing_works"]
    cited_works_map: dict[Any, int] = pieces["cited_works"]
    rows = []
    for row in pieces["agg_rows"]:
        pid = row[0]
        refs = int(row[2] or 0)
        needs = int(row[3] or 0)
        uncovered = int(row[4] or 0)
        in_deal = int(row[5] or 0)
        in_read = int(row[6 + _OA_N] or 0)
        per_year = pieces["pub_years"].get(pid, {})
        all_imprints = sorted(
            pieces["imprints"].get(pid, []),
            key=lambda r: int(r[3] or 0),
            reverse=True,
        )
        imprint_count = len(all_imprints)
        imprint_rows = all_imprints[:LIST_IMPRINT_CAP]
        key = pid if pid is not None else "none"
        breadth = pieces["breadth"].get(pid)
        rows.append(
            CitedPublisherRow(
                publisher_id=pid,
                publisher_name=row[1] if pid is not None else None,
                references=refs,
                share=_ratio(refs, total),
                citing_works=int(citing_works_map.get(key, 0)),
                cited_works=int(cited_works_map.get(key, 0)),
                needs_access=needs,
                needs_access_share=_ratio(needs, refs),
                needs_access_uncovered=uncovered,
                needs_access_uncovered_share=_ratio(uncovered, refs),
                oa=_oa_split(row, 6),
                in_deal=in_deal,
                in_deal_share=_ratio(in_deal, refs),
                in_read=in_read,
                in_read_share=_ratio(in_read, refs),
                deal=None
                if pid in (NO_PUBLISHER_ID, None)
                else _best_deal_weighted(pieces["deals"].get(pid, [])),
                citing_authors=breadth[0] if breadth else 0,
                faculties=breadth[1] if breadth else 0,
                median_age=_as_float(pieces["medians"].get(pid)),
                trend=_trend(years, per_year),
                growth=_growth(per_year, years, pieces["year_totals"]),
                imprint_count=imprint_count,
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
    """The full enriched publisher list, cached once for non-pageable sorts
    and CSV export."""
    epoch = await cache_epoch(session)
    key = ("cited_publishers", institution.id, filters, unit, last_complete_citing_year(), epoch)

    async def _build() -> CitedPublishersResponse:
        agg_rows, total = await _publisher_agg_and_total(session, institution, filters, unit)
        pieces = await _publisher_pieces(
            session, institution, filters, unit, agg_rows=agg_rows, total=total
        )
        rows = _publisher_rows(pieces)
        _order_publishers(rows, "uncovered", "desc")
        return CitedPublishersResponse(total=len(rows), rows=rows)

    return await cache_build(FACET_CACHE, key, SNAPSHOT_TTL, _build)


async def _top_rows(
    session: AsyncSession,
    institution: Institution,
    filters: CitedFilters,
    unit: str,
    agg_rows: list[Any],
) -> list[CitedPublisherRow]:
    """Cached rows of the `TOP_ENRICHED` publishers with the most
    references; a page inside them needs no query of its own."""
    epoch = await cache_epoch(session)
    key = (
        "cited_publishers_top",
        institution.id,
        filters,
        unit,
        last_complete_citing_year(),
        epoch,
    )

    async def _build() -> list[CitedPublisherRow]:
        by_refs = sorted(agg_rows, key=lambda r: int(r[2] or 0), reverse=True)[:TOP_ENRICHED]
        by_uncovered = sorted(agg_rows, key=lambda r: int(r[4] or 0), reverse=True)[:50]
        seen_pids = {r[0] for r in by_refs}
        top = [*by_refs, *(r for r in by_uncovered if r[0] not in seen_pids)]
        _, total = await _publisher_agg_and_total(session, institution, filters, unit)
        pieces = await _publisher_pieces(
            session, institution, filters, unit, pids=[r[0] for r in top], agg_rows=top, total=total
        )
        return _publisher_rows(pieces)

    return await cache_build(FACET_CACHE, key, SNAPSHOT_TTL, _build)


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
    """Paged publisher aggregates under the selected unit and filters. The
    rows of the biggest publishers are enriched once per filter set; a page
    of other publishers enriches just its own ids."""
    resolved_dir = direction or ("asc" if sort == "name" else "desc")
    if sort in _FAST_SORTS:
        epoch = await cache_epoch(session)
        page_key = (
            "cited_publishers_page",
            institution.id,
            filters,
            unit,
            sort,
            resolved_dir,
            offset,
            limit,
            last_complete_citing_year(),
            epoch,
        )

        async def _build_page() -> CitedPublishersResponse:
            agg_rows, total = await _publisher_agg_and_total(session, institution, filters, unit)
            light_rows = _light_publisher_rows(agg_rows, total)
            _order_publishers(light_rows, sort, resolved_dir)
            page_light = light_rows[offset : offset + limit]
            if not page_light:
                return CitedPublishersResponse(total=len(light_rows), rows=[])
            top = await _top_rows(session, institution, filters, unit, agg_rows)
            rows = {r.publisher_id: r for r in top}
            rest_pids = [p for p in (r.publisher_id for r in page_light) if p not in rows]
            if rest_pids:
                rest_set = set(rest_pids)
                pieces = await _publisher_pieces(
                    session,
                    institution,
                    filters,
                    unit,
                    pids=rest_pids,
                    agg_rows=[r for r in agg_rows if r[0] in rest_set],
                    total=total,
                )
                rows.update((r.publisher_id, r) for r in _publisher_rows(pieces))
            deals_map = await _read_agreements_by_pub(session, institution)
            out_rows = [
                rows[r.publisher_id].model_copy(
                    update={"read_agreements": deals_map.get(r.publisher_id, [])}
                )
                for r in page_light
            ]
            return CitedPublishersResponse(total=len(light_rows), rows=out_rows)

        return await cache_build(FACET_CACHE, page_key, SNAPSHOT_TTL, _build_page)

    bundle = await _publishers_bundle(session, institution, filters, unit)
    deals_map = await _read_agreements_by_pub(session, institution)
    rows = [
        r.model_copy(update={"read_agreements": deals_map.get(r.publisher_id, [])})
        for r in bundle.rows
    ]
    _order_publishers(rows, sort, resolved_dir)
    return CitedPublishersResponse(total=bundle.total, rows=rows[offset : offset + limit])


_PUBLISHER_CSV_HEADER = [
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
    "citing_works",
    "cited_works",
    "citing_authors",
    "faculties",
    "median_age",
    "growth",
    "imprint_count",
    "oa_gold",
    "oa_hybrid",
    "oa_diamond",
    "oa_bronze",
    "oa_green",
    "oa_closed",
    "oa_unknown",
]


async def publishers_csv(
    session: AsyncSession, institution: Institution, filters: CitedFilters, *, unit: str
) -> Response:
    """Cached flat spreadsheet-usable CSV export of all filtered cited publishers."""
    key, kept = await _export(session, institution, "cited-publishers", filters, unit)
    if kept is not None:
        return kept
    bundle = await _publishers_bundle(session, institution, filters, unit)
    rows = list(bundle.rows)
    _order_publishers(rows, "uncovered", "desc")
    flat_rows = [
        [
            r.publisher_id or "",
            r.publisher_name or "",
            r.references,
            r.share,
            r.needs_access,
            r.needs_access_share,
            r.needs_access_uncovered,
            r.needs_access_uncovered_share,
            r.in_deal,
            r.in_deal_share,
            r.deal.name if r.deal else "",
            r.deal.end_year if r.deal and r.deal.end_year is not None else "",
            r.citing_works,
            r.cited_works,
            r.citing_authors,
            r.faculties,
            r.median_age if r.median_age is not None else "",
            r.growth if r.growth is not None else "",
            r.imprint_count,
            r.oa.gold,
            r.oa.hybrid,
            r.oa.diamond,
            r.oa.bronze,
            r.oa.green,
            r.oa.closed,
            r.oa.unknown,
        ]
        for r in rows
    ]
    return export_keep(
        key, _raw_csv(institution, "cited-publishers", _PUBLISHER_CSV_HEADER, flat_rows)
    )


async def _read_agreements_by_pub(
    session: AsyncSession, institution: Institution
) -> dict[Any, list[CitedReadAgreementBrief]]:
    """Per top publisher: the read agreements serving any of its
    references in the unfiltered clean set (cited_reference_rollup),
    most-serving first. Cached per institution per epoch."""
    epoch = await cache_epoch(session)
    key = ("cited_read_agreements_by_pub", institution.id, epoch)

    async def _build() -> dict[Any, list[CitedReadAgreementBrief]]:
        rows = (
            await session.execute(
                select(
                    CitedReferenceRollup.top_publisher_id,
                    CitedReferenceRollup.read_deal_id,
                    func.sum(CitedReferenceRollup.ref_count),
                )
                .where(
                    CitedReferenceRollup.institution_id == institution.id,
                    CitedReferenceRollup.is_retracted.is_(False),
                    CitedReferenceRollup.is_paratext.is_(False),
                    CitedReferenceRollup.read_deal_id.is_not(None),
                    CitedReferenceRollup.top_publisher_id.is_not(None),
                    CitedReferenceRollup.top_publisher_id != NO_PUBLISHER_ID,
                )
                .group_by(CitedReferenceRollup.top_publisher_id, CitedReferenceRollup.read_deal_id)
            )
        ).all()
        names = {
            rd.id: rd.name
            for rd in (await session.execute(select(ReadDeal.id, ReadDeal.name))).all()
        }
        votes: dict[Any, list[tuple[int, int]]] = {}
        for pid, rd_id, n in rows:
            if rd_id is None:
                continue
            votes.setdefault(pid, []).append((int(n or 0), int(rd_id)))
        out: dict[Any, list[CitedReadAgreementBrief]] = {}
        for pid, items in votes.items():
            out[pid] = [
                CitedReadAgreementBrief(id=rd_id, name=names.get(rd_id))
                for _, rd_id in sorted(items, reverse=True)
            ]
        return out

    return await cache_build(FACET_CACHE, key, SNAPSHOT_TTL, _build)


async def _excluded_kinds(
    session: AsyncSession, institution: Institution, filters: CitedFilters, unit: str
) -> dict[str, int]:
    """Uncovered needs-access references per non-serial kind: the gap the
    serial-only scenario ranking cannot act on."""
    if can_use_rollup(filters, unit):
        stmt = (
            select(
                CitedReferenceRollup.kind,
                rollup_count(rollup_uncovered_need_condition(filters)),
            )
            .where(*rollup_conditions(institution, filters))
            .group_by(CitedReferenceRollup.kind)
        )
    else:
        join_authors = unit == "authors"
        stmt = (
            select(
                func.coalesce(_F.kind, "unknown"),
                unit_count(unit, uncovered_need_condition(filters), author_joined=join_authors),
            )
            .where(*conditions(institution, filters))
            .group_by(_F.kind)
        )
        if join_authors:
            stmt = _join_authors(stmt, institution, filters, outer=True)
    counts = {str(row[0] or "unknown"): int(row[1] or 0) for row in await session.execute(stmt)}
    return {kind: counts.get(kind, 0) for kind in KIND_ORDER}


async def scenario(
    session: AsyncSession, institution: Institution, filters: CitedFilters, *, unit: str
) -> CitedScenarioResponse:
    """Cached publisher-level scenario planning data: publishers Pareto-
    ranked by their uncovered needs-access references of kind `serial`
    (books, repository records and unknown-publisher references are not
    attributable to a publisher's collection and land in `excluded`),
    how many references existing read deals already cover (`in_deal`
    keeps its field name but counts read access), and the publishing
    deal of the publisher's journals for comparison."""
    epoch = await cache_epoch(session)
    key = ("cited_scenario", institution.id, filters, unit, epoch)

    async def _build() -> CitedScenarioResponse:
        (agg_rows, _total), deals_by_pid, excluded_map = await together(
            session,
            [
                lambda own: _publisher_agg_and_total(own, institution, filters, unit),
                lambda own: _deals_with_pids(own, institution, filters),
                lambda own: _excluded_kinds(own, institution, filters, unit),
            ],
        )
        serial_i = 6 + _OA_N + 1
        rows: list[CitedScenarioRow] = []
        total_refs = 0
        total_needs = 0
        total_uncovered = 0
        for row in agg_rows:
            pid = row[0]
            refs = int(row[2] or 0)
            needs = int(row[3] or 0)
            serial_uncovered = int(row[serial_i] or 0)
            in_read = int(row[6 + _OA_N] or 0)
            total_refs += refs
            total_needs += needs
            # The total is the Pareto base, so it counts serial references only;
            # the other kinds are reported in `excluded`.
            total_uncovered += serial_uncovered
            rows.append(
                CitedScenarioRow(
                    publisher_id=pid,
                    publisher_name=row[1] if pid is not None else None,
                    references=refs,
                    needs_access=needs,
                    needs_access_uncovered=serial_uncovered,
                    in_deal=in_read,
                    deal=(
                        None
                        if pid == NO_PUBLISHER_ID
                        else _best_deal_weighted(deals_by_pid.get(pid, []))
                    ),
                )
            )
        rows.sort(
            key=lambda r: (r.needs_access_uncovered, r.needs_access, r.references),
            reverse=True,
        )
        excluded = CitedScenarioExcluded(
            unknown=excluded_map.get("unknown", 0),
            repository=excluded_map.get("repository", 0),
            book=excluded_map.get("book", 0),
        )
        return CitedScenarioResponse(
            total_references=total_refs,
            total_needs_access=total_needs,
            total_needs_access_uncovered=total_uncovered,
            rows=rows,
            excluded=excluded,
        )

    return await cache_build(FACET_CACHE, key, SNAPSHOT_TTL, _build)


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
    use_rollup = can_use_rollup(scoped, unit)
    join_authors = unit == "authors"
    if use_rollup:
        header = _rollup_totals_stmt(institution, scoped)
        trend_stmt = _rollup_oa_year_stmt(institution, scoped)
    else:
        header = _totals_stmt(institution, scoped, unit)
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
        unit_count(unit, _F.read_deal_id.is_not(None), author_joined=join_authors),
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
        unit_count(unit, _F.read_deal_id.is_not(None), author_joined=join_authors),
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
        stmt = (
            _rollup_totals_stmt(institution, scoped, drop="pub")
            if can_use_rollup(scoped, unit, drop="pub")
            else _totals_stmt(institution, scoped, unit, drop="pub")
        )
        return (await own.execute(stmt)).one()

    async def _q_trend(own: AsyncSession) -> tuple[list[int], dict[OaGroups, list[int]]]:
        years: list[int] = []
        parts: dict[OaGroups, list[int]] = {g: [] for g in OA_GROUPS}
        rows = sorted((await own.execute(trend_stmt)).all(), key=lambda r: int(r[0]))
        for row in rows:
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

    async def _q_read_names(own: AsyncSession) -> dict[Any, str | None]:
        return await _read_deal_names_by_sid(own, conds, sid)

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
        lambda own: _q_read_names(own),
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
        read_names,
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
        # 4 refs, 5 needs, 6 in_read, 7.. OA.
        return CitedDrawerJournal(
            source_id=row[0],
            issn_l=row[2],
            name=row[1],
            references=int(row[4] or 0),
            needs_access=int(row[5] or 0),
            in_read=int(row[6] or 0),
            read_deal_name=read_names.get(row[0]),
            oa=_oa_split(row, 7),
            deal=journal_deal(row[3]),
        )

    def drawer_journal(row: Any) -> CitedDrawerJournal:
        # imprint_journal_stmt layout: 0 host, 1 sid, 2 name, 3 issn_l,
        # 4 j_issn, 5 refs, 6 needs, 7 in_read, 8.. OA.
        return CitedDrawerJournal(
            source_id=row[1],
            issn_l=row[3],
            name=row[2],
            references=int(row[5] or 0),
            needs_access=int(row[6] or 0),
            in_read=int(row[7] or 0),
            read_deal_name=read_names.get(row[1]),
            oa=_oa_split(row, 8),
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
    needs = int(header_row[1] or 0)
    uncovered = int(header_row[11] or 0)
    in_read = int(header_row[12] or 0)
    detail = CitedPublisherDetail(
        publisher_id=_pub_tuple(p_id)[0],
        publisher_name=pub_name,
        references=refs,
        share=_ratio(refs, total),
        oa=_oa_split(header_row, 3),
        needs_access=needs,
        needs_access_uncovered=uncovered,
        needs_access_uncovered_share=_ratio(uncovered, refs),
        in_deal=in_deal,
        in_deal_share=_ratio(in_deal, refs),
        in_read=in_read,
        in_read_share=_ratio(in_read, refs),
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
