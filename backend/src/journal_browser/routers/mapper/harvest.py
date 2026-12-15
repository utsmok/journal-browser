"""Mapper harvest routes: start the query-run harvest job and read the
last run's summary. Job progress and cancellation use the platform job
endpoints (`GET /projects/{pid}/jobs/{job_id}`, `POST .../cancel`)."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from ...db import get_session
from ...models import MapperProject
from ...services.mapper import context
from ...services.mapper import harvest as harvest_service

router = APIRouter(tags=["mapper-harvest"])

SessionDep = Annotated[AsyncSession, Depends(get_session)]
ProjectDep = Annotated[MapperProject, Depends(context.mapper_context)]


class HarvestStartIn(BaseModel):
    """The tree to harvest; omitted means the stored one. ``limit``
    caps the fetched works (cursor paging past a few thousand pages
    needs an OpenAlex key anyway)."""

    tree: dict[str, Any] | None = None
    limit: int = Field(default=10_000, ge=1, le=100_000)


class HarvestJobOut(BaseModel):
    """Accepted; poll the job endpoint for progress."""

    job_id: str


class HarvestOut(BaseModel):
    """The summary of one harvest run."""

    query_string: str
    filter: dict[str, Any]
    scope: dict[str, Any]
    warnings: list[str]
    total: int
    fetched: int
    added: int
    round: int
    limit: int
    job_id: str
    at: str


@router.post("/projects/{project_id}/harvest/start", response_model=HarvestJobOut)
async def start_harvest(
    project: ProjectDep, body: HarvestStartIn, response: Response
) -> HarvestJobOut:
    """Run the compiled query as a background job: page the results into
    the work store and add new works as candidates with the query clause
    in their provenance."""
    job_id = await harvest_service.start(project.id, body.tree, limit=body.limit)
    response.status_code = 202
    return HarvestJobOut(job_id=job_id)


@router.get("/projects/{project_id}/harvest/latest", response_model=HarvestOut | None)
async def latest_harvest(project: ProjectDep, session: SessionDep) -> HarvestOut | None:
    """The last harvest run's summary, or null before the first run."""
    data = await harvest_service.latest(session, project.id)
    return HarvestOut(**data) if data else None
