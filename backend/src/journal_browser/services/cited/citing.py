"""UT citing works: the citing list, the harvest-coverage table behind
the references export's coverage sheet, and per-DOI match statuses for
the DOI paste box."""

from typing import Any

from sqlalchemy import and_, distinct, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...identifiers import normalize_doi
from ...models import (
    Author,
    AuthorWork,
    CitingWorkRef,
    Institution,
    Work,
)
from ...queries import cache_epoch, work_type_normalized
from ...schemas import (
    CitedCitingResponse,
    CitedCitingRow,
    CitedCoverageResponse,
    CitedCoverageRow,
    CitedDoiMatchResponse,
    CitedDoiMatchRow,
    CitedDoiStatus,
)
from ..cache import FACET_CACHE, SNAPSHOT_TTL, cache_fetch, cache_put
from .common import _F
from .filters import CitedFilters, conditions, qualifying_works

#: Sort keys the citing list accepts; default direction per key.
_CITING_SORTS = {"year": "desc", "references": "desc", "title": "asc"}


async def _faculty_map(
    session: AsyncSession, institution: Institution
) -> dict[str, tuple[str | None, str | None]]:
    """(faculties, groups) as '; '-joined distinct names per citing work.
    The author gate follows the institution's require_confirmed_
    affiliation, as author_joins does for the cited-works statements."""
    confirmed = [Author.confirmed.is_(True)] if institution.require_confirmed_affiliation else []
    author_cond = and_(
        Author.institution_id == AuthorWork.institution_id,
        Author.pure_uuid == AuthorWork.author_pure_uuid,
        *confirmed,
    )
    stmt = (
        select(
            AuthorWork.work_pure_uuid,
            func.string_agg(distinct(Author.faculty), "; "),
            func.string_agg(distinct(Author.research_group), "; "),
        )
        .select_from(AuthorWork)
        .join(Author, author_cond)
        .where(AuthorWork.institution_id == institution.id)
        .group_by(AuthorWork.work_pure_uuid)
    )
    return {row[0]: (row[1], row[2]) for row in await session.execute(stmt)}


def _covered_work_stmt(institution: Institution, filters: CitedFilters, with_units: bool) -> Any:
    """The coverage population: every active Pure work inside the filters'
    citing years with a confirmed OpenAlex identity — the citable set the
    references harvest seeds (harvest.cited_works._SEED_PREDICATE).
    `openalex_matched` is the subset a citing_work_refs row exists for,
    `has_refs` the subset whose fetched list produced references.
    `with_units` restricts to the unit-qualifying works."""
    lo, hi = filters.year_range

    def _ref_row(*extra: Any) -> Any:
        return exists(
            select(1).where(
                CitingWorkRef.institution_id == Work.institution_id,
                CitingWorkRef.pure_uuid == Work.pure_uuid,
                *extra,
            )
        )

    conds = [
        Work.institution_id == institution.id,
        Work.retired_at.is_(None),
        Work.year >= lo,
        Work.year <= hi,
        # The harvested citing types (same set the seed copies into
        # citing_work_refs.citing_work_type): a NULL type on a legacy row
        # matches nothing, as in SQL's IN.
        work_type_normalized(Work.work_type).in_(
            select(work_type_normalized(CitingWorkRef.citing_work_type)).where(
                CitingWorkRef.institution_id == institution.id,
                CitingWorkRef.citing_work_type.is_not(None),
            )
        ),
    ]
    if with_units and filters.units:
        conds.append(Work.pure_uuid.in_(qualifying_works(institution, filters)))
    return (
        select(
            Work.pure_uuid,
            Work.year,
            Work.doi_normalized.is_not(None).label("has_doi"),
            _ref_row().label("matched"),
            _ref_row(CitingWorkRef.refs_count > 0).label("has_refs"),
        )
        .where(*conds)
        .subquery()
    )


async def coverage_rows(
    session: AsyncSession, institution: Institution, filters: CitedFilters
) -> CitedCoverageResponse:
    """Per citing year (per unit when the units filter selects units):
    how much of the citable population the references harvest covered.
    Counts works, not filtered references; the units filter cuts works,
    the facet filters do not apply here."""
    epoch = await cache_epoch(session)
    key = ("cited_citing_coverage", institution.id, filters, epoch)
    hit = await cache_fetch(FACET_CACHE, key, SNAPSHOT_TTL)
    if hit is not None:
        return hit

    per_unit = bool(filters.units)
    qual = _covered_work_stmt(institution, filters, with_units=per_unit)
    if per_unit:
        unit_col = func.coalesce(
            Author.faculty if filters.level == "faculty" else Author.research_group, ""
        ).label("unit")
        confirmed = (
            [Author.confirmed.is_(True)] if institution.require_confirmed_affiliation else []
        )
        unit_sq = (
            select(unit_col, AuthorWork.work_pure_uuid)
            .select_from(AuthorWork)
            .join(
                Author,
                and_(
                    Author.institution_id == AuthorWork.institution_id,
                    Author.pure_uuid == AuthorWork.author_pure_uuid,
                    *confirmed,
                ),
            )
            .where(AuthorWork.institution_id == institution.id)
            .distinct()
            .subquery()
        )
        work_side = (
            select(
                unit_sq.c.unit,
                qual.c.year,
                func.count(distinct(qual.c.pure_uuid)).label("pure_works"),
                func.count(distinct(qual.c.pure_uuid)).filter(qual.c.has_doi).label("with_doi"),
                func.count(distinct(qual.c.pure_uuid)).filter(qual.c.matched).label("matched"),
                func.count(distinct(qual.c.pure_uuid)).filter(qual.c.has_refs).label("with_refs"),
            )
            .select_from(unit_sq)
            .join(qual, qual.c.pure_uuid == unit_sq.c.work_pure_uuid)
            .group_by(unit_sq.c.unit, qual.c.year)
            .subquery()
        )
        facts_sq = (
            select(
                unit_sq.c.unit,
                _F.citing_year,
                _F.pure_uuid,
                _F.cited_w_id,
            )
            .select_from(_F)
            .join(unit_sq, unit_sq.c.work_pure_uuid == _F.pure_uuid)
            .where(
                _F.institution_id == institution.id,
                *(
                    [_F.pure_uuid.in_(qualifying_works(institution, filters))]
                    if filters.units
                    else []
                ),
            )
            .distinct()
            .subquery()
        )
        fact_side = (
            select(
                facts_sq.c.unit,
                facts_sq.c.citing_year,
                func.count().label("references"),
            )
            .group_by(facts_sq.c.unit, facts_sq.c.citing_year)
            .subquery()
        )
        stmt = (
            select(
                work_side.c.unit,
                work_side.c.year,
                work_side.c.pure_works,
                work_side.c.with_doi,
                work_side.c.matched,
                work_side.c.with_refs,
                func.coalesce(fact_side.c.references, 0),
            )
            .select_from(work_side)
            .join(
                fact_side,
                (fact_side.c.unit == work_side.c.unit)
                & (fact_side.c.citing_year == work_side.c.year),
                isouter=True,
            )
            .order_by(work_side.c.unit, work_side.c.year)
        )
        rows = [
            CitedCoverageRow(
                year=int(row[1]),
                faculty=row[0],
                pure_works=int(row[2]),
                with_doi=int(row[3]),
                openalex_matched=int(row[4]),
                with_references=int(row[5]),
                references=int(row[6]),
            )
            for row in await session.execute(stmt)
        ]
    else:
        stmt = (
            select(
                qual.c.year,
                func.count(distinct(qual.c.pure_uuid)).label("pure_works"),
                func.count(distinct(qual.c.pure_uuid)).filter(qual.c.has_doi).label("with_doi"),
                func.count(distinct(qual.c.pure_uuid)).filter(qual.c.matched).label("matched"),
                func.count(distinct(qual.c.pure_uuid)).filter(qual.c.has_refs).label("with_refs"),
                func.count(_F.cited_w_id).label("references"),
            )
            .select_from(qual)
            .join(
                _F,
                (_F.institution_id == institution.id) & (_F.pure_uuid == qual.c.pure_uuid),
                isouter=True,
            )
            .group_by(qual.c.year)
            .order_by(qual.c.year)
        )
        rows = [
            CitedCoverageRow(
                year=int(row[0]),
                faculty=None,
                pure_works=int(row[1]),
                with_doi=int(row[2]),
                openalex_matched=int(row[3]),
                with_references=int(row[4]),
                references=int(row[5]),
            )
            for row in await session.execute(stmt)
        ]
    doc = CitedCoverageResponse(rows=rows)
    cache_put(FACET_CACHE, key, doc)
    return doc


def _citing_core(institution: Institution, filters: CitedFilters, q: str | None) -> Any:
    """Per-UT-work aggregates over the filtered facts, joined with the
    works columns. Columns: 0 pure_uuid, 1 doi, 2 title, 3 year, 4 type,
    5 references, 6 journals, 7 read_covered. The distinct-journal count
    goes through a two-level aggregate (facts grouped by work and journal
    key, then counted) so Postgres can use hash aggregates instead of
    sorting 540k rows per request."""
    jkey = func.coalesce(func.nullif(_F.journal_issn_l, ""), _F.source_id)
    by_journal = (
        select(
            _F.pure_uuid,
            jkey.label("jkey"),
            func.count().label("refs"),
            func.count().filter(_F.read_deal_id.is_not(None)).label("read_covered"),
        )
        .where(*conditions(institution, filters))
        .group_by(_F.pure_uuid, jkey)
        .subquery()
    )
    refs_sq = (
        select(
            by_journal.c.pure_uuid,
            func.sum(by_journal.c.refs).label("references"),
            func.count(by_journal.c.jkey).label("journals"),
            func.sum(by_journal.c.read_covered).label("read_covered"),
        )
        .group_by(by_journal.c.pure_uuid)
        .subquery()
    )
    stmt = (
        select(
            Work.pure_uuid,
            Work.doi_normalized,
            Work.title,
            Work.year,
            work_type_normalized(Work.work_type),
            refs_sq.c.references,
            refs_sq.c.journals,
            refs_sq.c.read_covered,
        )
        .join(refs_sq, refs_sq.c.pure_uuid == Work.pure_uuid)
        .where(Work.institution_id == institution.id, Work.retired_at.is_(None))
    )
    if q:
        pat = f"%{q}%"
        stmt = stmt.where(or_(Work.title.ilike(pat), Work.doi_normalized.ilike(pat)))
    return stmt


def _citing_ordered(stmt: Any, sort: str, direction: str | None) -> Any:
    direction = direction or _CITING_SORTS[sort]
    col = {"year": stmt.selected_columns[3], "references": 5, "title": stmt.selected_columns[2]}[
        sort
    ]
    if isinstance(col, int):
        col = stmt.selected_columns[col]
    term = col.desc().nulls_last() if direction == "desc" else col.asc().nulls_last()
    return stmt.order_by(term, stmt.selected_columns[0].asc())


async def citing(
    session: AsyncSession,
    institution: Institution,
    filters: CitedFilters,
    *,
    sort: str,
    direction: str | None,
    offset: int,
    limit: int,
    q: str | None = None,
) -> CitedCitingResponse:
    """Paged UT citing works sorted by year, references, or title."""
    q_clean = q.strip() if q else None
    q_clean = q_clean or None
    epoch = await cache_epoch(session)
    key = ("cited_citing", institution.id, filters, sort, direction, offset, limit, q_clean, epoch)
    hit = await cache_fetch(FACET_CACHE, key, SNAPSHOT_TTL)
    if hit is not None:
        return hit

    core = _citing_core(institution, filters, q_clean)
    total = int(await session.scalar(select(func.count()).select_from(core.subquery())) or 0)
    page = list(
        (
            await session.execute(
                _citing_ordered(core, sort, direction).offset(offset).limit(limit)
            )
        ).all()
    )
    names = await _faculty_map(session, institution)
    rows = [
        CitedCitingRow(
            pure_uuid=row[0],
            doi=row[1],
            title=row[2],
            year=int(row[3]),
            type=row[4],
            faculties=names.get(row[0], (None, None))[0],
            references=int(row[5]),
            journals=int(row[6]),
            read_covered_share=(int(row[7]) / int(row[5])) if int(row[5]) else None,
        )
        for row in page
    ]
    built = CitedCitingResponse(total=total, rows=rows)
    cache_put(FACET_CACHE, key, built)
    return built


async def match_dois(
    session: AsyncSession,
    institution: Institution,
    filters: CitedFilters,
    dois: list[str],
) -> CitedDoiMatchResponse:
    """Per-DOI status for the paste box: not_in_pure, no_openalex_match,
    no_references, outside_filters, or ok."""
    normalized: list[str] = []
    seen: set[str] = set()
    for raw in dois:
        doi = normalize_doi(raw)
        if doi and doi not in seen:
            seen.add(doi)
            normalized.append(doi)
    rows: list[CitedDoiMatchRow] = []
    if not normalized:
        return CitedDoiMatchResponse(rows=rows)

    work_rows = list(
        (
            await session.execute(
                select(Work.doi_normalized, Work.pure_uuid).where(
                    Work.institution_id == institution.id,
                    Work.doi_normalized.in_(normalized),
                )
            )
        ).all()
    )
    by_doi: dict[str, list[str]] = {}
    for doi, pure in work_rows:
        if doi is not None:
            by_doi.setdefault(doi, []).append(pure)
    uuids = [p for ps in by_doi.values() for p in ps]

    matched: set[str] = set()
    with_refs: set[str] = set()
    in_filters: set[str] = set()
    if uuids:
        matched = {
            r[0]
            for r in await session.execute(
                select(CitingWorkRef.pure_uuid)
                .distinct()
                .where(
                    CitingWorkRef.institution_id == institution.id,
                    CitingWorkRef.pure_uuid.in_(uuids),
                )
            )
        }
        with_refs = {
            r[0]
            for r in await session.execute(
                select(_F.pure_uuid)
                .distinct()
                .where(_F.institution_id == institution.id, _F.pure_uuid.in_(uuids))
            )
        }
        in_filters = {
            r[0]
            for r in await session.execute(
                select(_F.pure_uuid)
                .distinct()
                .where(*conditions(institution, filters), _F.pure_uuid.in_(uuids))
            )
        }

    def status(pure: str) -> CitedDoiStatus:
        if pure not in with_refs:
            return "no_references"
        if pure not in in_filters:
            return "outside_filters"
        return "ok"

    for doi in normalized:
        pures = by_doi.get(doi, [])
        if not pures:
            rows.append(CitedDoiMatchRow(doi=doi, status="not_in_pure"))
        elif not any(p in matched for p in pures):
            rows.append(CitedDoiMatchRow(doi=doi, status="no_openalex_match"))
        else:
            chosen = next(p for p in pures if p in matched)
            rows.append(CitedDoiMatchRow(doi=doi, status=status(chosen), pure_uuid=chosen))
    return CitedDoiMatchResponse(rows=rows)
