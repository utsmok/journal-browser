"""/api/v1/{code}/publishers: browsable journals aggregated per publisher."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BeforeValidator
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import get_session
from ..deps import InstitutionDep
from ..schemas import (
    AiPolicyOut,
    CrisGapsResponse,
    DealDiscrepancyRow,
    DealOut,
    JournalListItem,
    OpenalexOnly,
    PartsRollup,
    PublisherDetailResponse,
    PublisherSearchResponse,
    UTAuthorship,
)
from ..services import exports
from ..services import publishers as publishers_service
from ..services.works_query import clamped_year_range
from ..vocab import OaType
from .params import DealFilter

router = APIRouter(prefix="/publishers", tags=["publishers"])

SessionDep = Annotated[AsyncSession, Depends(get_session)]


def _split(raw: str | list | None) -> list[str] | None:
    # "|" not ",": publisher/topic values contain commas and spaces.
    # FastAPI hands list-typed params the assembled list of query values;
    # the frontend sends one pipe-joined key, repeated keys also work.
    if raw is None:
        return None
    if isinstance(raw, list):
        raw = "|".join(raw)
    values = [v for v in raw.split("|") if v]
    return values or None


#: Pipe-joined oa_type multi-select, validated against OaType (422).
OaTypeFilter = Annotated[list[OaType] | None, BeforeValidator(_split), Query(max_length=60)]
#: Pipe-joined quartile multi-select (422 on unknown values).
QuartileFilter = Annotated[
    list[Literal["Q1", "Q2", "Q3", "Q4"]] | None,
    BeforeValidator(_split),
    Query(max_length=20),
]
#: Pipe-joined work-parts multi-select for the CRIS-gap card (422 on
#: unknown values).
PartsFilter = Annotated[
    list[Literal["standalone", "chapter", "part"]] | None,
    BeforeValidator(_split),
    Query(max_length=30),
]


@router.get("", response_model=PublisherSearchResponse)
async def search_publishers(
    session: SessionDep,
    institution: InstitutionDep,
    q: Annotated[str | None, Query(max_length=200)] = None,
    oa_type: OaTypeFilter = None,
    deal: DealFilter = None,
    quartile: QuartileFilter = None,
    topic: Annotated[str | None, Query(max_length=1000)] = None,
    size: Annotated[str | None, Query(max_length=20)] = None,
    has_apc: bool | None = None,
    has_works: bool | None = None,
    sort: Annotated[
        str | None, Query(pattern="^(relevance|name|journals|works|deals|apc)$")
    ] = None,
    dir: Annotated[str | None, Query(pattern="^(asc|desc)$")] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = publishers_service.DEFAULT_LIMIT,
    include_facets: bool = True,
    year_from: Annotated[
        int | None,
        Query(
            ge=1900,
            le=2100,
            description="Publication-year range start (clamped to the "
            "institution's data window; default: the full window)",
        ),
    ] = None,
    year_to: Annotated[
        int | None,
        Query(
            ge=1900,
            le=2100,
            description="Publication-year range end (clamped to the "
            "institution's data window; default: the full window)",
        ),
    ] = None,
) -> PublisherSearchResponse:
    # Pipe-joined multi-selects, OR'd within a dimension, AND'd across
    # dimensions. Values validate at the boundary (422); size stays a
    # hand-checked bucket list.
    oa_types = [t.value for t in oa_type] if oa_type else None
    quartiles = [str(q) for q in quartile] if quartile else None
    sizes = _split(size)
    if unknown := [v for v in sizes or [] if v not in publishers_service.SIZE_BUCKETS]:
        raise HTTPException(status_code=400, detail=f"unknown size: {unknown}")
    result = await publishers_service.search_publishers(
        session,
        institution_id=institution.id,
        q=q,
        oa_types=oa_types,
        deal=deal or "any",
        quartiles=quartiles,
        topic=_split(topic),
        sizes=sizes,
        has_apc=has_apc,
        has_works=has_works,
        sort=sort,
        dir=dir,
        offset=offset,
        limit=limit,
        include_facets=include_facets,
        years=clamped_year_range(institution, year_from, year_to),
    )
    return PublisherSearchResponse(**result)


# Before the {name:path} detail route: the path converter would otherwise
# swallow the export suffix.
@router.get("/{name:path}/openalex-only.csv")
async def publisher_openalex_only_csv(
    name: str,
    session: SessionDep,
    institution: InstitutionDep,
    year_from: Annotated[
        int | None,
        Query(
            ge=1900,
            le=2100,
            description="Publication-year range start (clamped to the "
            "institution's data window; default: the full window)",
        ),
    ] = None,
    year_to: Annotated[
        int | None,
        Query(
            ge=1900,
            le=2100,
            description="Publication-year range end (clamped to the "
            "institution's data window; default: the full window)",
        ),
    ] = None,
    parts: PartsFilter = None,
) -> Response:
    """Uncapped CSV of the publisher group's CRIS-gap (OpenAlex-only) list."""
    return await exports.publisher_openalex_only_csv(
        session,
        institution,
        name,
        year_range=clamped_year_range(institution, year_from, year_to),
        parts=list(parts) if parts else None,
    )


@router.get("/{name:path}/cris-gaps", response_model=CrisGapsResponse)
async def publisher_cris_gaps(
    name: str,
    session: SessionDep,
    institution: InstitutionDep,
    year_from: Annotated[
        int | None,
        Query(
            ge=1900,
            le=2100,
            description="Publication-year range start (clamped to the "
            "institution's data window; default: the full window)",
        ),
    ] = None,
    year_to: Annotated[
        int | None,
        Query(
            ge=1900,
            le=2100,
            description="Publication-year range end (clamped to the "
            "institution's data window; default: the full window)",
        ),
    ] = None,
    parts: PartsFilter = None,
) -> CrisGapsResponse:
    """Lazy-loaded CRIS-gap + book-chapter rollup for one publisher."""
    gaps = await publishers_service.publisher_cris_gaps(
        session,
        institution,
        name,
        years=clamped_year_range(institution, year_from, year_to),
        parts=list(parts) if parts else None,
    )
    if gaps is None:
        raise HTTPException(status_code=404, detail="publisher not found")
    return CrisGapsResponse(
        openalex_only=OpenalexOnly(**gaps["openalex_only"]),
        chapter_rollup=PartsRollup(**gaps["chapter_rollup"]),
    )


@router.get("/{name:path}", response_model=PublisherDetailResponse)
async def publisher_detail(
    name: str,
    session: SessionDep,
    institution: InstitutionDep,
    year_from: Annotated[
        int | None,
        Query(
            ge=1900,
            le=2100,
            description="Publication-year range start (clamped to the "
            "institution's data window; default: the full window)",
        ),
    ] = None,
    year_to: Annotated[
        int | None,
        Query(
            ge=1900,
            le=2100,
            description="Publication-year range end (clamped to the "
            "institution's data window; default: the full window)",
        ),
    ] = None,
    parts: PartsFilter = None,
    include_gaps: bool = True,
) -> PublisherDetailResponse:
    detail = await publishers_service.publisher_detail(
        session,
        institution,
        name,
        years=clamped_year_range(institution, year_from, year_to),
        parts=list(parts) if parts else None,
        include_gaps=include_gaps,
    )
    if detail is None:
        raise HTTPException(status_code=404, detail="publisher not found")
    return PublisherDetailResponse(
        publisher=detail["publisher"],
        journals=[JournalListItem(**item) for item in detail["journals"]],
        deals=[
            DealOut(
                **{f: deal[f] for f in DealOut.model_fields if f in deal},
                publisher_name=publisher_name,
                covers_in_group=n_covered,
            )
            for deal, publisher_name, n_covered in detail["deals"]
        ],
        deal_discrepancies=[DealDiscrepancyRow(**row) for row in detail["deal_discrepancies"]],
        n_discrepancies=detail["n_discrepancies"],
        works_by_year=detail["works_by_year"],
        ut_authorship=UTAuthorship(**detail["ut_authorship"]),
        openalex_only=OpenalexOnly(**detail["openalex_only"]),
        chapter_rollup=PartsRollup(**detail["chapter_rollup"]),
        ai_policy=AiPolicyOut(**detail["ai_policy"]) if detail["ai_policy"] else None,
    )
