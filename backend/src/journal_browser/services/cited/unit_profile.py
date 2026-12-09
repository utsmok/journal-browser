"""/cited/unit-profile: how one unit (faculty, group or institute) cites.

The selection is the standard filters with `units` set to the picked
unit at the requested level, so every condition (kind, OA, years, ...)
applies unchanged; the "university" comparisons drop the units filter.
All counts read `cited_reference_facts` (per-year medians and distinct
citing works need the facts; the rollup cannot serve them).
"""

from dataclasses import replace
from typing import Any

from sqlalchemy import distinct, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...models import CitedWork, Institution, Journal
from ...queries import cache_epoch
from ...schemas import (
    CitedMixPeriods,
    CitedMixRow,
    CitedMixSimilarityPoint,
    CitedUnitJournal,
    CitedUnitProfileResponse,
    CitedUnitProfileYear,
)
from ...schemas import CitedUnitLevel as UnitLevel
from ..cache import FACET_CACHE, SNAPSHOT_TTL, cache_build
from ..concurrency import together
from .common import _F, _OA_N, _cw_name_sq, _journal_title_sq, _oa_split, _ratio
from .filters import (
    CitedFilters,
    conditions,
    covered_need_condition,
    need_condition,
    oa_split_counts,
    parse_year_range,
    unit_count,
)

#: Journals listed per unit.
TOP_JOURNAL_CAP = 20
#: Journals listed in the mix-change table, by the size of their change.
MIX_CAP = 25


def _journal_name_sq(conds: list[Any]) -> Any:
    """(openalex_id, title, source_name) subqueries feeding the journal
    name expression, the journals.py pattern."""
    cw_sq = _cw_name_sq()
    jn_sq = _journal_title_sq(conds)
    return cw_sq, jn_sq, func.coalesce(jn_sq.c.title, cw_sq.c.source_name, _F.source_id)


def _year_rows_stmt(institution: Institution, filters: CitedFilters) -> Any:
    """Per citing year: references, citing works, needs, read coverage,
    OA split, median age. Columns: 0 year, 1 refs, 2 works, 3 needs,
    4 covered, 5.. OA, last median."""
    return (
        select(
            _F.citing_year,
            unit_count("references"),
            func.count(distinct(_F.pure_uuid)),
            unit_count("references", need_condition(filters)),
            unit_count("references", covered_need_condition(filters)),
            *oa_split_counts("references"),
            func.percentile_cont(0.5).within_group(_F.age_years.asc()),
        )
        .where(*conditions(institution, filters))
        .group_by(_F.citing_year)
        .offset(0)
    )


def _journal_rows_stmt(institution: Institution, filters: CitedFilters) -> Any:
    """Per source of the selection: references (0 source_id, 1 refs)."""
    sid = func.coalesce(_F.source_id, "none")
    return (
        select(sid, unit_count("references"))
        .where(*conditions(institution, filters))
        .group_by(sid)
        .offset(0)
    )


def _journal_names_stmt(institution: Institution, filters: CitedFilters) -> Any:
    """Per source: references and display name (0 source_id, 1 refs,
    2 name), capped to the top journals."""
    cw_sq, jn_sq, name = _journal_name_sq(conditions(institution, filters))
    sid = _F.source_id
    return (
        select(sid, unit_count("references"), name)
        .select_from(_F)
        .outerjoin(jn_sq, jn_sq.c.openalex_id == _F.source_id)
        .outerjoin(cw_sq, cw_sq.c.w_id == _F.cited_w_id)
        .where(*conditions(institution, filters), _F.source_id.is_not(None))
        .group_by(sid, name, _F.source_id)
        .order_by(unit_count("references").desc(), sid)
        .limit(TOP_JOURNAL_CAP)
        .offset(0)
    )


def _mix_rows(
    per_journal: dict[str, int],
    period_a: list[int],
    period_b: list[int],
    per_journal_year: dict[int, dict[str, int]],
    names: dict[str, str | None],
) -> list[CitedMixRow]:
    """Per journal: share of each period's references and the change."""
    refs_a = {j: sum(per_journal_year.get(y, {}).get(j, 0) for y in period_a) for j in per_journal}
    refs_b = {j: sum(per_journal_year.get(y, {}).get(j, 0) for y in period_b) for j in per_journal}
    total_a = sum(refs_a.values())
    total_b = sum(refs_b.values())
    rows = [
        CitedMixRow(
            source_id=j,
            name=names.get(j),
            share_a=_ratio(refs_a[j], total_a),
            share_b=_ratio(refs_b[j], total_b),
            change=_ratio(refs_b[j], total_b) - _ratio(refs_a[j], total_a),
        )
        for j in per_journal
        if refs_a[j] or refs_b[j]
    ]
    rows.sort(key=lambda r: abs(r.change), reverse=True)
    return rows[:MIX_CAP]


async def _source_names(
    session: AsyncSession, institution: Institution, ids: list[str]
) -> dict[str, str | None]:
    """Display names for source ids: the journals table first, then the
    source name stored on one cited work of that source. cited_works has
    no source_id index, so the fallback reaches it through the facts'
    source index and the cited_works primary key."""
    if not ids:
        return {}
    names: dict[str, str | None] = {
        str(r[0]): r[1]
        for r in await session.execute(
            select(Journal.openalex_id, Journal.title).where(Journal.openalex_id.in_(ids))
        )
    }
    missing = [i for i in ids if not names.get(i)]
    if missing:
        stmt = (
            select(_F.source_id, CitedWork.source_name)
            .distinct(_F.source_id)
            .join(CitedWork, CitedWork.w_id == _F.cited_w_id)
            .where(
                _F.institution_id == institution.id,
                _F.source_id.in_(missing),
                CitedWork.source_name.is_not(None),
            )
            .order_by(_F.source_id)
        )
        names.update({str(r[0]): r[1] for r in await session.execute(stmt)})
    return names


def _cosine(v1: dict[str, float], v2: dict[str, float]) -> float:
    keys = set(v1) | set(v2)
    dot = sum(v1.get(k, 0.0) * v2.get(k, 0.0) for k in keys)
    n1 = sum(x * x for x in v1.values()) ** 0.5
    n2 = sum(x * x for x in v2.values()) ** 0.5
    return dot / (n1 * n2) if n1 and n2 else 0.0


def _mix_similarity(
    years: list[int], per_journal_year: dict[int, dict[str, int]], year_total: dict[int, int]
) -> list[CitedMixSimilarityPoint]:
    """Cosine similarity of the journal share vectors of consecutive
    years; 1.0 for the first year (no predecessor)."""
    out: list[CitedMixSimilarityPoint] = []
    prev: dict[str, float] | None = None
    for year in years:
        refs = per_journal_year.get(year, {})
        total = year_total.get(year) or 0
        shares = {j: n / total for j, n in refs.items()} if total else {}
        out.append(
            CitedMixSimilarityPoint(
                year=year, similarity=1.0 if prev is None else _cosine(prev, shares)
            )
        )
        prev = shares
    return out


def _split_periods(years: list[int]) -> tuple[list[int], list[int]]:
    """First and second half of the citing years."""
    half = len(years) // 2
    if half == 0:
        return years, years
    return years[:half], years[half:]


def _unit_relative_share(
    refs: int, total_unit: int, refs_inst: int | None, total_inst: int
) -> float | None:
    """Journal share in the unit over journal share for the university;
    None below 20 unit references or without an institutional count."""
    if refs < 20 or not total_unit or not total_inst or not refs_inst:
        return None
    inst_share = _ratio(refs_inst, total_inst)
    return _ratio(refs, total_unit) / inst_share if inst_share else None


async def unit_profile(
    session: AsyncSession,
    institution: Institution,
    filters: CitedFilters,
    *,
    level: UnitLevel,
    unit: str,
    pa: str | None = None,
    pb: str | None = None,
) -> CitedUnitProfileResponse | None:
    """The unit's per-year profile, top journals and journal-mix change;
    None when the unit has no references in the selection."""
    scoped = replace(filters, level=level, units=(unit,))
    epoch = await cache_epoch(session)
    key = ("cited_unit_profile", institution.id, scoped, pa, pb, epoch)

    async def _build() -> CitedUnitProfileResponse | None:
        async def _q_year_rows(own: AsyncSession) -> list[Any]:
            return list((await own.execute(_year_rows_stmt(institution, scoped))).all())

        async def _q_journal_names(own: AsyncSession) -> list[Any]:
            return list((await own.execute(_journal_names_stmt(institution, scoped))).all())

        async def _q_per_journal_year(own: AsyncSession) -> dict[int, dict[str, int]]:
            # References without a source (missing metadata, mostly cited works
            # not fetched yet) say nothing about the journal mix.
            sid = _F.source_id
            stmt = (
                select(_F.citing_year, sid, unit_count("references"))
                .where(*conditions(institution, scoped), _F.source_id.is_not(None))
                .group_by(_F.citing_year, sid)
                .offset(0)
            )
            out: dict[int, dict[str, int]] = {}
            for year, sid, n in await own.execute(stmt):
                out.setdefault(int(year), {})[str(sid)] = int(n or 0)
            return out

        async def _q_inst(own: AsyncSession) -> tuple[dict[str, int], int]:
            """Per-source references and the total for the whole university,
            same filters minus the unit, for the relative-share column."""
            inst_filters = replace(scoped, units=None)
            rows = await own.execute(_journal_rows_stmt(institution, inst_filters))
            per_source = {str(r[0]): int(r[1] or 0) for r in rows}
            total_row = (
                await own.execute(
                    select(unit_count("references")).where(*conditions(institution, inst_filters))
                )
            ).one()
            return per_source, int(total_row[0] or 0)

        year_rows, top_rows, per_journal_year, inst_bundle = await together(
            session,
            [_q_year_rows, _q_journal_names, _q_per_journal_year, _q_inst],
        )
        if not year_rows:
            return None

        years = sorted(int(r[0]) for r in year_rows)
        year_by_year = {int(r[0]): r for r in year_rows}
        profile_years = [
            CitedUnitProfileYear(
                year=year,
                references=int(row[1] or 0),
                citing_works=int(row[2] or 0),
                refs_per_work=_ratio(row[1], row[2]),
                needs_access_share=_ratio(row[3], row[1]),
                read_covered_share=_ratio(row[4], row[3]),
                oa=_oa_split(row, 5),
                median_age=None if row[5 + _OA_N] is None else float(row[5 + _OA_N]),
            )
            for year, row in sorted(year_by_year.items())
        ]
        total_refs = sum(int(r[1] or 0) for r in year_rows)
        inst_refs, inst_total = inst_bundle
        top_journals = [
            CitedUnitJournal(
                source_id=str(row[0]),
                name=row[2],
                references=int(row[1] or 0),
                share=_ratio(row[1], total_refs),
                relative_share=_unit_relative_share(
                    int(row[1] or 0), total_refs, inst_refs.get(str(row[0])), inst_total
                ),
            )
            for row in top_rows
        ]
        a_years, b_years = _split_periods(years)
        pa_range, pb_range = parse_year_range(pa), parse_year_range(pb)
        if pa_range is not None:
            a_years = [y for y in years if pa_range[0] <= y <= pa_range[1]]
        if pb_range is not None:
            b_years = [y for y in years if pb_range[0] <= y <= pb_range[1]]
        names = {str(r[0]): r[2] for r in top_rows}
        per_journal: dict[str, int] = {}
        for per_year in per_journal_year.values():
            for j, n in per_year.items():
                per_journal[j] = per_journal.get(j, 0) + n
        mix = _mix_rows(per_journal, a_years, b_years, per_journal_year, names)
        unnamed = [r.source_id for r in mix if not r.name]
        if unnamed:
            resolved = await _source_names(session, institution, unnamed)
            for r in mix:
                if not r.name:
                    r.name = resolved.get(r.source_id)
        year_total = {y: sum(per.values()) for y, per in per_journal_year.items()}
        similarity = _mix_similarity(years, per_journal_year, year_total)
        return CitedUnitProfileResponse(
            level=level,
            unit=unit,
            years=profile_years,
            top_journals=top_journals,
            mix_periods=CitedMixPeriods(
                a_from=a_years[0] if a_years else years[0],
                a_to=a_years[-1] if a_years else years[-1],
                b_from=b_years[0] if b_years else years[-1],
                b_to=b_years[-1] if b_years else years[-1],
            ),
            mix=mix,
            mix_similarity=similarity,
        )

    return await cache_build(FACET_CACHE, key, SNAPSHOT_TTL, _build)
