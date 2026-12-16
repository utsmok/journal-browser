"""Mapper search workspace routes (docs/dev/lit-wizard/REVAMP.md).

A run fans every enabled method out over the stored inputs as one job;
the results GET ranks the union from stored data only and costs nothing.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response

from ...models.mapper import MapperProject
from ...services.mapper import context
from ...services.mapper import search as search_service
from ...services.mapper.context import SessionDep
from . import schemas

router = APIRouter(tags=["mapper"])

ProjectDep = Annotated[MapperProject, Depends(context.mapper_context)]


@router.post("/projects/{project_id}/search", status_code=202)
async def start_search(project: ProjectDep, response: Response) -> schemas.SearchJob:
    """Run every enabled method on the stored inputs, then rank."""
    job_id = await search_service.start(project.id)
    response.status_code = 202
    return schemas.SearchJob(job_id=job_id)


@router.post("/projects/{project_id}/search/price")
async def search_price(project: ProjectDep, session: SessionDep) -> schemas.SearchPriceOut:
    """The estimate of the next run; no network."""
    return schemas.SearchPriceOut(**await search_service.price(session, project))


@router.post("/projects/{project_id}/search/expand", status_code=202)
async def expand(
    project: ProjectDep, body: schemas.SearchExpandIn, session: SessionDep, response: Response
) -> schemas.SearchJob:
    """Add the references or citing works of these results, then run."""
    job_id = await search_service.expand(session, project, body.work_ids, body.direction)
    response.status_code = 202
    return schemas.SearchJob(job_id=job_id)


@router.get("/projects/{project_id}/results")
async def results(project: ProjectDep, session: SessionDep) -> schemas.ResultsOut:
    """The ranked union of every method's hits, with reasons, clusters,
    edges among the top results, run status and suggestions."""
    return schemas.ResultsOut(**await search_service.results(session, project))


@router.post("/projects/{project_id}/papers/bulk")
async def papers_bulk(
    project: ProjectDep, body: schemas.PapersBulkIn, session: SessionDep
) -> schemas.PapersBulkOut:
    """Set one state on many papers (use as seed, keep, exclude)."""
    updated = await search_service.set_states(session, project.id, body.work_ids, body.state)
    return schemas.PapersBulkOut(updated=updated)


@router.get("/autocomplete/works")
async def autocomplete_works(
    q: Annotated[str, Query(min_length=2, max_length=300)],
) -> list[schemas.AutocompleteWork]:
    """OpenAlex work autocomplete for the seed box (free)."""
    return [schemas.AutocompleteWork(**row) for row in await search_service.autocomplete(q)]
