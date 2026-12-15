"""Mapper seeds stage routes: seed import (any id form, full tier,
marked core) and reference/title matching with confirmation.

Up to 25 ids answer inline; a larger pasted list runs as a job (the
response names it) so the request cannot hit the server timeout. The
job copies the requester's contextvars, so its canon calls carry the
browser's keys.
"""

import logging
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import ValidationError

from ...db import get_engine
from ...models.mapper import MapperProject
from ...services.mapper import context, jobs
from ...services.mapper import institution as institution_service
from ...services.mapper import seeds as seeds_service
from ...services.mapper.context import SessionDep
from . import schemas

logger = logging.getLogger(__name__)

router = APIRouter(tags=["mapper"])

ProjectDep = Annotated[MapperProject, Depends(context.mapper_context)]

#: Lists above this size run as a job (the platform lookup uses the same
#: threshold).
SEED_SYNC_LIMIT = 25


@router.get("/projects/{project_id}/seeds/pure", response_model=schemas.PureSearchOut)
async def search_pure(
    project: ProjectDep, session: SessionDep, author: Annotated[str, Query(min_length=2)]
) -> schemas.PureSearchOut:
    """The project institution's Pure works whose author name matches,
    with the OpenAlex id (or DOI) the import takes."""
    institution = await institution_service.resolve(session, project.institution_code)
    report = await seeds_service.search_pure(session, institution, author)
    return schemas.PureSearchOut(
        institution=report["institution"],
        rows=[schemas.PureWorkRow(**row) for row in report["rows"]],
    )


@router.post("/projects/{project_id}/seeds/import")
async def import_seeds(
    project: ProjectDep,
    body: schemas.SeedImportIn,
    session: SessionDep,
    response: Response,
) -> schemas.SeedImportOut | schemas.SeedImportJob:
    """Resolve ids and mark the works core. Large lists run as a job."""
    if len(body.ids) <= SEED_SYNC_LIMIT:
        return await _run_import(session, project, body.ids)
    job_id = await jobs.start(
        project.id,
        "seeds-import",
        lambda handle: _import_job(handle, body.ids),
    )
    response.status_code = 202
    return schemas.SeedImportJob(job_id=job_id)


async def _run_import(
    session: Any, project: MapperProject, ids: list[str]
) -> schemas.SeedImportOut:
    report = await seeds_service.import_ids(session, project, ids)
    return schemas.SeedImportOut(
        imported=[schemas.SeedImportRow(**row) for row in report["imported"]],
        unmatched=report["unmatched"],
    )


async def _import_job(handle: Any, ids: list[str]) -> dict[str, Any]:
    """The job side of a large import: own session, own progress."""
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from ...models.mapper import MapperProject as Project

    handle.progress(total=len(ids))
    maker = async_sessionmaker(get_engine(), expire_on_commit=False)
    async with maker() as session:
        project = await session.get(Project, handle.project_id)
        if project is None:
            raise LookupError("project vanished mid-job")
        report = await seeds_service.import_ids(session, project, ids)
        handle.progress(imported=len(report["imported"]))
        return report


@router.post("/projects/{project_id}/seeds/match", response_model=list[schemas.ReferenceMatchRow])
async def match_references(
    project: ProjectDep, body: schemas.SeedMatchIn
) -> list[schemas.ReferenceMatchRow]:
    """Match pasted references against Crossref and OpenAlex.

    Candidates at 0.95+ answer ``auto``; 0.85 to 0.95 answer ``confirm``
    so the user decides; below that ``none``. The confirmed OpenAlex ids
    go through seed import afterwards."""
    try:
        rows = await seeds_service.match_references([ref.model_dump() for ref in body.references])
    except ValidationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return [schemas.ReferenceMatchRow(**row) for row in rows]
