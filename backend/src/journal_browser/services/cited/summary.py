"""Cited-works summary endpoint and harvest coverage snapshot."""

from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import Any

from sqlalchemy import and_, distinct, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...config import get_settings
from ...models import (
    NO_PUBLISHER_ID,
    Author,
    AuthorWork,
    CitedReferenceRollup,
    CitedWork,
    CitedWorkUnit,
    CitingWorkRef,
    Institution,
    Work,
    WorkIdentity,
    WorkReference,
)
from ...queries import cache_epoch
from ...schemas import (
    CitedAccessByYear,
    CitedAccessKind,
    CitedCoverage,
    CitedFacets,
    CitedSummaryResponse,
    CitedTotals,
    CitedUnit,
    CitedYearRange,
)
from ..cache import FACET_CACHE, SNAPSHOT_TTL, cache_build, cache_build_stale
from ..concurrency import together
from . import facets as cited_facets
from .common import _F, _join_authors, _oa_split, _ratio, _rollup_totals_stmt, _totals_stmt
from .filters import (
    CitedFilters,
    can_use_rollup,
    conditions,
    covered_need_condition,
    need_condition,
    rollup_conditions,
    rollup_count,
    rollup_covered_need_condition,
    rollup_need_condition,
    unit_count,
)

#: Display order of the access block: serial first, unknown last.
KIND_ORDER = ("serial", "book", "repository", "unknown")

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
    "read",
    "lang",
    "ctype",
    "units",
)

#: Lifetime of the summary's coverage block, short so "fetched N of M"
#: advances while the metadata backfill runs.
COVERAGE_TTL = 300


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
    """Count distinct citing authors across filtered facts."""
    ac = and_(
        Author.institution_id == AuthorWork.institution_id,
        Author.pure_uuid == AuthorWork.author_pure_uuid,
        *([Author.confirmed.is_(True)] if institution.require_confirmed_affiliation else []),
    )
    works = (
        select(_F.pure_uuid)
        .where(*conditions(institution, filters))
        .distinct()
        .offset(0)
        .subquery()
    )
    stmt = (
        select(func.count(distinct(Author.pure_uuid)))
        .select_from(works)
        .join(AuthorWork, AuthorWork.work_pure_uuid == works.c.pure_uuid)
        .join(Author, ac)
        .where(AuthorWork.institution_id == institution.id)
    )
    return int(await session.scalar(stmt) or 0)


async def _unit_coverage(
    session: AsyncSession, institution: Institution, filters: CitedFilters
) -> float | None:
    """Share of citing works with any cited_work_units row at the
    filter's level, units filter dropped (the affiliation coverage the
    data-quality panel shows); None without a units selection."""
    if not filters.units:
        return None
    inst_filters = replace(filters, units=None)
    conds = conditions(institution, inst_filters)
    unit_sq = (
        select(CitedWorkUnit.pure_uuid)
        .where(CitedWorkUnit.institution_id == institution.id, CitedWorkUnit.level == filters.level)
        .offset(0)
        .subquery()
    )
    row = (
        await session.execute(
            select(
                func.count(distinct(_F.pure_uuid)),
                func.count(distinct(_F.pure_uuid)).filter(
                    _F.pure_uuid.in_(select(unit_sq.c.pure_uuid))
                ),
            ).where(*conds)
        )
    ).one()
    total = int(row[0] or 0)
    return _ratio(row[1], total) if total else None


def _access_stmt(institution: Institution, filters: CitedFilters, unit: str, *, by_year: bool):
    """Per kind (or per citing year): references, needs access, read
    coverage, uncovered, in one grouped query, rollup-backed when the
    selection allows it. NULL kind reads as unknown."""
    covered = (
        rollup_covered_need_condition(filters)
        if can_use_rollup(filters, unit)
        else covered_need_condition(filters)
    )
    if can_use_rollup(filters, unit):
        r = CitedReferenceRollup
        group = r.citing_year if by_year else r.kind
        return (
            select(
                group,
                rollup_count(),
                rollup_count(rollup_need_condition(filters)),
                rollup_count(covered),
            )
            .where(*rollup_conditions(institution, filters))
            .group_by(group)
            .order_by(group)
        )
    group = _F.citing_year if by_year else _F.kind
    fact_covered = covered_need_condition(filters)
    join_authors = unit == "authors"
    stmt = (
        select(
            group,
            unit_count(unit, author_joined=join_authors),
            unit_count(unit, need_condition(filters), author_joined=join_authors),
            unit_count(unit, fact_covered, author_joined=join_authors),
        )
        .where(*conditions(institution, filters))
        .group_by(group)
        .order_by(group)
    )
    if join_authors:
        stmt = _join_authors(stmt, institution, filters)
    return stmt


async def _access_rows(
    own: AsyncSession, institution: Institution, filters: CitedFilters, unit: str, *, by_year: bool
) -> list[Any]:
    return list(
        (await own.execute(_access_stmt(institution, filters, unit, by_year=by_year))).all()
    )


def _access_kinds(rows: list[Any]) -> list[CitedAccessKind]:
    """The access block rows in KIND_ORDER; a kind with no rows in the
    selection stays out."""
    by_kind = {("unknown" if row[0] is None else row[0]): row for row in rows}
    return [
        CitedAccessKind(
            kind=kind,
            references=int(by_kind[kind][1] or 0),
            needs_access=int(by_kind[kind][2] or 0),
            read_covered=int(by_kind[kind][3] or 0),
            uncovered=int(by_kind[kind][2] or 0) - int(by_kind[kind][3] or 0),
        )
        for kind in KIND_ORDER
        if kind in by_kind
    ]


async def _summary_rest(
    session: AsyncSession, institution: Institution, filters: CitedFilters, unit: CitedUnit
) -> dict[str, Any]:
    """The blocks that depend on the filters: totals, year range, facets
    and the access rows, each in a query of its own."""

    async def _q_totals(own: AsyncSession) -> Any:
        stmt = (
            _rollup_totals_stmt(institution, filters)
            if can_use_rollup(filters, unit)
            else _totals_stmt(institution, filters, unit)
        )
        return (await own.execute(stmt)).one()

    async def _q_counts(own: AsyncSession) -> tuple[int, int, int]:
        conds = [*conditions(institution, filters)]
        cited_key = func.coalesce(_F.resolved_w_id, _F.cited_w_id)
        by_work = select(cited_key).where(*conds).group_by(cited_key).subquery()
        by_citing = select(_F.pure_uuid).where(*conds).group_by(_F.pure_uuid).subquery()
        if can_use_rollup(filters, unit):
            by_pub = (
                select(CitedReferenceRollup.top_publisher_id)
                .where(
                    *rollup_conditions(institution, filters),
                    CitedReferenceRollup.top_publisher_id.is_not(None),
                    CitedReferenceRollup.top_publisher_id != NO_PUBLISHER_ID,
                )
                .group_by(CitedReferenceRollup.top_publisher_id)
                .subquery()
            )
        else:
            by_pub = (
                select(_F.top_publisher_id)
                .where(
                    *conds,
                    _F.top_publisher_id.is_not(None),
                    _F.top_publisher_id != NO_PUBLISHER_ID,
                )
                .group_by(_F.top_publisher_id)
                .subquery()
            )
        row = (
            await own.execute(
                select(
                    select(func.count()).select_from(by_work).scalar_subquery(),
                    select(func.count()).select_from(by_pub).scalar_subquery(),
                    select(func.count()).select_from(by_citing).scalar_subquery(),
                )
            )
        ).one()
        return int(row[0] or 0), int(row[1] or 0), int(row[2] or 0)

    async def _q_years(own: AsyncSession) -> Any:
        return (
            await own.execute(
                select(func.min(_F.citing_year), func.max(_F.citing_year)).where(
                    _F.institution_id == institution.id
                )
            )
        ).one()

    (
        totals,
        (cited_works, publisher_count, citing_works),
        years,
        citing_authors,
        access_rows,
        access_by_year_rows,
        unit_coverage,
        *facet_rows,
    ) = await together(
        session,
        [
            lambda own: _q_totals(own),
            lambda own: _q_counts(own),
            lambda own: _q_years(own),
            lambda own: _citing_authors(own, institution, filters),
            lambda own: _access_rows(own, institution, filters, unit, by_year=False),
            lambda own: _access_rows(own, institution, filters, unit, by_year=True),
            lambda own: _unit_coverage(own, institution, filters),
            # Every facet is its own query in the same concurrent
            # batch: six grouped scans with the author join took
            # 13 s in a row.
            *(
                lambda own, dim=dim: cited_facets.facet_counts(own, institution, filters, dim, unit)
                for dim in FACETS
            ),
        ],
    )
    facets = CitedFacets(**dict(zip(FACETS, facet_rows, strict=True)))
    count = int(totals[0] or 0)
    needs_access_covered = int(totals[10] or 0)
    needs_access_uncovered = int(totals[11] or 0)
    in_read = int(totals[12] or 0)
    return {
        "totals": CitedTotals(
            unit=unit,
            count=count,
            cited_works=cited_works,
            citing_works=citing_works,
            needs_access=int(totals[1] or 0),
            needs_access_share=_ratio(totals[1], count),
            needs_access_covered=needs_access_covered,
            needs_access_uncovered=needs_access_uncovered,
            needs_access_uncovered_share=_ratio(needs_access_uncovered, count),
            in_deal=int(totals[2] or 0),
            in_deal_share=_ratio(totals[2], count),
            in_read=in_read,
            in_read_share=_ratio(in_read, count),
            oa=_oa_split(totals, 3),
            citing_authors=citing_authors,
            publishers=publisher_count,
        ),
        "year_range": CitedYearRange(min=years[0], max=years[1]),
        "facets": facets,
        "access": _access_kinds(access_rows),
        "access_by_year": [
            CitedAccessByYear(
                year=int(row[0]),
                needs_access=int(row[2] or 0),
                read_covered=int(row[3] or 0),
            )
            for row in sorted(access_by_year_rows, key=lambda r: int(r[0]))
        ],
        "unit_coverage": unit_coverage,
    }


def _coverage_factory(iid: int) -> Callable[[], Awaitable[CitedCoverage | None]]:
    """`_coverage` on a session of its own: a background rebuild outlives
    the request that scheduled it. None when the institution is gone."""

    async def _factory() -> CitedCoverage | None:
        from sqlalchemy.ext.asyncio import async_sessionmaker

        from ...db import get_engine

        async with async_sessionmaker(get_engine(), expire_on_commit=False)() as session:
            institution = await session.get(Institution, iid)
            if institution is None:
                return None
            return await _coverage(session, institution)

    return _factory


async def summary(
    session: AsyncSession, institution: Institution, filters: CitedFilters, unit: CitedUnit
) -> CitedSummaryResponse:
    """Summary totals, year range, facets, and harvest coverage."""
    epoch = await cache_epoch(session)
    # No epoch in the coverage key and a short TTL, so "fetched N of M"
    # advances while the metadata backfill runs, between project steps. An
    # expired block is answered once more while it rebuilds in the
    # background, so no visitor waits for that rebuild.
    coverage = await cache_build_stale(
        FACET_CACHE,
        ("cited_coverage", institution.id),
        COVERAGE_TTL,
        SNAPSHOT_TTL,
        _coverage_factory(institution.id),
    )
    parts = await cache_build(
        FACET_CACHE,
        ("cited_summary_rest", institution.id, filters, unit, epoch),
        SNAPSHOT_TTL,
        lambda: _summary_rest(session, institution, filters, unit),
    )
    return CitedSummaryResponse(coverage=coverage, **parts)
