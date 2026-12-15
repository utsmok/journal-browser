"""/api/v1/mapper: the literature mapper surface.

Every route answers 404 while `enable_mapper` is off, through one
shared dependency on this router (the same pattern as routers/cited.py).
The platform routes live in platform.py; each later stage slice owns one
of the sibling modules and its router is included here.
"""

from fastapi import APIRouter, Depends, HTTPException

from ...config import get_settings
from . import (
    explorer,
    harvest,
    map,
    platform,
    query,
    screening,
    seeds,
    vocabulary,
    works,
)


async def _mapper_enabled() -> None:
    if not get_settings().enable_mapper:
        raise HTTPException(status_code=404)


router = APIRouter(prefix="/mapper", tags=["mapper"], dependencies=[Depends(_mapper_enabled)])

router.include_router(platform.router)
router.include_router(seeds.router)
router.include_router(explorer.router)
router.include_router(vocabulary.router)
router.include_router(query.router)
router.include_router(harvest.router)
router.include_router(map.router)
router.include_router(screening.router)
router.include_router(works.router)
