"""Mapper harvest stage routes (owned by the harvest slice; added later).

The stage slices implement their endpoints here; the platform slice
pre-creates the module and includes its router so the surface layout is
stable from the start.
"""

from fastapi import APIRouter

router = APIRouter()
