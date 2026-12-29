"""UT citing works: the citing list with each work's journal, the
per-journal summary (table, CSV, workbook sheet), the harvest-coverage
table behind the references export's coverage sheet, and per-DOI match
statuses for the DOI paste box."""

from typing import Any

from fastapi.responses import Response
from sqlalchemy import distinct, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...identifiers import normalize_doi
from ...models import (
    CitedWorkUnit,
    CitingWorkRef,
    Institution,
    Journal,
    OpenalexWork,
    Work,
)
from ...queries import cache_epoch, work_type_normalized
from ...schemas import (
    CitedCitingJournalRow,
    CitedCitingJournalsResponse,
    CitedCitingResponse,
    CitedCitingRow,
    CitedCoverageResponse,
    CitedCoverageRow,
    CitedDoiMatchResponse,
    CitedDoiMatchRow,
    CitedDoiStatus,
)
from ..cache import FACET_CACHE, SNAPSHOT_TTL, cache_build
from ..export_cache import export_keep
from .common import _F, _export, _ratio, _raw_csv
from .filters import CitedFilters, conditions, qualifying_works

#: Sort keys the citing list accepts; default direction per key.
_CITING_SORTS = {"year": "desc", "references": "desc", "title": "asc"}

#: Columns of the citing-journals table in the CSV and the workbook.
_CITING_JOURNAL_FIELDS = [
    "journal_title",
    "issn_l",
    "citing_works",
    "references",
    "references_per_work",
    "cited_journals",
    "read_covered_share",
]

#: journal_title cell of the row that collects the citing works without a
#: journal ISSN-L or a named source.
NO_CITING_JOURNAL = "[no journal]"


async def _faculty_map(
    session: AsyncSession, institution: Institution
) -> dict[str, tuple[str | None, str | None]]:
    """(faculties, groups) as '; '-joined distinct work-level unit names
    per citing work, from cited_work_units at the faculty and group
    levels (docs/plans/cited-works-v2.md: the export no longer reads the
    authors' current profiles)."""
    works: set[str] = set()
    out: dict[str, list[str | None]] = {}

    async def _level(level: str, slot: int) -> None:
        stmt = (
            select(
                CitedWorkUnit.pure_uuid,
                func.string_agg(distinct(CitedWorkUnit.unit), "; "),
            )
            .where(CitedWorkUnit.institution_id == institution.id, CitedWorkUnit.level == level)
            .group_by(CitedWorkUnit.pure_uuid)
        )
        for pure, names in await session.execute(stmt):
            works.add(pure)
            out.setdefault(pure, [None, None])[slot] = names

    await _level("faculty", 0)
    await _level("group", 1)
    return {pure: (out[pure][0], out[pure][1]) for pure in works}


def _venue_sq(institution: Institution, pure_uuids: list[str] | None = None) -> Any:
    """Per citing work, the name of the OpenAlex source it is filed under
    (openalex_works.venue_name through citing_work_refs): pure_uuid,
    venue_name, NULL where OpenAlex names none. `pure_uuids` restricts it
    to those works."""
    stmt = (
        select(
            CitingWorkRef.pure_uuid,
            func.max(func.nullif(OpenalexWork.venue_name, "")).label("venue_name"),
        )
        .join(
            OpenalexWork,
            (OpenalexWork.institution_id == CitingWorkRef.institution_id)
            & (OpenalexWork.w_id == CitingWorkRef.w_id),
        )
        .where(CitingWorkRef.institution_id == institution.id)
    )
    if pure_uuids is not None:
        stmt = stmt.where(CitingWorkRef.pure_uuid.in_(pure_uuids))
    return stmt.group_by(CitingWorkRef.pure_uuid).subquery()


async def _journal_map(
    session: AsyncSession, institution: Institution, pure_uuids: list[str] | None = None
) -> dict[str, tuple[str | None, str | None]]:
    """(journal_title, issn_l) per citing work: the journals table's
    title for works.journal_issn_l. A work without a journal ISSN-L takes
    the name of the OpenAlex source it is filed under (a conference's
    proceedings, a book series), as the publication lists do. Works with
    neither are left out, so the (None, None) lookup default covers them.
    `pure_uuids` restricts the map to those works, for one page of the
    citing list."""
    venue_sq = _venue_sq(institution, pure_uuids)
    stmt = select(Work.pure_uuid, Work.journal_issn_l).where(Work.institution_id == institution.id)
    if pure_uuids is not None:
        stmt = stmt.where(Work.pure_uuid.in_(pure_uuids))
    rows = await session.execute(
        stmt.add_columns(func.coalesce(Journal.title, venue_sq.c.venue_name))
        .outerjoin(Journal, Journal.issn_l == Work.journal_issn_l)
        .outerjoin(venue_sq, venue_sq.c.pure_uuid == Work.pure_uuid)
        .where(or_(Work.journal_issn_l.is_not(None), venue_sq.c.venue_name.is_not(None)))
        .distinct()
    )
    return {pure: (title, issn_l) for pure, issn_l, title in rows}


def _doi_works(institution: Institution, dois: list[str]) -> Any:
    """Selects the pure_uuid of the institution's works carrying one of
    `dois`; meant as an IN subquery."""
    return select(Work.pure_uuid).where(
        Work.institution_id == institution.id, Work.doi_normalized.in_(dois)
    )


def _covered_work_stmt(institution: Institution, filters: CitedFilters, with_units: bool) -> Any:
    """The coverage population: every active Pure work inside the filters'
    citing years with a confirmed OpenAlex identity — the citable set the
    references harvest seeds (harvest.cited_works._SEED_PREDICATE).
    `openalex_matched` is the subset a citing_work_refs row exists for,
    `has_refs` the subset whose fetched list (OpenAlex's, or the
    article's own in Europe PMC) produced references.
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
            _ref_row(or_(CitingWorkRef.refs_count > 0, CitingWorkRef.jats_refs_count > 0)).label(
                "has_refs"
            ),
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
    return await cache_build(
        FACET_CACHE, key, SNAPSHOT_TTL, lambda: _coverage_rows(session, institution, filters)
    )


async def _coverage_rows(
    session: AsyncSession, institution: Institution, filters: CitedFilters
) -> CitedCoverageResponse:
    """The queries behind coverage_rows()."""
    per_unit = bool(filters.units)
    qual = _covered_work_stmt(institution, filters, with_units=per_unit)
    if per_unit:
        unit_sq = (
            select(
                CitedWorkUnit.unit.label("unit"),
                CitedWorkUnit.pure_uuid.label("work_pure_uuid"),
            )
            .where(
                CitedWorkUnit.institution_id == institution.id,
                CitedWorkUnit.level == filters.level,
                *([CitedWorkUnit.unit.in_(list(filters.units))] if filters.units else []),
            )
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
    return CitedCoverageResponse(rows=rows)


def _by_cited_source(conds: list[Any]) -> Any:
    """The facts matching `conds` grouped by citing work and cited
    source: pure_uuid, jkey, refs, read_covered. The source key is the
    cited journal's ISSN-L, else its source id. Grouping here first lets
    Postgres hash-aggregate instead of sorting every fact per request."""
    jkey = func.coalesce(func.nullif(_F.journal_issn_l, ""), _F.source_id)
    return (
        select(
            _F.pure_uuid,
            jkey.label("jkey"),
            func.count().label("refs"),
            func.count().filter(_F.read_deal_id.is_not(None)).label("read_covered"),
        )
        .where(*conds)
        .group_by(_F.pure_uuid, jkey)
        .subquery()
    )


def _citing_core(institution: Institution, filters: CitedFilters, q: str | None) -> Any:
    """Per-UT-work aggregates over the filtered facts, joined with the
    works columns. Columns: 0 pure_uuid, 1 doi, 2 title, 3 year, 4 type,
    5 references, 6 journals, 7 read_covered."""
    by_journal = _by_cited_source(list(conditions(institution, filters)))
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

    async def _build() -> CitedCitingResponse:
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
        journals = await _journal_map(session, institution, [row[0] for row in page])
        rows = [
            CitedCitingRow(
                pure_uuid=row[0],
                doi=row[1],
                title=row[2],
                year=int(row[3]),
                type=row[4],
                journal_title=journals.get(row[0], (None, None))[0],
                issn_l=journals.get(row[0], (None, None))[1],
                faculties=names.get(row[0], (None, None))[0],
                references=int(row[5]),
                journals=int(row[6]),
                read_covered_share=(int(row[7]) / int(row[5])) if int(row[5]) else None,
            )
            for row in page
        ]
        return CitedCitingResponse(total=total, rows=rows)

    return await cache_build(FACET_CACHE, key, SNAPSHOT_TTL, _build)


def _citing_journals_stmt(
    institution: Institution, filters: CitedFilters, dois: list[str] | None
) -> Any:
    """One row per journal of the citing works inside the filters, titled
    the way _journal_map titles a work: the catalogue title of its journal
    ISSN-L, else the name of its OpenAlex source. The works with neither
    share the row where issn_l and title are NULL, so the rows add up to
    the filter set. Columns: 0 issn_l, 1 title, 2 citing_works,
    3 references, 4 cited_journals, 5 read_covered. `dois` restricts the
    works to the supplied DOIs."""
    conds = list(conditions(institution, filters))
    if dois is not None:
        conds.append(_F.pure_uuid.in_(_doi_works(institution, dois)))
    pairs = _by_cited_source(conds)
    venue_sq = _venue_sq(institution)
    title = func.coalesce(Journal.title, venue_sq.c.venue_name)
    works = func.count(distinct(pairs.c.pure_uuid))
    return (
        select(
            Work.journal_issn_l,
            title,
            works.label("citing_works"),
            func.sum(pairs.c.refs).label("references"),
            func.count(distinct(pairs.c.jkey)).label("cited_journals"),
            func.sum(pairs.c.read_covered).label("read_covered"),
        )
        .select_from(pairs)
        .join(
            Work,
            (Work.institution_id == institution.id)
            & (Work.pure_uuid == pairs.c.pure_uuid)
            & Work.retired_at.is_(None),
        )
        .outerjoin(Journal, Journal.issn_l == Work.journal_issn_l)
        .outerjoin(venue_sq, venue_sq.c.pure_uuid == Work.pure_uuid)
        .group_by(Work.journal_issn_l, title)
        .order_by(works.desc(), func.sum(pairs.c.refs).desc(), title)
    )


async def _citing_journal_rows(
    session: AsyncSession,
    institution: Institution,
    filters: CitedFilters,
    dois: list[str] | None,
) -> list[CitedCitingJournalRow]:
    return [
        CitedCitingJournalRow(
            issn_l=row[0],
            title=row[1],
            citing_works=int(row[2]),
            references=int(row[3]),
            references_per_work=_ratio(row[3], row[2]),
            cited_journals=int(row[4]),
            read_covered_share=_ratio(row[5], row[3]),
        )
        for row in await session.execute(_citing_journals_stmt(institution, filters, dois))
    ]


async def citing_journals(
    session: AsyncSession, institution: Institution, filters: CitedFilters
) -> CitedCitingJournalsResponse:
    """One row per journal of the citing works, most citing works
    first."""
    epoch = await cache_epoch(session)
    key = ("cited_citing_journals", institution.id, filters, epoch)

    async def _build() -> CitedCitingJournalsResponse:
        rows = await _citing_journal_rows(session, institution, filters, None)
        return CitedCitingJournalsResponse(total=len(rows), rows=rows)

    return await cache_build(FACET_CACHE, key, SNAPSHOT_TTL, _build)


def _citing_journal_cells(rows: list[CitedCitingJournalRow]) -> list[list[Any]]:
    """The citing-journals table as CSV and workbook cells: the model's
    fields in _CITING_JOURNAL_FIELDS order."""
    return [
        [
            row.title or row.issn_l or NO_CITING_JOURNAL,
            row.issn_l or "",
            row.citing_works,
            row.references,
            row.references_per_work,
            row.cited_journals,
            row.read_covered_share,
        ]
        for row in rows
    ]


async def citing_journals_csv(
    session: AsyncSession, institution: Institution, filters: CitedFilters
) -> Response:
    """The citing-journals table as CSV, kept as a file after the first
    download (export_cache.py)."""
    key, kept = await _export(session, institution, "cited-citing-journals", filters)
    if kept is not None:
        return kept
    data = await citing_journals(session, institution, filters)
    return export_keep(
        key,
        _raw_csv(
            institution,
            "cited-citing-journals",
            _CITING_JOURNAL_FIELDS,
            _citing_journal_cells(data.rows),
        ),
    )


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
