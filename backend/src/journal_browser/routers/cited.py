"""/api/v1/{code}/cited: what UT researchers cite, per publisher,
imprint and journal, for reading-deal negotiations.

Every route answers 404 while `enable_cited_works` is off, through one
shared dependency on the router.
"""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BeforeValidator
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..db import get_session
from ..deps import InstitutionDep
from ..schemas import (
    CitedAgeResponse,
    CitedAgreementsResponse,
    CitedCitingJournalsResponse,
    CitedCitingResponse,
    CitedCocitationResponse,
    CitedCocitationSearchResponse,
    CitedCoverageResponse,
    CitedDoiMatchResponse,
    CitedExportTooLarge,
    CitedJournalsResponse,
    CitedOaTrendResponse,
    CitedPublisherDetail,
    CitedPublishersResponse,
    CitedReferencesExportRequest,
    CitedScenarioResponse,
    CitedSummaryResponse,
    CitedTrendResponse,
    CitedUnitProfileResponse,
    CitedWorksResponse,
)
from ..services import cited as cited_service
from ..services.cited.filters import (
    CitedFilters,
    id_values,
    parse_int_range,
    parse_year_range,
    resolve_citing_years,
)
from .params import split_pipe

SessionDep = Annotated[AsyncSession, Depends(get_session)]

UnitDep = Annotated[
    Literal["references", "cited", "citing", "authors"],
    Query(description="Counting unit for every number in the answer"),
]

TrendMeasure = Literal["references", "share", "per1000", "needs", "needs_share"]


async def _cited_enabled() -> None:
    if not get_settings().enable_cited_works:
        raise HTTPException(status_code=404)


router = APIRouter(
    prefix="/cited",
    tags=["cited"],
    dependencies=[Depends(_cited_enabled)],
)


def cited_filters(
    institution: InstitutionDep,
    cy: Annotated[
        str | None,
        Query(description="Citing-work publication years or range, e.g. 2021 or 2021-2023"),
    ] = None,
    level: Literal["faculty", "group", "institute"] = "faculty",
    units: Annotated[
        list[str] | None,
        BeforeValidator(split_pipe),
        Query(description="Org unit names at `level` (pipe-joined multi-select)"),
    ] = None,
    kind: Annotated[
        list[Literal["serial", "book", "repository", "unknown"]] | None,
        BeforeValidator(split_pipe),
        Query(description="Content kinds (pipe-joined multi-select)"),
    ] = None,
    ctype: Annotated[
        list[str] | None,
        BeforeValidator(split_pipe),
        Query(description="Citing work types (pipe-joined multi-select)"),
    ] = None,
    oa: Annotated[
        list[str] | None,
        BeforeValidator(split_pipe),
        Query(description="Cited work OA statuses (pipe-joined multi-select)"),
    ] = None,
    field: Annotated[
        list[str] | None,
        BeforeValidator(split_pipe),
        Query(description="Cited work fields of science (pipe-joined multi-select)"),
    ] = None,
    lang: Annotated[
        list[str] | None,
        BeforeValidator(split_pipe),
        Query(description="Cited work languages (pipe-joined multi-select)"),
    ] = None,
    stype: Annotated[
        list[str] | None,
        BeforeValidator(split_pipe),
        Query(description="Cited work source types (pipe-joined multi-select)"),
    ] = None,
    wtype: Annotated[
        list[str] | None,
        BeforeValidator(split_pipe),
        Query(description="Cited work types (pipe-joined multi-select)"),
    ] = None,
    pub: Annotated[
        list[str] | None,
        BeforeValidator(split_pipe),
        Query(description="Cited-work publisher IDs (pipe-joined multi-select)"),
    ] = None,
    imprint: Annotated[
        list[str] | None,
        BeforeValidator(split_pipe),
        Query(description="Cited-work imprint IDs (pipe-joined multi-select)"),
    ] = None,
    src: Annotated[
        list[str] | None,
        BeforeValidator(split_pipe),
        Query(description="Cited-work source IDs (pipe-joined multi-select)"),
    ] = None,
    lic: Annotated[
        list[str] | None,
        BeforeValidator(split_pipe),
        Query(description="Best OA licences (pipe-joined multi-select)"),
    ] = None,
    py: Annotated[
        str | None,
        Query(description="Cited-work publication years or range"),
    ] = None,
    age: Annotated[
        str | None,
        Query(description="Citation age in years, e.g. 2 or 0-5"),
    ] = None,
    deal: Annotated[
        Literal["yes", "no"] | None,
        Query(description="Cited works inside an applicable deal: yes or no"),
    ] = None,
    read: Annotated[
        Literal["yes", "no"] | None,
        Query(description="Cited works with current read access: yes or no"),
    ] = None,
    clean: Annotated[bool, Query(description="Only metadata-complete cited works")] = True,
    own: Annotated[
        Literal["include", "exclude"],
        Query(description="Self-citations: include or exclude"),
    ] = "include",
    need: Annotated[
        list[Literal["closed", "bronze", "green"]] | None,
        BeforeValidator(split_pipe),
        Query(description="Access-needed categories (pipe-joined multi-select)"),
    ] = None,
    partial: Annotated[
        bool,
        Query(
            description=(
                "Count citing years above the last complete year as given; without it every "
                "range is cut at the last complete year"
            )
        ),
    ] = False,
) -> CitedFilters:
    year_range = resolve_citing_years(parse_year_range(cy), partial=partial)
    return CitedFilters(
        year_range=year_range,
        level=level,
        units=tuple(units or ()),
        kinds=tuple(kind or ()),
        ctypes=tuple(ctype or ()),
        pubs=id_values(pub),
        imprints=id_values(imprint),
        sources=id_values(src),
        stypes=tuple(stype or ()),
        wtypes=tuple(wtype or ()),
        pub_years=parse_year_range(py),
        ages=parse_int_range(age),
        oa=tuple(oa or ()),
        lics=id_values(lic),
        fields=tuple(field or ()),
        deal=deal,
        read=read,
        langs=tuple(lang or ()),
        clean=clean,
        own=own,
        need=tuple(need) if need else ("closed",),
    )


FiltersDep = Annotated[CitedFilters, Depends(cited_filters)]


@router.get("", response_model=CitedSummaryResponse)
async def cited_summary(
    session: SessionDep,
    institution: InstitutionDep,
    filters: FiltersDep,
    unit: UnitDep = "references",
) -> CitedSummaryResponse:
    """Totals, OA split, facets and coverage for the filtered citations."""
    return await cited_service.summary(session, institution, filters, unit=unit)


@router.get("/publishers", response_model=CitedPublishersResponse)
async def cited_publishers(
    session: SessionDep,
    institution: InstitutionDep,
    filters: FiltersDep,
    unit: UnitDep = "references",
    sort: Annotated[
        Literal[
            "uncovered",
            "needs",
            "references",
            "share",
            "deal",
            "breadth",
            "age",
            "growth",
            "name",
        ],
        Query(description="Result sort key"),
    ] = "uncovered",
    dir: Annotated[
        Literal["asc", "desc"] | None,
        Query(description="Sort direction; default desc for counts, asc for name"),
    ] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> CitedPublishersResponse:
    """Cited publishers and imprints with OA and deal coverage."""
    return await cited_service.publishers(
        session,
        institution,
        filters,
        unit=unit,
        sort=sort,
        direction=dir,
        offset=offset,
        limit=limit,
    )


@router.get("/scenario", response_model=CitedScenarioResponse)
async def cited_scenario(
    session: SessionDep,
    institution: InstitutionDep,
    filters: FiltersDep,
    unit: UnitDep = "references",
) -> CitedScenarioResponse:
    """Publisher scenario: ranked publishers with cumulative impact,
    counted against current read access (in_deal carries the in-read count)."""
    return await cited_service.scenario(session, institution, filters, unit=unit)


@router.get("/agreements", response_model=CitedAgreementsResponse)
async def cited_agreements(
    session: SessionDep,
    institution: InstitutionDep,
    filters: FiltersDep,
    unit: UnitDep = "references",
    dir: Annotated[
        Literal["asc", "desc"],
        Query(description="Sort direction on needs-access served"),
    ] = "desc",
) -> CitedAgreementsResponse:
    """One row per current read agreement: what it serves of the
    filtered references."""
    return await cited_service.agreements(session, institution, filters, unit=unit, direction=dir)


@router.get("/agreements.csv")
async def cited_agreements_csv(
    session: SessionDep,
    institution: InstitutionDep,
    filters: FiltersDep,
    unit: UnitDep = "references",
    dir: Literal["asc", "desc"] = "desc",
) -> Response:
    """The agreements table as CSV."""
    return await cited_service.agreements_csv(
        session, institution, filters, unit=unit, direction=dir
    )


@router.get("/oa-trend", response_model=CitedOaTrendResponse)
async def cited_oa_trend(
    session: SessionDep,
    institution: InstitutionDep,
    filters: FiltersDep,
    axis: Annotated[
        Literal["citing", "published"],
        Query(
            description=(
                "Series years: the citing year, or the cited work's publication year (1990 onward)"
            )
        ),
    ] = "citing",
    rows: Annotated[
        Literal["faculty", "group", "institute", "publisher", "agreement"],
        Query(description="What one row of the rows table is"),
    ] = "faculty",
    rows_limit: Annotated[
        int, Query(ge=1, le=100, description="Maximum number of rows, ranked by references")
    ] = 25,
) -> CitedOaTrendResponse:
    """Open-access trend of the filtered references, with the part that
    depends on a read agreement, per year and per row."""
    return await cited_service.oa_trend(
        session, institution, filters, axis=axis, rows=rows, rows_limit=rows_limit
    )


@router.get("/unit-profile", response_model=CitedUnitProfileResponse)
async def cited_unit_profile(
    session: SessionDep,
    institution: InstitutionDep,
    filters: FiltersDep,
    unit: Annotated[str, Query(min_length=1, max_length=200, description="Unit name at `level`")],
    level: Literal["faculty", "group", "institute"] = "faculty",
    pa: Annotated[
        str | None,
        Query(description="First journal-mix period, e.g. 2016-2019"),
    ] = None,
    pb: Annotated[
        str | None,
        Query(description="Second journal-mix period, e.g. 2022-2025"),
    ] = None,
) -> CitedUnitProfileResponse:
    """One unit's citing profile: per-year counts and shares, top
    journals with relative share, journal-mix change between two
    periods, and the per-year mix similarity."""
    result = await cited_service.unit_profile(
        session, institution, filters, level=level, unit=unit, pa=pa, pb=pb
    )
    if result is None:
        raise HTTPException(status_code=404)
    return result


@router.get("/publishers.csv")
async def cited_publishers_csv(
    session: SessionDep,
    institution: InstitutionDep,
    filters: FiltersDep,
    unit: UnitDep = "references",
) -> Response:
    """The filtered publisher list as CSV, without paging."""
    return await cited_service.publishers_csv(session, institution, filters, unit=unit)


@router.get("/publishers/{p_id}", response_model=CitedPublisherDetail)
async def cited_publisher_detail(
    session: SessionDep,
    institution: InstitutionDep,
    filters: FiltersDep,
    p_id: str,
    unit: UnitDep = "references",
) -> CitedPublisherDetail:
    """Publisher drawer: trend, imprints, journals, age and deals."""
    detail = await cited_service.publisher_detail(session, institution, filters, p_id, unit=unit)
    if detail is None:
        raise HTTPException(status_code=404)
    return detail


@router.get("/trend", response_model=CitedTrendResponse)
async def cited_trend(
    session: SessionDep,
    institution: InstitutionDep,
    filters: FiltersDep,
    series: Annotated[
        str,
        Query(
            description="top:N largest publishers, or pipe-joined publisher IDs",
            max_length=400,
        ),
    ] = "top:10",
    measure: TrendMeasure = "references",
    smooth: Annotated[int, Query(ge=0, le=3)] = 0,
    unit: UnitDep = "references",
    split: Annotated[
        str | None,
        Query(description="Publisher ID for a per-year OA split, or `none`", max_length=100),
    ] = None,
    other: Annotated[bool, Query(description="Add one series for every other publisher")] = False,
) -> CitedTrendResponse:
    """Yearly series per publisher in the chosen measure."""
    return await cited_service.trend(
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


@router.get("/trend.csv")
async def cited_trend_csv(
    session: SessionDep,
    institution: InstitutionDep,
    filters: FiltersDep,
    series: Annotated[str, Query(max_length=400)] = "top:10",
    measure: TrendMeasure = "references",
    smooth: Annotated[int, Query(ge=0, le=3)] = 0,
    unit: UnitDep = "references",
    split: Annotated[str | None, Query(max_length=100)] = None,
    other: Annotated[bool, Query()] = False,
) -> Response:
    """The trend series as CSV, without paging."""
    return await cited_service.trend_csv(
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


@router.get("/age", response_model=CitedAgeResponse)
async def cited_age(
    session: SessionDep,
    institution: InstitutionDep,
    filters: FiltersDep,
    threshold: Annotated[int, Query(ge=0, description="Age cutoff in years")] = 10,
    unit: UnitDep = "references",
) -> CitedAgeResponse:
    """How old cited works are: percentiles, histogram, heatmap, publishers."""
    return await cited_service.age(session, institution, filters, threshold=threshold, unit=unit)


@router.get("/age.csv")
async def cited_age_csv(
    session: SessionDep,
    institution: InstitutionDep,
    filters: FiltersDep,
    threshold: Annotated[int, Query(ge=0)] = 10,
    unit: UnitDep = "references",
) -> Response:
    """The age histogram as CSV."""
    return await cited_service.age_csv(
        session, institution, filters, threshold=threshold, unit=unit
    )


@router.get("/journals", response_model=CitedJournalsResponse)
async def cited_journals(
    session: SessionDep,
    institution: InstitutionDep,
    filters: FiltersDep,
    unit: UnitDep = "references",
    sort: Literal[
        "uncovered", "needs", "references", "share", "deal", "breadth", "age", "name"
    ] = "uncovered",
    dir: Annotated[
        Literal["asc", "desc"] | None,
        Query(description="Sort direction; default desc for counts, asc for name"),
    ] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> CitedJournalsResponse:
    """Cited journals with OA, deal coverage and trend."""
    return await cited_service.journals(
        session,
        institution,
        filters,
        unit=unit,
        sort=sort,
        direction=dir,
        offset=offset,
        limit=limit,
    )


@router.get("/journals.csv")
async def cited_journals_csv(
    session: SessionDep,
    institution: InstitutionDep,
    filters: FiltersDep,
    unit: UnitDep = "references",
) -> Response:
    """The filtered journal list as CSV, without paging."""
    return await cited_service.journals_csv(session, institution, filters, unit=unit)


@router.get("/works", response_model=CitedWorksResponse)
async def cited_works(
    session: SessionDep,
    institution: InstitutionDep,
    filters: FiltersDep,
    unit: UnitDep = "references",
    sort: Literal["citing_works", "cited", "year", "cited_by"] = "citing_works",
    dir: Annotated[
        Literal["asc", "desc"] | None,
        Query(description="Sort direction; default desc for counts, asc for name"),
    ] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    fetched: Annotated[
        bool, Query(description="Only cited works whose metadata was fetched (status ok)")
    ] = False,
    q: Annotated[
        str | None,
        Query(max_length=200, description="Substring match on title or DOI"),
    ] = None,
) -> CitedWorksResponse:
    """Individual cited works with how often and by whom they are cited."""
    return await cited_service.works(
        session,
        institution,
        filters,
        unit=unit,
        sort=sort,
        direction=dir,
        offset=offset,
        limit=limit,
        fetched=fetched,
        q=q,
    )


@router.get("/works.csv")
async def cited_works_csv(
    session: SessionDep,
    institution: InstitutionDep,
    filters: FiltersDep,
    unit: UnitDep = "references",
    fetched: Annotated[bool, Query(description="Only fetched (status ok) cited works")] = False,
    q: Annotated[
        str | None,
        Query(max_length=200, description="Substring match on title or DOI"),
    ] = None,
) -> Response:
    """Every filtered cited work as CSV, streamed without paging."""
    return await cited_service.works_csv(
        session, institution, filters, unit=unit, fetched=fetched, q=q
    )


@router.get("/citing", response_model=CitedCitingResponse)
async def cited_citing(
    session: SessionDep,
    institution: InstitutionDep,
    filters: FiltersDep,
    sort: Literal["year", "references", "title"] = "references",
    dir: Annotated[
        Literal["asc", "desc"] | None,
        Query(description="Sort direction; default desc for counts and years, asc for title"),
    ] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    q: Annotated[
        str | None,
        Query(max_length=200, description="Substring match on title or DOI"),
    ] = None,
) -> CitedCitingResponse:
    """UT citing works with their reference counts inside the filters."""
    return await cited_service.citing(
        session,
        institution,
        filters,
        sort=sort,
        direction=dir,
        offset=offset,
        limit=limit,
        q=q,
    )


@router.get("/citing-journals", response_model=CitedCitingJournalsResponse)
async def cited_citing_journals(
    session: SessionDep,
    institution: InstitutionDep,
    filters: FiltersDep,
) -> CitedCitingJournalsResponse:
    """The journals of the UT citing works, most citing works first."""
    return await cited_service.citing_journals(session, institution, filters)


@router.get("/citing-journals.csv")
async def cited_citing_journals_csv(
    session: SessionDep,
    institution: InstitutionDep,
    filters: FiltersDep,
) -> Response:
    """The citing-journals table as CSV, without paging."""
    return await cited_service.citing_journals_csv(session, institution, filters)


@router.get("/coverage", response_model=CitedCoverageResponse)
async def cited_coverage_table(
    session: SessionDep,
    institution: InstitutionDep,
    filters: FiltersDep,
) -> CitedCoverageResponse:
    """Per citing year (per unit when the units filter selects units):
    how much of the citable population the references harvest covered."""
    return await cited_service.coverage_rows(session, institution, filters)


@router.post("/citing/match", response_model=CitedDoiMatchResponse)
async def cited_citing_match(
    session: SessionDep,
    institution: InstitutionDep,
    filters: FiltersDep,
    body: CitedReferencesExportRequest,
) -> CitedDoiMatchResponse:
    """Per-DOI status for the paste box: which supplied DOIs produced
    reference rows and why the others did not."""
    return await cited_service.match_dois(session, institution, filters, body.dois)


_TOO_LARGE_MESSAGE = "The selection holds more references than one export"
_TOO_LARGE_RESPONSE = {"model": CitedExportTooLarge, "description": _TOO_LARGE_MESSAGE}


def _too_large(exc: cited_service.ExportTooLarge) -> HTTPException:
    """413 with the counts the download section words its message with."""
    return HTTPException(
        status_code=413,
        detail=CitedExportTooLarge(
            message=_TOO_LARGE_MESSAGE,
            count=exc.count,
            limit=exc.limit,
        ).model_dump(),
    )


@router.get("/references.csv", responses={413: _TOO_LARGE_RESPONSE})
async def cited_references_csv(
    session: SessionDep,
    institution: InstitutionDep,
    filters: FiltersDep,
) -> Response:
    """Every filtered reference on one row, streamed as CSV. 413 when the
    selection holds more references than one export."""
    try:
        return await cited_service.references_csv(session, institution, filters)
    except cited_service.ExportTooLarge as exc:
        raise _too_large(exc) from exc


@router.get("/references.xlsx", responses={413: _TOO_LARGE_RESPONSE})
async def cited_references_xlsx(
    session: SessionDep,
    institution: InstitutionDep,
    filters: FiltersDep,
) -> Response:
    """The references, per-DOI, unmatched, coverage and about sheets as
    one workbook; 413 past EXPORT_MAX_REFERENCES rows."""
    try:
        return await cited_service.references_xlsx(session, institution, filters)
    except cited_service.ExportTooLarge as exc:
        raise _too_large(exc) from exc


@router.post("/references.xlsx", responses={413: _TOO_LARGE_RESPONSE})
async def cited_references_dois_xlsx(
    session: SessionDep,
    institution: InstitutionDep,
    filters: FiltersDep,
    body: CitedReferencesExportRequest,
) -> Response:
    """The workbook restricted to the citing works the supplied DOIs
    resolve to; unmatched DOIs land on the unmatched sheet."""
    dois = cited_service.normalize_dois(body.dois)
    try:
        return await cited_service.references_xlsx(session, institution, filters, dois=dois)
    except cited_service.ExportTooLarge as exc:
        raise _too_large(exc) from exc


@router.get("/cocitation", response_model=CitedCocitationResponse)
async def cited_cocitation(
    session: SessionDep,
    institution: InstitutionDep,
    filters: FiltersDep,
    focus: Annotated[
        str,
        Query(description="Focus journal: an OpenAlex source id (S...) or an ISSN-L"),
        BeforeValidator(str.strip),
    ],
    measure: Literal["works", "references"] = "works",
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> CitedCocitationResponse:
    """Journals co-cited with the focus by UT works, most-cited pair
    first, with the embedding-based similar journals annotated."""
    result = await cited_service.cocitation(
        session, institution, filters, focus=focus, measure=measure, limit=limit
    )
    if result is None:
        raise HTTPException(status_code=404)
    return result


@router.get("/cocitation/search", response_model=CitedCocitationSearchResponse)
async def cited_cocitation_search(
    session: SessionDep,
    institution: InstitutionDep,
    filters: FiltersDep,
    q: Annotated[str, Query(min_length=1, max_length=100)],
) -> CitedCocitationSearchResponse:
    """Up to 20 cited sources matching a name or ISSN substring, for the
    focus picker."""
    return await cited_service.cocitation_search(session, institution, filters, q)


@router.get("/cocitation.csv")
async def cited_cocitation_csv(
    session: SessionDep,
    institution: InstitutionDep,
    filters: FiltersDep,
    top: Annotated[int, Query(ge=2, le=500, description="Most-cited sources to pair")] = 200,
) -> Response:
    """The journal pair co-citation matrix in long form."""
    return await cited_service.cocitation_csv(session, institution, filters, top=top)
