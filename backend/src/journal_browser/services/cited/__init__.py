"""Cited-works dashboards: summary, publisher/journal/work lists, trend,
age profile, publisher drawer, and the CSV exports.

Every number aggregates `cited_reference_facts` rows that pass the
filters, in the selected unit (references/cited/citing/authors), in one
GROUP BY pass in SQL — no per-row Python over the facts table. List and
profile answers live in FACET_CACHE and the drawer in SWR_CACHE, both
keyed on the harvest epoch, so the project step's bump invalidates them.
"""

import json
from collections import defaultdict
from dataclasses import replace
from datetime import date
from typing import Any

from fastapi.responses import StreamingResponse
from sqlalchemy import and_, desc, distinct, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...config import get_settings
from ...models import (
    Author,
    AuthorWork,
    CitedReferenceFact,
    CitedWork,
    CitingWorkRef,
    Deal,
    DealInstitution,
    DealJournal,
    Institution,
    Journal,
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
    CitedTrend,
    CitedTrendParts,
    CitedTrendResponse,
    CitedTrendSeries,
    CitedWorkRow,
    CitedWorksResponse,
    CitedYearRange,
    FacetCount,
)
from ..cache import (
    FACET_CACHE,
    SNAPSHOT_TTL,
    SWR_CACHE,
    cache_get,
    cache_put,
    swr_get,
    swr_put,
    swr_schedule,
)
from ..concurrency import together
from ..csv_export import csv_cells, csv_response, csv_stream, safe_filename
from ..works_query import unit_key
from . import facets as cited_facets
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


def _join_authors(stmt: Any, institution: Institution) -> Any:
    aw_cond, author_cond = author_joins(institution)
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
) -> Any:
    """Per (dimension, citing-year) counts + needs counts. `dimension` is
    top_publisher_id (trend) or source_id (journal rows); pids restricts
    the publisher dimension for the selected series."""
    join_authors = needs_author_join(filters) or unit == "authors"
    stmt = select(
        dimension,
        _F.citing_year,
        unit_count(unit, author_joined=join_authors),
        unit_count(unit, need_condition(filters), author_joined=join_authors),
    ).where(*conditions(institution, filters))
    if pids is not None:
        stmt = stmt.where(_F.top_publisher_id.in_(pids))
    if join_authors:
        stmt = _join_authors(stmt, institution)
    return stmt.group_by(dimension, _F.citing_year)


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
        )
    )
    return list((await session.execute(stmt)).all())


def _best_deal(rows: list[Any]) -> CitedDealBrief | None:
    """The deal with the latest end_year among a set of deal rows."""
    if not rows:
        return None
    best = max(rows, key=lambda r: (r[6] is not None, r[6] or 0))
    return CitedDealBrief(id=int(best[1]), name=best[2], end_year=best[6])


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
    stmt = (
        select(func.count(distinct(AuthorWork.author_pure_uuid)))
        .where(*conditions(institution, filters))
        .select_from(CitedReferenceFact)
    )
    stmt = _join_authors(stmt, institution)
    return int(await session.scalar(stmt) or 0)


async def summary(
    session: AsyncSession, institution: Institution, filters: CitedFilters, unit: str
) -> CitedSummaryResponse:
    epoch = await cache_epoch(session)
    key = ("cited_summary", institution.id, filters, unit, epoch)
    hit = cache_get(FACET_CACHE, key, SNAPSHOT_TTL)
    if hit is not None:
        return hit

    async def _q_totals(own: AsyncSession) -> Any:
        return (await own.execute(_totals_stmt(institution, filters, unit))).one()

    async def _q_counts(own: AsyncSession) -> tuple[int, int]:
        row = (
            await own.execute(
                _authors_if_needed(
                    select(
                        func.count(distinct(_F.cited_w_id)),
                        func.count(distinct(_F.top_publisher_id)),
                    ).where(*conditions(institution, filters)),
                    institution,
                    filters,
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

    (
        coverage,
        totals,
        (cited_works, publisher_count),
        years,
        citing_authors,
        *facet_rows,
    ) = await together(
        session,
        [
            lambda own: _coverage(own, institution),
            lambda own: _q_totals(own),
            lambda own: _q_counts(own),
            lambda own: _q_years(own),
            lambda own: _citing_authors(own, institution, filters),
            # Every facet is its own query in the same concurrent batch:
            # six grouped scans with the author join took 13 s in a row.
            *(
                lambda own, dim=dim: cited_facets.facet_counts(own, institution, filters, dim, unit)
                for dim in FACETS
            ),
        ],
    )
    facets = CitedFacets(**dict(zip(FACETS, facet_rows, strict=True)))
    count = int(totals[0] or 0)
    built = CitedSummaryResponse(
        coverage=coverage,
        totals=CitedTotals(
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
        year_range=CitedYearRange(min=years[0], max=years[1]),
        facets=facets,
    )
    cache_put(FACET_CACHE, key, built)
    return built


# --- publishers -------------------------------------------------------------


def _order_rows(
    rows: list[Any],
    sort: str,
    direction: str | None,
    keys: dict[str, Any],
    name_of: Any,
    unknown_of: Any,
) -> None:
    """In-place sort: value key first (nulls last either way), then a
    stable pass that keeps the unknown-publisher/source row at the end."""
    direction = direction or ("asc" if sort == "name" else "desc")
    if sort == "name":
        rows.sort(key=lambda r: (name_of(r) is None, name_of(r) or ""), reverse=direction == "desc")
    else:

        def key(row: Any) -> tuple[int, Any]:
            value = keys[sort](row)
            if value is None:
                return (1, 0.0)
            return (0, -float(value) if direction == "desc" else float(value))

        rows.sort(key=key)
    rows.sort(key=unknown_of)


async def _publisher_pieces(
    session: AsyncSession, institution: Institution, filters: CitedFilters, unit: str
) -> dict[str, Any]:
    """Everything one publishers answer needs, in bounded concurrent
    queries. The aggregate row layout: 0 pid, 1 name, 2 refs, 3 citing
    works, 4 cited works, 5 needs, 6 in_deal, 7.. OA, 14 authors,
    15 faculties."""
    agg = (
        select(
            _F.top_publisher_id,
            _publisher_name_expr(),
            unit_count(unit, author_joined=True),
            func.count(distinct(_F.pure_uuid)),
            func.count(distinct(_F.cited_w_id)),
            unit_count(unit, need_condition(filters), author_joined=True),
            unit_count(unit, _F.deal_id.is_not(None), author_joined=True),
            *oa_split_counts(unit, author_joined=True),
            func.count(distinct(AuthorWork.author_pure_uuid)),
            func.count(distinct(unit_key(filters.level))),
        )
        .where(*conditions(institution, filters))
        .select_from(CitedReferenceFact)
    )
    agg = agg.outerjoin(OpenalexPublisher, OpenalexPublisher.openalex_id == _F.top_publisher_id)
    agg = _join_authors(agg, institution)
    agg = agg.group_by(_F.top_publisher_id, _publisher_name_expr())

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
        return (await own.execute(agg)).all()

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
        for row in await own.execute(_publisher_imprint_stmt(institution, filters, unit)):
            per[row[0]].append(row)
        return per

    async def _q_total(own: AsyncSession) -> Any:
        return (await own.execute(_totals_stmt(institution, filters, unit))).one()

    (
        agg_rows,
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
            lambda own: _q_medians(own),
            lambda own: _q_pub_years(own),
            lambda own: _q_year_totals(own),
            lambda own: _q_imprints(own),
            lambda own: _deals_with_pids(own, institution, filters),
            lambda own: _q_total(own),
        ],
    )
    return {
        "agg_rows": agg_rows,
        "medians": medians_map,
        "pub_years": pub_years,
        "years": sorted(year_totals),
        "year_totals": year_totals,
        "imprints": imprints_by_pid,
        "deals": deals_by_pid,
        "total": int(totals[0] or 0),
    }


async def _deals_with_pids(
    session: AsyncSession, institution: Institution, filters: CitedFilters
) -> dict[Any, list[Any]]:
    """Deal rows keyed by the top publisher of the journal's facts, via a
    distinct (publisher, issn) pair subquery."""
    pair_sq = (
        _authors_if_needed(
            select(_F.top_publisher_id, _F.journal_issn_l).where(
                *conditions(institution, filters), _F.journal_issn_l.is_not(None)
            ),
            institution,
            filters,
        )
        .distinct()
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
        rows.append(
            CitedPublisherRow(
                publisher_id=pid,
                publisher_name=row[1] if pid is not None else None,
                references=refs,
                share=_ratio(refs, total),
                citing_works=int(row[3] or 0),
                cited_works=int(row[4] or 0),
                needs_access=int(row[5] or 0),
                needs_access_share=_ratio(row[5], refs),
                oa=_oa_split(row, 7),
                in_deal=int(row[6] or 0),
                in_deal_share=_ratio(row[6], refs),
                deal=_best_deal(pieces["deals"].get(pid, [])),
                citing_authors=int(row[7 + _OA_N] or 0),
                faculties=int(row[8 + _OA_N] or 0),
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


def _order_publishers(rows: list[CitedPublisherRow], sort: str, direction: str | None) -> None:
    _order_rows(
        rows,
        sort,
        direction,
        {
            "needs": lambda r: r.needs_access,
            "references": lambda r: r.references,
            "share": lambda r: r.share,
            "deal": lambda r: r.in_deal,
            "breadth": lambda r: r.citing_works,
            "age": lambda r: r.median_age,
            "growth": lambda r: r.growth,
            "name": lambda r: r.publisher_name,
        },
        lambda r: r.publisher_name,
        lambda r: r.publisher_id is None,
    )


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
    epoch = await cache_epoch(session)
    key = ("cited_publishers", institution.id, filters, unit, sort, direction, epoch)
    hit = cache_get(FACET_CACHE, key, SNAPSHOT_TTL)
    if hit is None:
        pieces = await _publisher_pieces(session, institution, filters, unit)
        rows = _publisher_rows(pieces)
        hit = CitedPublishersResponse(total=len(rows), rows=rows)
        cache_put(FACET_CACHE, key, hit)
    _order_publishers(hit.rows, sort, direction)
    return CitedPublishersResponse(total=hit.total, rows=hit.rows[offset : offset + limit])


async def publishers_csv(
    session: AsyncSession, institution: Institution, filters: CitedFilters, *, unit: str
) -> StreamingResponse:
    pieces = await _publisher_pieces(session, institution, filters, unit)
    data = _publisher_rows(pieces)
    _order_publishers(data, "needs", "desc")
    return _csv_of(data, CitedPublisherRow, institution, "cited-publishers")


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
    fresh, bundle = swr_get(SWR_CACHE, swr_key, epoch)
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
    if exists is None and p_id != "none":
        return await cache_epoch(session), None

    join_authors = needs_author_join(scoped) or unit == "authors"
    header = select(
        unit_count(unit, author_joined=join_authors),
        unit_count(unit, need_condition(scoped), author_joined=join_authors),
        unit_count(unit, _F.deal_id.is_not(None), author_joined=join_authors),
        *oa_split_counts(unit, author_joined=join_authors),
    ).where(*conds)
    if join_authors:
        header = _join_authors(header, institution)

    trend_stmt = _oa_year_stmt(institution, scoped, unit)
    imprint_stmt = select(
        _F.host_org_id,
        _imprint_name_expr(),
        unit_count(unit, author_joined=join_authors),
        unit_count(unit, need_condition(scoped), author_joined=join_authors),
        *oa_split_counts(unit, author_joined=join_authors),
    ).where(*conds)
    imprint_stmt = imprint_stmt.outerjoin(
        OpenalexPublisher, OpenalexPublisher.openalex_id == _F.host_org_id
    )
    if join_authors:
        imprint_stmt = _join_authors(imprint_stmt, institution)
    imprint_stmt = imprint_stmt.group_by(_F.host_org_id, _imprint_name_expr())

    journal_stmt = select(
        _F.source_id,
        _journal_name_expr(),
        Journal.issn_l,
        _F.journal_issn_l,
        unit_count(unit, author_joined=join_authors),
        unit_count(unit, need_condition(scoped), author_joined=join_authors),
        *oa_split_counts(unit, author_joined=join_authors),
    ).where(*conds)
    journal_stmt = journal_stmt.outerjoin(Journal, Journal.openalex_id == _F.source_id)
    journal_stmt = journal_stmt.outerjoin(CitedWork, CitedWork.w_id == _F.cited_w_id)
    if join_authors:
        journal_stmt = _join_authors(journal_stmt, institution)
    jname = _journal_name_expr()
    journal_stmt = journal_stmt.group_by(
        _F.source_id,
        jname,
        Journal.issn_l,
        _F.journal_issn_l,
    )

    # Imprint cards need their journals per host organization; one source
    # can sit under two imprints, so this groups by (imprint, source).
    imprint_journal_stmt = select(
        _F.host_org_id,
        _F.source_id,
        _journal_name_expr(),
        Journal.issn_l,
        _F.journal_issn_l,
        unit_count(unit, author_joined=join_authors),
        unit_count(unit, need_condition(scoped), author_joined=join_authors),
        *oa_split_counts(unit, author_joined=join_authors),
    ).where(*conds)
    imprint_journal_stmt = imprint_journal_stmt.outerjoin(
        Journal, Journal.openalex_id == _F.source_id
    )
    imprint_journal_stmt = imprint_journal_stmt.outerjoin(
        CitedWork, CitedWork.w_id == _F.cited_w_id
    )
    if join_authors:
        imprint_journal_stmt = _join_authors(imprint_journal_stmt, institution)
    ijname = _journal_name_expr()
    imprint_journal_stmt = imprint_journal_stmt.group_by(
        _F.host_org_id,
        _F.source_id,
        ijname,
        Journal.issn_l,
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

    async def _q_trend(own: AsyncSession) -> tuple[list[int], dict[str, list[int]]]:
        years: list[int] = []
        parts: dict[str, list[int]] = {g: [] for g in OA_GROUPS}
        for row in await own.execute(trend_stmt):
            years.append(int(row[0]))
            for gi in range(_OA_N):
                parts[OA_GROUPS[gi]].append(int(row[1 + gi] or 0))
        return years, parts

    async def _q_imprints(own: AsyncSession) -> list[Any]:
        return (await own.execute(imprint_stmt)).all()

    async def _q_journals(own: AsyncSession) -> tuple[list[Any], list[Any]]:
        return (
            (await own.execute(journal_stmt)).all(),
            (await own.execute(imprint_journal_stmt)).all(),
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
    if p_id != "none":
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
    stmt = _authors_if_needed(
        select(_F.citing_year, func.count(distinct(_F.pure_uuid))).where(
            *conditions(institution, filters, drop="pub")
        ),
        institution,
        filters,
        drop="pub",
    )
    rows = await session.execute(stmt.group_by(_F.citing_year))
    return {int(year): int(n or 0) for year, n in rows}


async def _top_publisher_ids(
    session: AsyncSession, institution: Institution, filters: CitedFilters, unit: str, limit: int
) -> list[str]:
    """The largest publishers by the references measure in the filtered
    set; the unknown-publisher row never heads a series."""
    stmt = _authors_if_needed(
        select(
            _F.top_publisher_id,
            unit_count("references", author_joined=needs_author_join(filters)).label("n"),
        ).where(*conditions(institution, filters), _F.top_publisher_id.is_not(None)),
        institution,
        filters,
    )
    stmt = stmt.group_by(_F.top_publisher_id).order_by(desc("n"), _F.top_publisher_id).limit(limit)
    return [row[0] for row in (await session.execute(stmt)).all()]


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


async def _publisher_names(
    session: AsyncSession, institution: Institution, filters: CitedFilters, pids: list[str]
) -> dict[str, str | None]:
    stmt = _authors_if_needed(
        select(_F.top_publisher_id, _publisher_name_expr())
        .outerjoin(OpenalexPublisher, OpenalexPublisher.openalex_id == _F.top_publisher_id)
        .where(*conditions(institution, filters), _F.top_publisher_id.in_(pids))
        .group_by(_F.top_publisher_id, _publisher_name_expr()),
        institution,
        filters,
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

    return csv_response(
        f"{safe_filename(institution.code or 'cited')}-{name}.csv", _lines(), fields
    )


async def trend(
    session: AsyncSession,
    institution: Institution,
    filters: CitedFilters,
    *,
    series: str,
    measure: str,
    smooth: int,
    unit: str,
) -> CitedTrendResponse:
    epoch = await cache_epoch(session)
    key = ("cited_trend", institution.id, filters, unit, series, measure, smooth, epoch)
    hit = cache_get(FACET_CACHE, key, SNAPSHOT_TTL)
    if hit is not None:
        return hit

    top_n = max(1, int(series[4:])) if series.startswith("top:") else None
    explicit = None if top_n is not None else _pids_of(series)
    selected = explicit
    if top_n is not None:
        selected = await _top_publisher_ids(session, institution, filters, unit, top_n)

    names, per1000, (oa_years, oa_parts) = await together(
        session,
        [
            lambda own: _publisher_names(own, institution, filters, selected),
            lambda own: _per1000_denominators(own, institution, filters),
            lambda own: _oa_share(own, institution, filters, unit),
        ],
    )
    year_totals = await _year_totals(session, institution, filters, unit)
    series_map = await _series_counts(session, institution, filters, unit, selected)

    years = sorted(year_totals)
    built: list[CitedTrendSeries] = []
    for pid in selected:
        per_year = series_map.get(pid, {})
        values = [
            _measure_value(
                measure,
                *per_year.get(year, (0, 0)),
                year_totals.get(year, 0),
                per1000.get(year, 0),
            )
            for year in years
        ]
        built.append(CitedTrendSeries(id=pid, name=names.get(pid), values=_smooth(values, smooth)))

    built_response = CitedTrendResponse(
        years=years,
        series=built,
        oa_share=CitedOaShare(years=oa_years, parts=oa_parts),
    )
    cache_put(FACET_CACHE, key, built_response)
    return built_response


async def _oa_share(
    session: AsyncSession, institution: Institution, filters: CitedFilters, unit: str
) -> tuple[list[int], dict[str, list[float]]]:
    """Every OA group's share of the filtered rows per year."""
    totals = await _year_totals(session, institution, filters, unit)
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
) -> StreamingResponse:
    data = await trend(
        session, institution, filters, series=series, measure=measure, smooth=smooth, unit=unit
    )
    return _raw_csv(
        institution,
        "cited-trend",
        ["id", "name", "values"],
        [[s.id, s.name, s.values] for s in data.series],
    )


# --- age --------------------------------------------------------------------


def _age_shares_stmt(
    institution: Institution, filters: CitedFilters, unit: str, threshold: int
) -> Any:
    """count, older count, closed-in-window count, window count in one
    pass. Column order: 0 den, 1 older, 2 window_closed, 3 window."""
    join_authors = needs_author_join(filters) or unit == "authors"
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
    join_authors = needs_author_join(filters) or unit == "authors"
    stmt = select(_F.age_years, *oa_split_counts(unit, author_joined=join_authors)).where(
        *conditions(institution, filters), _F.age_years >= 0
    )
    if join_authors:
        stmt = _join_authors(stmt, institution)
    return stmt.group_by(_F.age_years)


def _heatmap_stmts(institution: Institution, filters: CitedFilters, unit: str) -> tuple[Any, Any]:
    """(cells, earlier): counts per (citing year, publication year >=
    1990) and per citing year for earlier publication years."""
    join_authors = needs_author_join(filters) or unit == "authors"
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
    hit = cache_get(FACET_CACHE, key, SNAPSHOT_TTL)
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
        return (await own.execute(_age_publisher_stmt(institution, filters, threshold))).all()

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
) -> StreamingResponse:
    data = await age(session, institution, filters, threshold=threshold, unit=unit)
    return _raw_csv(
        institution,
        "cited-age",
        ["label", "max_age", "oa"],
        [[b.label, b.max_age, b.oa] for b in data.histogram],
    )


# --- journals ---------------------------------------------------------------


def _journal_agg_stmt(institution: Institution, filters: CitedFilters, unit: str) -> Any:
    """Per-source aggregates. Columns: 0 sid, 1 issn_l, 2 name,
    3 source_type, 4 pid, 5 pname, 6 imprint id, 7 iname, 8 journal
    issn, 9 refs, 10 needs, 11 in_deal, 12.. OA, 19 authors,
    20 breadth (distinct citing works)."""
    sid = func.coalesce(_F.source_id, "none")
    jname = _journal_name_expr()
    stmt = select(
        sid,
        Journal.issn_l,
        jname,
        _F.source_type,
        _F.top_publisher_id,
        _publisher_name_expr(),
        _F.journal_issn_l,
        unit_count(unit, author_joined=True),
        unit_count(unit, need_condition(filters), author_joined=True),
        unit_count(unit, _F.deal_id.is_not(None), author_joined=True),
        *oa_split_counts(unit, author_joined=True),
        func.count(distinct(AuthorWork.author_pure_uuid)),
        func.count(distinct(_F.pure_uuid)),
    ).select_from(CitedReferenceFact)
    stmt = stmt.outerjoin(Journal, Journal.openalex_id == _F.source_id)
    stmt = stmt.outerjoin(CitedWork, CitedWork.w_id == _F.cited_w_id)
    stmt = stmt.outerjoin(OpenalexPublisher, OpenalexPublisher.openalex_id == _F.top_publisher_id)
    stmt = _join_authors(stmt, institution)
    stmt = stmt.where(*conditions(institution, filters))
    return stmt.group_by(
        sid,
        Journal.issn_l,
        jname,
        _F.source_type,
        _F.top_publisher_id,
        _publisher_name_expr(),
        _F.journal_issn_l,
    )


async def _journal_bundle(
    session: AsyncSession, institution: Institution, filters: CitedFilters, unit: str
) -> dict[str, Any]:
    """Everything one journals answer needs. Aggregates ride on the
    author join (citing_authors + breadth), so refs dedupes rows."""
    sid = func.coalesce(_F.source_id, "none").label("sid")
    age_sq = _rows_sq(institution, filters, (sid, _F.pure_uuid, _F.cited_w_id, _F.age_years))
    medians = select(
        age_sq.c.sid,
        func.percentile_cont(0.5).within_group(age_sq.c.age_years.asc()),
    ).where(age_sq.c.age_years.is_not(None))
    medians = medians.group_by(age_sq.c.sid)

    async def _q_agg(own: AsyncSession) -> list[Any]:
        return (await own.execute(_journal_agg_stmt(institution, filters, unit))).all()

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

    agg_rows, medians_map, year_totals, series, deals, totals = await together(
        session,
        [
            lambda own: _q_agg(own),
            lambda own: _q_medians(own),
            lambda own: _q_years(own),
            lambda own: _q_series(own),
            lambda own: _q_deals(own),
            lambda own: _q_total(own),
        ],
    )
    return {
        "agg_rows": agg_rows,
        "medians": medians_map,
        "years": sorted(year_totals),
        "series": series,
        "deals": deals,
        "total": int(totals[0] or 0),
    }


def _journal_rows(bundle: dict[str, Any]) -> list[CitedJournalRow]:
    total = bundle["total"]
    years: list[int] = bundle["years"]
    rows = []
    for row in bundle["agg_rows"]:
        sid = row[0]
        refs = int(row[7] or 0)
        needs = int(row[8] or 0)
        in_deal = int(row[9] or 0)
        built = CitedJournalRow(
            source_id=sid,
            issn_l=row[1],
            name=row[2],
            source_type=row[3],
            publisher_id=row[4],
            publisher_name=row[5] if row[4] is not None else None,
            references=refs,
            share=_ratio(refs, total),
            needs_access=needs,
            needs_access_share=_ratio(needs, refs),
            oa=_oa_split(row, 10),
            in_deal=in_deal,
            in_deal_share=_ratio(in_deal, refs),
            deal=_best_deal(bundle["deals"].get(row[6], [])) if row[6] else None,
            citing_authors=int(row[10 + _OA_N] or 0),
            median_age=_as_float(bundle["medians"].get(sid)),
            trend=_trend(years, bundle["series"].get(sid, {})),
            in_app=row[1] is not None,
        )
        built._breadth = int(row[10 + _OA_N + 1] or 0)
        rows.append(built)
    return rows


def _order_journals(rows: list[CitedJournalRow], sort: str, direction: str | None) -> None:
    _order_rows(
        rows,
        sort,
        direction,
        {
            "needs": lambda r: r.needs_access,
            "references": lambda r: r.references,
            "share": lambda r: r.share,
            "deal": lambda r: r.in_deal,
            "breadth": lambda r: getattr(r, "_breadth", 0),
            "age": lambda r: r.median_age,
            "name": lambda r: r.name,
        },
        lambda r: r.name,
        lambda r: r.source_id == "none",
    )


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
    epoch = await cache_epoch(session)
    key = ("cited_journals", institution.id, filters, unit, sort, direction, epoch)
    hit = cache_get(FACET_CACHE, key, SNAPSHOT_TTL)
    if hit is None:
        rows = _journal_rows(await _journal_bundle(session, institution, filters, unit))
        hit = CitedJournalsResponse(total=len(rows), rows=rows)
        cache_put(FACET_CACHE, key, hit)
    _order_journals(hit.rows, sort, direction)
    return CitedJournalsResponse(total=hit.total, rows=hit.rows[offset : offset + limit])


async def journals_csv(
    session: AsyncSession,
    institution: Institution,
    filters: CitedFilters,
    *,
    unit: str,
) -> StreamingResponse:
    rows = _journal_rows(await _journal_bundle(session, institution, filters, unit))
    _order_journals(rows, "needs", "desc")
    return _csv_of(rows, CitedJournalRow, institution, "cited-journals")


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

#: Statement column indexes of the _WORK_FIELDS values.
_WORK_CELLS = (*range(13), 14, 15, 16)


def _work_agg_stmt(institution: Institution, filters: CitedFilters, unit: str) -> Any:
    """Per cited work. Columns: 0 w_id, 1 doi, 2 title, 3 pub year,
    4 work type, 5 source id, 6 source name, 7 pid, 8 pname, 9 oa,
    10 oa url, 11 best license, 12 primary license, 13 cited_by,
    14 citing_works, 15 citing_authors, 16 is_own, 17 refs."""
    stmt = select(
        _F.cited_w_id,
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
        func.count(distinct(_F.pure_uuid)),
        func.count(distinct(AuthorWork.author_pure_uuid)),
        func.bool_or(_F.cited_is_own),
        unit_count(unit, author_joined=True),
    ).select_from(CitedReferenceFact)
    stmt = stmt.join(CitedWork, CitedWork.w_id == _F.cited_w_id)
    stmt = stmt.outerjoin(
        OpenalexPublisher, OpenalexPublisher.openalex_id == CitedWork.top_publisher_id
    )
    stmt = _join_authors(stmt, institution)
    stmt = stmt.where(*conditions(institution, filters))
    return stmt.group_by(
        _F.cited_w_id,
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
    )


def _work_ordered(stmt: Any, sort: str, direction: str | None) -> Any:
    direction = direction or "desc"
    order_col: Any = {
        "citing_works": 14,
        "cited": 17,
        "year": CitedWork.publication_year,
        "cited_by": CitedWork.cited_by_count,
    }[sort]
    if isinstance(order_col, int):
        order_col = stmt.selected_columns[order_col]
    term = order_col.desc().nulls_last() if direction == "desc" else order_col.asc().nulls_last()
    return stmt.order_by(term, _F.cited_w_id.asc())


def _work_row(row: Any) -> CitedWorkRow:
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
        citing_authors=int(values[15] or 0),
        is_own=bool(values[16]),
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
) -> CitedWorksResponse:
    epoch = await cache_epoch(session)
    key = ("cited_works", institution.id, filters, unit, sort, direction, offset, limit, epoch)
    hit = cache_get(FACET_CACHE, key, SNAPSHOT_TTL)
    if hit is not None:
        return hit

    stmt = _work_agg_stmt(institution, filters, unit)
    count_stmt = _join_authors(select(func.count(distinct(_F.cited_w_id))), institution).where(
        *conditions(institution, filters)
    )
    total = int(await session.scalar(count_stmt) or 0)
    paged = _work_ordered(stmt, sort, direction).offset(offset).limit(limit)
    rows = [_work_row(row) for row in (await session.execute(paged)).all()]
    built = CitedWorksResponse(total=total, rows=rows)
    cache_put(FACET_CACHE, key, built)
    return built


async def works_csv(
    session: AsyncSession,
    institution: Institution,
    filters: CitedFilters,
    *,
    unit: str,
) -> StreamingResponse:
    """Every filtered cited work, streamed from a server-side cursor."""
    stmt = _work_agg_stmt(institution, filters, unit)
    stmt = _work_ordered(stmt, "citing_works", "desc")

    def _line(row: Any) -> list[Any]:
        values = list(row)
        return [values[i] for i in _WORK_CELLS]

    lines = await csv_stream(session, stmt, _line)
    return csv_response(
        f"{safe_filename(institution.code or 'cited')}-cited-works.csv",
        lines,
        list(_WORK_FIELDS),
    )
