"""Vocabulary and topics routes: phrase suggestions, grounding, keyness,
term checks, missing concepts, and the topic crosswalk.

Everything answers synchronously except the background sample harvest,
which runs as a mapper job (ten paged OpenAlex calls).
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from ...db import get_session
from ...models import MapperProject, MapperWork
from ...services.mapper import context, jobs, termchecks, topics, vocabulary
from ...services.mapper import grounding as grounding_service
from ...services.mapper import works as works_service

router = APIRouter(tags=["mapper-vocabulary"])

SessionDep = Annotated[AsyncSession, Depends(get_session)]
ProjectDep = Annotated[MapperProject, Depends(context.mapper_context)]


# --- request and response models (vocabulary-owned) -------------------


class GroundIn(BaseModel):
    terms: list[str] = Field(min_length=1, max_length=grounding_service.MAX_TERMS)
    with_text: bool = False
    pool: list[str] = Field(default_factory=list, max_length=300)


class TopicLinkRow(BaseModel):
    scheme_a: str
    term_a: str
    scheme_b: str
    term_b: str


class PublishedIn(BaseModel):
    source: str = Field(min_length=1, max_length=100)
    links: list[TopicLinkRow] = Field(min_length=1, max_length=5000)


class CrosswalkIn(BaseModel):
    with_validation: bool = False
    with_embedding: bool = False


class ProbeIn(BaseModel):
    term: str = Field(min_length=2, max_length=200)


class SideBySideOut(BaseModel):
    work_id: int
    groups: list[dict[str, Any]]


# --- phrases and grounding --------------------------------------------


@router.post("/projects/{project_id}/vocabulary/phrases")
async def suggest_phrases(project: ProjectDep, session: SessionDep) -> dict[str, Any]:
    """Candidate phrases from the brief and the core papers, MMR-ranked,
    with the abbreviation pairs found in the same texts."""
    return await vocabulary.suggest_phrases(session, project)


@router.post("/projects/{project_id}/vocabulary/ground")
async def ground_terms(project: ProjectDep, body: GroundIn) -> dict[str, Any]:
    """Ground terms against OpenAlex, MeSH, PubMed, OLS and PubTator;
    pool phrases come back as similar-term candidates."""
    pool: dict[str, list[float]] | None = None
    if body.pool:
        vectors = await works_service.embed_texts(body.pool)
        pool = dict(zip(body.pool, vectors, strict=True))
    results = await grounding_service.ground_terms(body.terms, pool=pool, with_text=body.with_text)
    return {"terms": results}


# --- keyness -----------------------------------------------------------


@router.get("/projects/{project_id}/vocabulary/background")
async def background_status(project: ProjectDep, session: SessionDep) -> dict[str, Any]:
    """Whether the background sample exists (the keyness gate)."""
    return {"background": await vocabulary.background_status(session, project.id)}


@router.post("/projects/{project_id}/vocabulary/background")
async def start_background(project: ProjectDep) -> dict[str, str]:
    """Harvest the 2000-work background sample (seed 42) as a job."""
    job_id = await jobs.start(project.id, "vocabulary-background", vocabulary.harvest_background)
    return {"job_id": job_id}


@router.post("/projects/{project_id}/vocabulary/keyness")
async def keyness(
    project: ProjectDep, session: SessionDep, body: dict[str, Any] | None = None
) -> dict[str, Any]:
    """G2 keyness of the vocabulary terms against the background sample;
    `approach: "objective"` keeps the top 20% of seed-frequent terms and
    reranks by background rarity instead."""
    terms = (body or {}).get("terms")
    if terms is not None and not isinstance(terms, list):
        raise HTTPException(status_code=422, detail="terms must be a list")
    approach = (body or {}).get("approach") or "keyness"
    if approach not in vocabulary.KEYNESS_APPROACHES:
        raise HTTPException(
            status_code=422,
            detail=f"approach must be one of {', '.join(vocabulary.KEYNESS_APPROACHES)}",
        )
    try:
        return await vocabulary.run_keyness(session, project, terms=terms, approach=approach)
    except LookupError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


# --- probe search -------------------------------------------------------


@router.post("/projects/{project_id}/vocabulary/probe")
async def probe(project: ProjectDep, session: SessionDep, body: ProbeIn) -> dict[str, Any]:
    """One priced OpenAlex search for a term: hits plus core-paper
    overlap, the check a similar term needs before it is accepted."""
    try:
        return await vocabulary.probe_term(session, project, body.term.strip())
    except RuntimeError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error


# --- term checks and missing concepts ----------------------------------


@router.post("/projects/{project_id}/vocabulary/checks")
async def run_checks(
    project: ProjectDep, session: SessionDep, body: dict[str, Any] | None = None
) -> dict[str, Any]:
    """The five term checks; `only` limits the run to those term texts."""
    only = (body or {}).get("only")
    if only is not None and not isinstance(only, list):
        raise HTTPException(status_code=422, detail="only must be a list")
    return await termchecks.run_checks(session, project, only=only)


@router.post("/projects/{project_id}/vocabulary/missing")
async def missing_concepts(project: ProjectDep, session: SessionDep) -> dict[str, Any]:
    """Term groups from the harvest's co-occurrence network that no
    concept covers."""
    return await vocabulary.missing_concepts(session, project)


# --- topics ------------------------------------------------------------


@router.get("/projects/{project_id}/topics/side-by-side", response_model=SideBySideOut)
async def topics_side_by_side(
    project: ProjectDep,
    session: SessionDep,
    work_id: Annotated[int, Query()],
) -> SideBySideOut:
    """One work's topic chips grouped per the DESIGN ladder."""
    work = await session.get(MapperWork, work_id)
    if work is None:
        raise HTTPException(status_code=404)
    result = await topics.side_by_side(session, project, work)
    return SideBySideOut(work_id=result["work_id"], groups=result["groups"])


@router.post("/projects/{project_id}/topics/crosswalk")
async def build_crosswalk(
    project: ProjectDep, session: SessionDep, body: CrosswalkIn | None = None
) -> dict[str, Any]:
    """Rebuild the co-assignment links; `validate` adds the 80/20
    held-out rank check, `with_embedding` also stores cross-scheme
    label matches by embedding similarity (method `embedding`, kept out
    of the query evidence)."""
    result: dict[str, Any] = await topics.build_crosswalk(session, project)
    if body and body.with_validation:
        result["validation"] = await topics.validate_holdout(session, project)
    if body and body.with_embedding:
        result["embedding"] = await topics.build_embedding_links(session, project)
    return result


@router.get("/projects/{project_id}/topics/consensus")
async def consensus_groups(project: ProjectDep, session: SessionDep) -> dict[str, Any]:
    """Topic label groups tied together by exact, published or
    co-assignment links; map axes use them as rows."""
    return await topics.consensus_groups(session, project)


@router.post("/projects/{project_id}/topics/published")
async def load_published(
    project: ProjectDep, session: SessionDep, body: PublishedIn
) -> dict[str, Any]:
    """Load a published crosswalk table (method `published`)."""
    loaded = await topics.load_published(
        session, project.id, [link.model_dump() for link in body.links], body.source
    )
    return {"loaded": loaded}
