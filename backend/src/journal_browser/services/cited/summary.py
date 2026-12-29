"""Cited-works summary endpoint and harvest coverage snapshot."""

import dataclasses
from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import Any

from sqlalchemy import BigInteger, and_, distinct, func, literal, select
from sqlalchemy import cast as sql_cast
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
    OpenalexPublisher,
    Work,
    WorkIdentity,
    WorkReference,
)
from ...queries import cache_epoch
from ...schemas import (
    CitedAccessKind,
    CitedCoverage,
    CitedFacets,
    CitedSummaryResponse,
    CitedTotals,
    CitedUnit,
    CitedYearRange,
    FacetCount,
)
from ..cache import FACET_CACHE, SNAPSHOT_CACHE, SNAPSHOT_TTL, cache_build, cache_build_stale
from ..concurrency import together
from . import facets as cited_facets
from .common import (
    _F,
    _author_pairs_sq,
    _oa_split,
    _ratio,
    _rollup_totals_stmt,
    _totals_stmt,
    _unit_counts_stmt,
    _unit_rows_sq,
)
from .filters import (
    CitedFilters,
    can_use_rollup,
    conditions,
    covered_need_condition,
    last_complete_citing_year,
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

    async def _q_lists(own: AsyncSession) -> tuple[int, int, int, int, int, int]:
        """Citing works by the source of their reference list (OpenAlex,
        the article's own JATS list), and the works without one by state:
        read and empty, unreadable, not asked. Per Pure work: the max
        over its W-ids, so a null on one row never hides another's list."""
        per_work = (
            select(
                CitingWorkRef.pure_uuid,
                func.max(CitingWorkRef.refs_count).label("openalex"),
                func.max(CitingWorkRef.jats_refs_count).label("jats"),
                func.max(CitingWorkRef.jats_refs_reason).label("reason"),
            )
            .where(CitingWorkRef.institution_id == institution.id)
            .group_by(CitingWorkRef.pure_uuid)
            .subquery()
        )
        openalex, jats, reason = per_work.c.openalex, per_work.c.jats, per_work.c.reason
        no_list = and_(func.coalesce(openalex, 0) == 0, func.coalesce(jats, 0) == 0)
        row = (
            await own.execute(
                select(
                    func.count().filter(openalex > 0),
                    func.count().filter(jats > 0),
                    func.count().filter(and_(openalex > 0, jats > 0)),
                    func.count().filter(and_(no_list, jats == 0)),
                    func.count().filter(and_(no_list, reason.is_not(None))),
                    func.count().filter(and_(no_list, jats.is_(None), reason.is_(None))),
                )
            )
        ).one()
        return (
            int(row[0] or 0),
            int(row[1] or 0),
            int(row[2] or 0),
            int(row[3] or 0),
            int(row[4] or 0),
            int(row[5] or 0),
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
        (openalex_lists, jats_lists, both_lists, empty, unreadable, not_asked),
        (pending, failed),
        (cited_total, cited_fetched, fetched_at),
    ) = await together(
        session,
        [
            lambda own: _q_pure(own),
            lambda own: _q_matched(own),
            lambda own: _q_with_refs(own),
            lambda own: _q_lists(own),
            lambda own: _q_ref_status(own),
            lambda own: _q_cited_queue(own),
        ],
    )
    return CitedCoverage(
        from_year=from_year,
        pure_works=pure,
        matched_works=matched,
        citing_works_with_refs=with_refs,
        lists_from_openalex=openalex_lists,
        lists_from_jats=jats_lists,
        lists_from_both=both_lists,
        refs_empty=empty,
        refs_unreadable=unreadable,
        refs_not_asked=not_asked,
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
    """Count distinct citing authors across filtered facts: one row per
    filtered citing work, joined to the institution's (work, author) pairs."""
    sq = _unit_rows_sq(conditions(institution, filters), "authors", [])
    pairs = _author_pairs_sq(institution)
    stmt = select(func.count(distinct(pairs.c.author))).select_from(sq)
    stmt = stmt.join(pairs, pairs.c.work == sq.c.key)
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


#: A bigint bitmask spans 62 years; wider citing-year windows stay on the
#: direct SQL path.
_MAX_MASK_SPAN = 61

#: The facet dims served from the rollup, in FACETS order.
_ROLLUP_FACET_DIMS = (
    "pub",
    "imprint",
    "stype",
    "wtype",
    "oa",
    "lic",
    "field",
    "deal",
    "read",
    "lang",
    "ctype",
)


def _is_default_cited_summary(filters: CitedFilters, unit: str) -> bool:
    """True when `unit` is references and every filter except year_range is
    at its default, so the summary can be sliced from the per-year index.
    Checks emptiness rather than `is None` because the HTTP router builds
    unset multi-value filters as empty tuples."""
    return (
        unit == "references"
        and filters.level == "faculty"
        and not filters.units
        and not filters.kinds
        and not filters.ctypes
        and not filters.pubs
        and not filters.imprints
        and not filters.sources
        and not filters.stypes
        and not filters.wtypes
        and filters.pub_years is None
        and filters.ages is None
        and not filters.oa
        and not filters.lics
        and not filters.fields
        and filters.deal is None
        and filters.read is None
        and not filters.langs
        and filters.clean
        and filters.own == "include"
        and filters.need == ("closed",)
        and not filters.fetched
    )


@dataclasses.dataclass(slots=True)
class _YearlySummaryIndex:
    """Per-citing-year aggregates behind the default summary request, built
    once per harvest epoch. Distinct counts ride as year bitmasks so a
    cited work, author or publisher cited in several years deduplicates
    exactly like COUNT(DISTINCT) over the sliced range."""

    base_year: int
    min_year: int
    max_year: int
    #: year -> the exact 13 columns of _rollup_totals_stmt.
    totals: dict[int, tuple[int, ...]]
    #: year -> kind ("unknown" for NULL) -> (references, needs, covered).
    access: dict[int, dict[str, tuple[int, int, int]]]
    #: year -> distinct citing works.
    citing_works: dict[int, int]
    #: (year bitmask since base_year, cited works / authors / publishers).
    cited_work_masks: list[tuple[int, int]]
    citing_author_masks: list[tuple[int, int]]
    publisher_masks: list[tuple[int, int]]
    #: dim -> year -> [(value, label, references)] for the 11 rollup facets.
    rollup_facets: dict[str, dict[int, list[tuple[str, str, int]]]]
    #: year -> [(unit, references)].
    units: dict[int, list[tuple[str, int]]]
    #: year -> [(source id or "none", label, references)].
    src: dict[int, list[tuple[str, str, int]]]


def _mask_expr(year_column: Any, base_year: int) -> Any:
    """One bigint bit per citing year, bit_or-able in SQL."""
    return sql_cast(literal(1), BigInteger).op("<<")(year_column - base_year)


async def _yearly_summary_index(
    session: AsyncSession, institution: Institution
) -> _YearlySummaryIndex | None:
    """The index for `institution`, or None without facts (or when the
    citing-year span outgrows the bitmask); built once per harvest epoch
    under the cache's single-flight lock."""
    epoch = await cache_epoch(session)
    return await cache_build(
        SNAPSHOT_CACHE,
        ("cited_summary_yearly_v2", institution.id, epoch),
        SNAPSHOT_TTL,
        lambda: _build_yearly_summary_index(session, institution),
    )


async def _build_yearly_summary_index(
    session: AsyncSession, institution: Institution
) -> _YearlySummaryIndex | None:
    r = CitedReferenceRollup
    min_year, max_year = (
        await session.execute(
            select(func.min(_F.citing_year), func.max(_F.citing_year)).where(
                _F.institution_id == institution.id
            )
        )
    ).one()
    if min_year is None or max_year is None or int(max_year) - int(min_year) > _MAX_MASK_SPAN:
        return None
    base = int(min_year)
    all_filters = CitedFilters(year_range=(base, int(max_year)))
    fact_conds = conditions(institution, all_filters)
    rollup_conds = rollup_conditions(institution, all_filters)

    async def q_totals(own: AsyncSession) -> dict[int, tuple[int, ...]]:
        stmt = (
            _rollup_totals_stmt(institution, all_filters)
            .add_columns(r.citing_year)
            .group_by(r.citing_year)
        )
        rows = await own.execute(stmt)
        return {int(row[-1]): tuple(int(v or 0) for v in row[:-1]) for row in rows}

    async def q_access(own: AsyncSession) -> dict[int, dict[str, tuple[int, int, int]]]:
        stmt = (
            select(
                r.kind,
                r.citing_year,
                rollup_count(),
                rollup_count(rollup_need_condition(all_filters)),
                rollup_count(rollup_covered_need_condition(all_filters)),
            )
            .where(*rollup_conds)
            .group_by(r.kind, r.citing_year)
        )
        out: dict[int, dict[str, tuple[int, int, int]]] = {}
        for kind, year, refs, needs, covered in await own.execute(stmt):
            out.setdefault(int(year), {})["unknown" if kind is None else str(kind)] = (
                int(refs or 0),
                int(needs or 0),
                int(covered or 0),
            )
        return out

    async def q_citing_works(own: AsyncSession) -> dict[int, int]:
        stmt = (
            select(_F.citing_year, func.count(distinct(_F.pure_uuid)))
            .where(*fact_conds)
            .group_by(_F.citing_year)
        )
        return {int(year): int(count) for year, count in await own.execute(stmt)}

    async def _mask_counts(own: AsyncSession, grouped: Any) -> list[tuple[int, int]]:
        m = grouped.subquery()
        rows = await own.execute(select(m.c.mask, func.count()).group_by(m.c.mask))
        return [(int(mask), int(count)) for mask, count in rows]

    async def q_cited_work_masks(own: AsyncSession) -> list[tuple[int, int]]:
        grouped = (
            select(func.bit_or(_mask_expr(_F.citing_year, base)).label("mask"))
            .where(*fact_conds)
            .group_by(func.coalesce(_F.resolved_w_id, _F.cited_w_id))
        )
        return await _mask_counts(own, grouped)

    async def q_citing_author_masks(own: AsyncSession) -> list[tuple[int, int]]:
        facts = select(_F.pure_uuid, _F.citing_year).where(*fact_conds).distinct().subquery()
        grouped = (
            select(func.bit_or(_mask_expr(facts.c.citing_year, base)).label("mask"))
            .select_from(facts)
            .join(
                AuthorWork,
                and_(
                    AuthorWork.institution_id == institution.id,
                    AuthorWork.work_pure_uuid == facts.c.pure_uuid,
                ),
            )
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
            .group_by(Author.pure_uuid)
        )
        return await _mask_counts(own, grouped)

    async def q_publisher_masks(own: AsyncSession) -> list[tuple[int, int]]:
        grouped = (
            select(func.bit_or(_mask_expr(r.citing_year, base)).label("mask"))
            .where(
                *rollup_conds,
                r.top_publisher_id.is_not(None),
                r.top_publisher_id != NO_PUBLISHER_ID,
            )
            .group_by(r.top_publisher_id)
        )
        return await _mask_counts(own, grouped)

    def q_rollup_facet(dim: str):
        async def run(own: AsyncSession) -> dict[int, list[tuple[str, str, int]]]:
            value = func.coalesce(cited_facets._rollup_value_expr(dim), "none")
            label = cited_facets._rollup_label_expr(dim, value)
            stmt = select(
                r.citing_year,
                value.label("value"),
                label.label("label"),
                func.sum(r.ref_count),
            ).select_from(r)
            if dim == "pub":
                stmt = stmt.outerjoin(
                    OpenalexPublisher, OpenalexPublisher.openalex_id == r.top_publisher_id
                )
            elif dim == "imprint":
                stmt = stmt.outerjoin(
                    OpenalexPublisher, OpenalexPublisher.openalex_id == r.host_org_id
                )
            out: dict[int, list[tuple[str, str, int]]] = {}
            rows = await own.execute(
                stmt.where(*rollup_conditions(institution, all_filters, drop=dim)).group_by(
                    r.citing_year, value, label
                )
            )
            for year, row_value, row_label, count in rows:
                out.setdefault(int(year), []).append(
                    (str(row_value), str(row_label), int(count or 0))
                )
            return out

        return run

    async def q_units(own: AsyncSession) -> dict[int, list[tuple[str, int]]]:
        pairs = cited_facets._units_pairs_sq(institution, all_filters)
        uval = func.coalesce(pairs.c.uv, "none")
        stmt = (
            select(_F.citing_year, uval.label("value"), func.count())
            .select_from(_F)
            .outerjoin(pairs, pairs.c.pure_uuid == _F.pure_uuid)
            .where(*conditions(institution, all_filters, drop="units"))
            .group_by(_F.citing_year, uval)
        )
        out: dict[int, list[tuple[str, int]]] = {}
        for year, value, count in await own.execute(stmt):
            out.setdefault(int(year), []).append((str(value), int(count)))
        return out

    async def q_src(own: AsyncSession) -> dict[int, list[tuple[str, str, int]]]:
        """(year, source id, resolved label, references) matching
        cited_facets' coalesce(journal title, cited-work name, value)."""
        cw = cited_facets._cw_name_sq()
        jn = cited_facets._journal_title_sq(fact_conds)
        value = func.coalesce(_F.source_id, "none")
        label = func.coalesce(jn.c.title, cw.c.source_name, value)
        stmt = (
            select(
                _F.citing_year,
                value.label("value"),
                label.label("label"),
                func.count(),
            )
            .select_from(_F)
            .outerjoin(jn, jn.c.openalex_id == _F.source_id)
            .outerjoin(cw, cw.c.w_id == _F.cited_w_id)
            .where(*fact_conds)
            .group_by(_F.citing_year, value, label)
        )
        out: dict[int, list[tuple[str, str, int]]] = {}
        for year, row_value, row_label, count in await own.execute(stmt):
            out.setdefault(int(year), []).append((str(row_value), str(row_label), int(count)))
        return out

    (
        totals,
        access,
        citing_works,
        cited_work_masks,
        citing_author_masks,
        publisher_masks,
        *facet_maps,
        units,
        src,
    ) = await together(
        session,
        [
            q_totals,
            q_access,
            q_citing_works,
            q_cited_work_masks,
            q_citing_author_masks,
            q_publisher_masks,
            *(q_rollup_facet(dim) for dim in _ROLLUP_FACET_DIMS),
            q_units,
            q_src,
        ],
    )
    return _YearlySummaryIndex(
        base_year=base,
        min_year=base,
        max_year=int(max_year),
        totals=totals,
        access=access,
        citing_works=citing_works,
        cited_work_masks=cited_work_masks,
        citing_author_masks=citing_author_masks,
        publisher_masks=publisher_masks,
        rollup_facets=dict(zip(_ROLLUP_FACET_DIMS, facet_maps, strict=True)),
        units=units,
        src=src,
    )


def _facets_from_counts(rows: list[tuple[str, str, int]]) -> list[FacetCount]:
    """facet_counts() on pre-counted (value, label, references) rows: count
    descending, value ascending, top FACET_CAP, then one entry per label."""
    out: list[FacetCount] = []
    seen: set[str] = set()
    ranked = sorted(rows, key=lambda row: (-row[2], row[0], row[1]))[: cited_facets.FACET_CAP]
    for value, label, count in ranked:
        if label in seen:
            continue
        seen.add(label)
        out.append(FacetCount(value=value, label=label, count=count))
    return out


async def _summary_from_yearly_index(
    session: AsyncSession,
    institution: Institution,
    filters: CitedFilters,
    unit: CitedUnit,
) -> dict[str, Any] | None:
    """The default summary sliced out of the per-year index, or None when
    the institution has no usable index. Empty or inverted ranges come back
    as all zeros with the real year range, like _summary_rest."""
    index = await _yearly_summary_index(session, institution)
    if index is None:
        return None
    lo, hi = filters.year_range
    start = max(lo, index.base_year)
    end = min(hi, index.max_year)
    years = list(range(start, end + 1)) if start <= end else []
    year_mask = 0
    for year in years:
        year_mask |= 1 << (year - index.base_year)

    totals = [0] * 13
    for year in years:
        row = index.totals.get(year)
        if row is not None:
            for column, value in enumerate(row):
                totals[column] += value

    cited_works = sum(count for mask, count in index.cited_work_masks if mask & year_mask)
    publishers = sum(count for mask, count in index.publisher_masks if mask & year_mask)
    citing_authors = sum(count for mask, count in index.citing_author_masks if mask & year_mask)
    citing_works = sum(index.citing_works.get(year, 0) for year in years)

    per_kind: dict[str, tuple[int, int, int]] = {}
    for year in years:
        for kind, counts in index.access.get(year, {}).items():
            refs, needs, covered = per_kind.get(kind, (0, 0, 0))
            per_kind[kind] = (refs + counts[0], needs + counts[1], covered + counts[2])
    access = _access_kinds(
        [(None if kind == "unknown" else kind, *counts) for kind, counts in per_kind.items()]
    )

    facets: dict[str, list[FacetCount]] = {}
    for dim, per_year in index.rollup_facets.items():
        merged: dict[tuple[str, str], int] = {}
        for year in years:
            for value, label, count in per_year.get(year, ()):
                merged[(value, label)] = merged.get((value, label), 0) + count
        facets[dim] = _facets_from_counts(
            [(value, label, count) for (value, label), count in merged.items()]
        )
    units: dict[str, int] = {}
    for year in years:
        for value, count in index.units.get(year, ()):
            units[value] = units.get(value, 0) + count
    facets["units"] = _facets_from_counts([(value, value, count) for value, count in units.items()])
    merged_src: dict[tuple[str, str], int] = {}
    for year in years:
        for value, label, count in index.src.get(year, ()):
            merged_src[(value, label)] = merged_src.get((value, label), 0) + count
    facets["src"] = _facets_from_counts(
        [(value, label, count) for (value, label), count in merged_src.items()]
    )

    count = totals[0]
    needs_access_covered = totals[10]
    needs_access_uncovered = totals[11]
    in_read = totals[12]
    return {
        "totals": CitedTotals(
            unit=unit,
            count=count,
            cited_works=cited_works,
            citing_works=citing_works,
            needs_access=totals[1],
            needs_access_share=_ratio(totals[1], count),
            needs_access_covered=needs_access_covered,
            needs_access_uncovered=needs_access_uncovered,
            needs_access_uncovered_share=_ratio(needs_access_uncovered, count),
            in_deal=totals[2],
            in_deal_share=_ratio(totals[2], count),
            in_read=in_read,
            in_read_share=_ratio(in_read, count),
            oa=_oa_split(totals, 3),
            citing_authors=citing_authors,
            publishers=publishers,
        ),
        "year_range": CitedYearRange(
            min=index.min_year, max=index.max_year, complete_max=last_complete_citing_year()
        ),
        "facets": CitedFacets(**facets),
        "access": access,
        "unit_coverage": None,
    }


def _access_stmt(institution: Institution, filters: CitedFilters, unit: str):
    """Per kind: references, needs access, read coverage, uncovered, in
    one grouped query, rollup-backed when the selection allows it. NULL
    kind reads as unknown."""
    covered = (
        rollup_covered_need_condition(filters)
        if can_use_rollup(filters, unit)
        else covered_need_condition(filters)
    )
    if can_use_rollup(filters, unit):
        r = CitedReferenceRollup
        group = r.kind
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
    if unit != "references":
        flag_conds = [None, need_condition(filters), covered_need_condition(filters)]
        sq = _unit_rows_sq(conditions(institution, filters), unit, flag_conds, _F.kind)
        return _unit_counts_stmt(sq, flag_conds, unit, institution, sq.c.kind).order_by(sq.c.kind)
    group = _F.kind
    fact_covered = covered_need_condition(filters)
    return (
        select(
            group,
            unit_count(unit),
            unit_count(unit, need_condition(filters)),
            unit_count(unit, fact_covered),
        )
        .where(*conditions(institution, filters))
        .group_by(group)
        .order_by(group)
    )


async def _access_rows(
    own: AsyncSession, institution: Institution, filters: CitedFilters, unit: str
) -> list[Any]:
    return list((await own.execute(_access_stmt(institution, filters, unit))).all())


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
        # One pass over the facts, one hash table per count. As separate
        # scalar subqueries each count read the facts again: 26 to 92 s
        # for UT when the pages were not in shared buffers, 1.4 to 2.7 s
        # here.
        use_rollup = can_use_rollup(filters, unit)
        keys = {
            "cited": func.coalesce(_F.resolved_w_id, _F.cited_w_id),
            "citing": _F.pure_uuid,
        }
        if not use_rollup:
            keys["publisher"] = _F.top_publisher_id
        grouped = (
            select(*(key.label(name) for name, key in keys.items()))
            .where(*conds)
            .group_by(func.grouping_sets(*keys.values()))
            .subquery()
        )
        if use_rollup:
            rollup_pub = CitedReferenceRollup.top_publisher_id
            by_pub = (
                select(rollup_pub)
                .where(
                    *rollup_conditions(institution, filters),
                    rollup_pub.is_not(None),
                    rollup_pub != NO_PUBLISHER_ID,
                )
                .group_by(rollup_pub)
                .subquery()
            )
            publishers = select(func.count()).select_from(by_pub).scalar_subquery()
        else:
            publishers = func.count(grouped.c.publisher).filter(
                grouped.c.publisher != NO_PUBLISHER_ID
            )
        row = (
            await own.execute(
                select(func.count(grouped.c.cited), publishers, func.count(grouped.c.citing))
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
        unit_coverage,
        *facet_rows,
    ) = await together(
        session,
        [
            lambda own: _q_totals(own),
            lambda own: _q_counts(own),
            lambda own: _q_years(own),
            lambda own: _citing_authors(own, institution, filters),
            lambda own: _access_rows(own, institution, filters, unit),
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
        "year_range": CitedYearRange(
            min=years[0], max=years[1], complete_max=last_complete_citing_year()
        ),
        "facets": facets,
        "access": _access_kinds(access_rows),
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

    async def build_parts() -> dict[str, Any]:
        if _is_default_cited_summary(filters, unit):
            fast = await _summary_from_yearly_index(session, institution, filters, unit)
            if fast is not None:
                return fast
        return await _summary_rest(session, institution, filters, unit)

    parts = await cache_build(
        FACET_CACHE,
        ("cited_summary_rest", institution.id, filters, unit, last_complete_citing_year(), epoch),
        SNAPSHOT_TTL,
        build_parts,
    )
    return CitedSummaryResponse(coverage=coverage, **parts)
