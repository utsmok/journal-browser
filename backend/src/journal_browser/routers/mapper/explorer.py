"""Mapper explorer stage routes: expansion rounds as jobs, the candidate
view with per-score features, and the connector.

The expansion POST always runs as a job (it may fetch and resolve
hundreds of works); the candidate GET and the connector answer from
stored data only and cost nothing.
"""

import logging
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Response
from sqlalchemy.ext.asyncio import async_sessionmaker

from ...db import get_engine
from ...models.mapper import MapperProject
from ...services.mapper import context, expansion, jobs
from ...services.mapper import explorer as explorer_service
from ...services.mapper.context import SessionDep
from . import schemas

logger = logging.getLogger(__name__)

router = APIRouter(tags=["mapper"])

ProjectDep = Annotated[MapperProject, Depends(context.mapper_context)]


@router.post("/projects/{project_id}/explore")
async def start_expansion(
    project: ProjectDep, body: schemas.ExploreIn, response: Response
) -> schemas.ExploreJob:
    """Run one expansion round (foundations, new work, similar,
    recommendations) over the current selection as a job."""
    job_id = await jobs.start(
        project.id,
        "explore",
        lambda handle: _expansion_job(handle, project.id, body.mode, body.round),
    )
    response.status_code = 202
    return schemas.ExploreJob(job_id=job_id)


async def _expansion_job(handle: Any, project_id: str, mode: str, round_no: int) -> dict[str, Any]:
    maker = async_sessionmaker(get_engine(), expire_on_commit=False)
    async with maker() as session:
        return await expansion.expand(handle, session, project_id, mode, round_no)


@router.get("/projects/{project_id}/explore", response_model=schemas.ExplorerOut)
async def explorer_view(project: ProjectDep, session: SessionDep) -> schemas.ExplorerOut:
    """Selection, candidates with their score features, stored edges,
    and the per-round include counts (the stopping line)."""
    view = await explorer_service.explorer_view(session, project.id)
    return _view_out(view)


def _view_out(view: dict[str, Any]) -> schemas.ExplorerOut:
    return schemas.ExplorerOut(
        selection=[schemas.PaperLite(**paper) for paper in view["selection"]],
        candidates=[
            schemas.CandidateOut(
                **{
                    key: value
                    for key, value in paper.items()
                    if key not in ("features", "connections")
                },
                features=schemas.ExplorerFeature(**paper["features"]),
                connections=[
                    schemas.ConnectionOut(**connection) for connection in paper["connections"]
                ],
            )
            for paper in view["candidates"]
        ],
        edges=[(edge[0], edge[1]) for edge in view["edges"]],
        rounds=[schemas.RoundStat(**row) for row in view["rounds"]],
    )


@router.post("/projects/{project_id}/explore/connector", response_model=schemas.ConnectorOut)
async def connector(
    project: ProjectDep, body: schemas.ConnectorIn, session: SessionDep
) -> schemas.ConnectorOut:
    """Shortest citation paths bridging the two groups, over stored
    edges only."""
    paths = await explorer_service.connector(
        session,
        project.id,
        body.group_a,
        body.group_b,
        max_paths=body.max_paths,
    )
    return schemas.ConnectorOut(paths=[schemas.ConnectorPath(**path) for path in paths])
