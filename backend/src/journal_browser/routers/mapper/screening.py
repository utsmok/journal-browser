"""Screening stage routes plus the inspector's OpenAIRE funding block and
the optional-model endpoints (SapBERT synonyms, model availability).

The screening model and stopping rule run in the browser; these routes
carry the texts it ranks and store the labels it produces.
"""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from ...db import get_session
from ...models import MapperProject, MapperWork
from ...services.mapper import context, entities, options, projects_openaire, screening
from . import schemas

logger = logging.getLogger(__name__)

router = APIRouter(tags=["mapper-screening"])

SessionDep = Annotated[AsyncSession, Depends(get_session)]
ProjectDep = Annotated[MapperProject, Depends(context.mapper_context)]


def _paper_out(paper, work) -> schemas.PaperOut:
    return schemas.PaperOut(
        work_id=paper.work_id,
        state=paper.state,
        round=paper.round,
        note=paper.note,
        screening_label=paper.screening_label,
        provenance=paper.provenance or [],
        updated_at=paper.updated_at,
        work=schemas.WorkSummary(
            id=work.id,
            title=work.title,
            year=work.year,
            type=work.type,
            venue=work.venue,
            doi=work.doi,
            openalex_id=work.openalex_id,
            cited_by=work.cited_by or {},
            sources=work.sources or [],
            is_retracted=work.is_retracted,
        ),
    )


@router.get("/projects/{project_id}/screening/items", response_model=schemas.ScreeningItemsOut)
async def screening_items(project: ProjectDep, session: SessionDep) -> schemas.ScreeningItemsOut:
    """The queue's raw material: every project paper with its text, label
    and state. The browser builds the TF-IDF + naive Bayes model from it."""
    rows = await screening.items(session, project.id)
    return schemas.ScreeningItemsOut(items=[schemas.ScreeningItemOut(**row) for row in rows])


@router.post("/projects/{project_id}/screening/label", response_model=schemas.PaperOut)
async def screening_label(
    project: ProjectDep,
    body: schemas.ScreeningLabelIn,
    session: SessionDep,
) -> schemas.PaperOut:
    """Store one include/exclude decision (or ``label: null`` to undo) and
    the state it implies; the reason becomes the paper note."""
    try:
        paper = await screening.set_label(
            session, project.id, body.work_id, body.label, reason=body.reason
        )
    except LookupError:
        raise HTTPException(status_code=404) from None
    work = await session.get(MapperWork, body.work_id)
    assert work is not None
    return _paper_out(paper, work)


@router.get("/projects/{project_id}/openaire/projects", response_model=schemas.OpenaireProjectsOut)
async def openaire_projects(
    project: ProjectDep,
    session: SessionDep,
    work_id: int | None = None,
) -> schemas.OpenaireProjectsOut:
    """Funders and grants behind the included papers, via the registered
    OpenAIRE client. Pass ``work_id`` for one inspector record."""
    return schemas.OpenaireProjectsOut(
        **await projects_openaire.funding(session, project.id, work_id)
    )


@router.get("/projects/{project_id}/options/status", response_model=schemas.OptionsStatusOut)
async def options_status(project: ProjectDep) -> schemas.OptionsStatusOut:
    """Which optional models this server can run (SapBERT synonyms here,
    GLiNER browser-only) and whether SapBERT is already downloaded."""
    status = entities.availability()
    return schemas.OptionsStatusOut(
        sapbert=schemas.OptionStatusOut(**status["sapbert"]),
        gliner=schemas.OptionStatusOut(**status["gliner"]),
    )


@router.post("/projects/{project_id}/options/synonyms", response_model=schemas.SynonymsOut)
async def options_synonyms(
    project: ProjectDep,
    body: schemas.SynonymsIn,
    session: SessionDep,
) -> schemas.SynonymsOut:
    """SapBERT synonym suggestions: nearest candidates for each term in
    the UMLS-trained embedding space. Off by default (UMLS license
    question): the project must opt in with ``settings.sapbert: true``."""
    if not (project.settings or {}).get("sapbert"):
        raise HTTPException(status_code=403, detail="sapbert_disabled")
    try:
        result = await options.synonyms(
            body.terms, body.candidates, threshold=body.threshold, top_k=body.top_k
        )
    except options.SapbertUnavailable as error:
        logger.info("sapbert unavailable: %s", error)
        raise HTTPException(status_code=503, detail="sapbert_unavailable") from None
    return schemas.SynonymsOut(
        synonyms={
            term: [schemas.SynonymHit(**hit) for hit in hits] for term, hits in result.items()
        }
    )
