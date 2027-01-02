"""/api/v1/mapper: the literature mapper surface.

Every route answers 404 while `enable_mapper` is off, through one
shared dependency on this router (the same pattern as routers/cited.py).
Every route except /status needs the admin bearer token.
The platform routes live in platform.py; each later stage slice owns one
of the sibling modules and its router is included here.
"""

from fastapi import APIRouter, Depends, HTTPException

from ...config import get_settings
from ..admin.auth import require_admin
from . import (
    harvest,
    map,
    platform,
    query,
    screening,
    search,
    seeds,
    vocabulary,
    works,
)


async def _mapper_enabled() -> None:
    if not get_settings().enable_mapper:
        raise HTTPException(status_code=404)


router = APIRouter(prefix="/mapper", tags=["mapper"], dependencies=[Depends(_mapper_enabled)])

router.include_router(platform.public)
for sub in (platform, seeds, vocabulary, query, harvest, map, screening, search, works):
    router.include_router(sub.router, dependencies=[Depends(require_admin)])
