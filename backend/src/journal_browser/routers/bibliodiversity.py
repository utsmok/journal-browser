"""/api/v1/{code}/bibliodiversity: the institution's publishing-portfolio
indicators (services/bibliodiversity.portfolio), cached snapshot-style
until the next harvest bump or 24h."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import get_session
from ..deps import InstitutionDep
from ..queries import cache_epoch
from ..schemas import BibliodiversityResponse
from ..services import bibliodiversity
from ..services.cache import SNAPSHOT_CACHE, SNAPSHOT_TTL, cache_fetch, cache_put

router = APIRouter(prefix="/bibliodiversity", tags=["bibliodiversity"])

SessionDep = Annotated[AsyncSession, Depends(get_session)]


@router.get("", response_model=BibliodiversityResponse)
async def institution_bibliodiversity(
    session: SessionDep,
    institution: InstitutionDep,
    years: Annotated[
        int,
        Query(
            ge=1,
            le=15,
            description="Window length in complete years, counted back "
            "from this year (which stays excluded until it is over)",
        ),
    ] = 5,
) -> BibliodiversityResponse:
    epoch = await cache_epoch(session)
    cache_key: tuple[Any, ...] = (
        "bibliodiversity",
        institution.id,
        epoch,
        years,
    )
    hit = await cache_fetch(SNAPSHOT_CACHE, cache_key, SNAPSHOT_TTL)
    if hit is not None:
        return BibliodiversityResponse(**hit)
    value = await bibliodiversity.portfolio(session, institution, years)
    cache_put(SNAPSHOT_CACHE, cache_key, value)
    return BibliodiversityResponse(**value)
