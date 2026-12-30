"""/api/v1/mapper platform endpoints: status, projects, papers, events,
jobs, usage, key checks, the work inspector, and work lookup.

The whole /mapper prefix answers 404 while JB_ENABLE_MAPPER is off (the
gate lives on the package router in this folder's __init__.py).
"""

import logging
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from ...config import get_settings
from ...db import get_session
from ...models import MapperJob, MapperProject, MapperRequest, MapperWork
from ...services.mapper import clients, context, costs, jobs, projects, works
from ...services.mapper import keys as keys_service
from ...services.mapper.context import keys_from_request
from ...services.mapper.works import Tier
from . import schemas

logger = logging.getLogger(__name__)

router = APIRouter(tags=["mapper"])

SessionDep = Annotated[AsyncSession, Depends(get_session)]
ProjectDep = Annotated[MapperProject, Depends(context.mapper_context)]


def _project_out(project: MapperProject) -> schemas.ProjectOut:
    return schemas.ProjectOut(
        id=project.id,
        name=project.name,
        brief=project.brief,
        institution_code=project.institution_code,
        settings=project.settings or {},
        vocabulary=project.vocabulary or {},
        query_tree=project.query_tree or {},
        map_spec=project.map_spec or {},
        created_at=project.created_at,
        updated_at=project.updated_at,
    )


@router.get("/status", response_model=schemas.StatusOut)
async def status() -> schemas.StatusOut:
    """Feature on plus the knobs a client needs before its first call."""
    settings = get_settings()
    return schemas.StatusOut(
        enabled=True,
        server_budget_usd=settings.mapper_server_budget_usd,
        sources=sorted(keys_service.KEY_SOURCES),
    )


@router.post("/projects", response_model=schemas.ProjectOut)
async def create_project(body: schemas.ProjectCreate, session: SessionDep) -> schemas.ProjectOut:
    project = await projects.create(
        session, name=body.name, brief=body.brief, institution_code=body.institution_code
    )
    return _project_out(project)


@router.get("/projects/{project_id}", response_model=schemas.ProjectOut)
async def get_project(project: ProjectDep) -> schemas.ProjectOut:
    return _project_out(project)


@router.patch("/projects/{project_id}", response_model=schemas.ProjectOut)
async def patch_project(
    project: ProjectDep, body: schemas.ProjectPatch, session: SessionDep
) -> schemas.ProjectOut:
    await projects.update(session, project, **body.model_dump())
    return _project_out(project)


@router.get("/projects/{project_id}/papers", response_model=list[schemas.PaperOut])
async def list_papers(
    project: ProjectDep,
    session: SessionDep,
    state: list[str] | None = None,
) -> list[schemas.PaperOut]:
    pairs = await projects.papers(
        session,
        project.id,
        states=state,
        work_options=(
            load_only(
                MapperWork.id,
                MapperWork.title,
                MapperWork.year,
                MapperWork.type,
                MapperWork.venue,
                MapperWork.doi,
                MapperWork.openalex_id,
                MapperWork.cited_by,
                MapperWork.sources,
                MapperWork.is_retracted,
            ),
        ),
    )
    return [
        schemas.PaperOut(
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
        for paper, work in pairs
    ]


@router.put("/projects/{project_id}/papers/{work_id}", response_model=schemas.PaperOut)
async def put_paper(
    project: ProjectDep, work_id: int, body: schemas.PaperPut, session: SessionDep
) -> schemas.PaperOut:
    if await session.get(MapperWork, work_id) is None:
        raise HTTPException(status_code=404)
    paper = await projects.set_state(
        session,
        project.id,
        work_id,
        body.state,
        provenance=body.provenance,
        round=body.round,
        note=body.note,
    )
    work = await session.get(MapperWork, work_id)
    assert work is not None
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


@router.get("/projects/{project_id}/events", response_model=list[schemas.EventOut])
async def list_events(
    project: ProjectDep, session: SessionDep, limit: int = 100
) -> list[schemas.EventOut]:
    rows = await projects.events(session, project.id, limit=min(limit, 500))
    return [
        schemas.EventOut(
            id=row.id, kind=row.kind, payload=row.payload or {}, created_at=row.created_at
        )
        for row in rows
    ]


@router.get("/projects/{project_id}/jobs/{job_id}", response_model=schemas.JobOut)
async def get_job(project: ProjectDep, job_id: str, session: SessionDep) -> schemas.JobOut:
    row = await jobs.get(session, job_id)
    if row is None or row.project_id != project.id:
        raise HTTPException(status_code=404)
    return _job_out(row)


@router.post("/projects/{project_id}/jobs/{job_id}/cancel", response_model=schemas.JobOut)
async def cancel_job(project: ProjectDep, job_id: str, session: SessionDep) -> schemas.JobOut:
    row = await jobs.get(session, job_id)
    if row is None or row.project_id != project.id:
        raise HTTPException(status_code=404)
    await jobs.cancel(job_id)
    await session.rollback()  # pick up the row the task rewrites
    row = await jobs.get(session, job_id)
    assert row is not None
    return _job_out(row)


def _job_out(row: MapperJob) -> schemas.JobOut:
    return schemas.JobOut(
        id=row.id,
        kind=row.kind,
        status=row.status,
        progress=row.progress or {},
        result=row.result,
        error=row.error,
        created_at=row.created_at,
        started_at=row.started_at,
        finished_at=row.finished_at,
    )


@router.get("/projects/{project_id}/usage", response_model=schemas.UsageOut)
async def usage(project: ProjectDep, session: SessionDep) -> schemas.UsageOut:
    """Bottom-bar numbers: calls and cost today by source and class,
    cache hits, the remaining server budget, and the OpenAlex /
    OpenAIRE limits a user key or the registered client runs against."""
    settings = get_settings()
    start = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    rows = await session.execute(
        select(
            MapperRequest.source,
            MapperRequest.call_class,
            func.count().label("calls"),
            func.sum(MapperRequest.cost_usd).label("cost"),
            func.count().filter(MapperRequest.cache_hit.is_(True)).label("cache_hits"),
        )
        .where(MapperRequest.project_id == project.id, MapperRequest.created_at >= start)
        .group_by(MapperRequest.source, MapperRequest.call_class)
    )
    usage_rows = [
        schemas.UsageRow(
            source=source,
            call_class=call_class,
            calls=calls,
            cost_usd=float(cost or 0.0),
            cache_hits=cache_hits,
        )
        for source, call_class, calls, cost, cache_hits in rows.all()
    ]
    cost_today = sum(row.cost_usd for row in usage_rows)
    cache_hits = sum(row.cache_hits for row in usage_rows)
    spent = await costs.spent_today(session, project.id)
    openaire_hour_start = datetime.now(UTC) - timedelta(hours=1)
    openaire_calls = (
        await session.scalar(
            select(func.count()).where(
                MapperRequest.project_id == project.id,
                MapperRequest.source == "openaire",
                MapperRequest.created_at >= openaire_hour_start,
            )
        )
        or 0
    )
    openalex_remaining: float | None = None
    keys = context.current_keys.get()
    if keys.openalex:
        try:
            client = await clients.openalex()
            rate = await client.rate_limit()
            if rate.rate_limit is not None and rate.rate_limit.daily_remaining_usd is not None:
                openalex_remaining = float(rate.rate_limit.daily_remaining_usd)
                if (
                    hasattr(rate.rate_limit, "endpoint_costs_usd")
                    and rate.rate_limit.endpoint_costs_usd
                ):
                    costs.update_prices(rate.rate_limit.endpoint_costs_usd)
        except Exception:
            logger.info("openalex rate_limit check failed", exc_info=True)
    remaining = settings.mapper_server_budget_usd - spent if settings.openalex_api_key else None
    return schemas.UsageOut(
        rows=usage_rows,
        cost_today=cost_today,
        cache_hits_today=cache_hits,
        server_budget_usd=settings.mapper_server_budget_usd,
        server_spent_today=spent,
        server_remaining_usd=remaining,
        openalex_daily_remaining_usd=openalex_remaining,
        openaire_calls_this_hour=openaire_calls,
        routing_degraded=(
            schemas.DegradedRouting(**info)
            if (info := await projects.degraded_routing(session, project.id)) is not None
            else None
        ),
    )


@router.get("/projects/{project_id}/jobs", response_model=list[schemas.JobOut])
async def list_jobs(project: ProjectDep, session: SessionDep) -> list[schemas.JobOut]:
    """Live (queued or running) jobs of the project, newest first. The
    bottom bar's job count; finished rows are left to their polling
    callers (GET /jobs/{job_id})."""
    rows = await jobs.running_jobs(session, project.id)
    return [_job_out(row) for row in rows]


@router.get("/projects/{project_id}/staleness", response_model=schemas.StalenessOut)
async def staleness(project: ProjectDep, session: SessionDep) -> schemas.StalenessOut:
    """Whether stored stage results are out of date against the inputs
    they were built from: the screening harvest against the current
    query and settings, the map artifacts against the spec, institution
    and harvest."""
    info = await projects.staleness(session, project)
    return schemas.StalenessOut(
        harvest=schemas.StalenessResult(**info["harvest"]),
        map=schemas.StalenessResult(**info["map"]),
    )


async def _check_sources(keys: keys_service.MapperKeys) -> dict[str, bool]:
    results: dict[str, bool] = {}
    if keys.openalex:
        try:
            client = await clients.openalex()
            rate = await client.rate_limit()
            # An unknown key still answers 200, as a keyless caller with no daily budget.
            results["openalex"] = (
                rate.rate_limit is not None and rate.rate_limit.daily_remaining_usd is not None
            )
        except Exception:
            logger.info("mapper openalex key check failed", exc_info=True)
            results["openalex"] = False
    if keys.semanticscholar:
        try:
            client = await clients.semanticscholar()
            await client.works.first({"title.search": "test"})
            results["semanticscholar"] = True
        except Exception:
            logger.info("mapper semanticscholar key check failed", exc_info=True)
            results["semanticscholar"] = False
    return results


@router.post("/keys/check", response_model=schemas.KeysCheckOut)
async def check_keys(request: Request, session: SessionDep) -> schemas.KeysCheckOut:
    """Validate the browser's keys: OpenAlex through rate_limit, Semantic
    Scholar through one call. Sources without a key are absent-ok (they
    fall back to the shared pool)."""
    keys = keys_from_request(request)
    # No project dependency sets the keys here; without this the client
    # getters would check the server key instead of the browser's.
    keys_token = context.current_keys.set(keys)
    try:
        results = await _check_sources(keys)
    finally:
        context.current_keys.reset(keys_token)
    settings = get_settings()
    spent = await costs.spent_today(session, context.current_project.get() or "")
    remaining = settings.mapper_server_budget_usd - spent if settings.openalex_api_key else None
    return schemas.KeysCheckOut(
        sources=results,
        budget=schemas.BudgetOut(
            server_budget_usd=settings.mapper_server_budget_usd,
            server_spent_today=spent,
            server_remaining_usd=remaining,
        ),
    )


@router.get("/works/{work_id}", response_model=schemas.WorkOut)
async def get_work(work_id: int, session: SessionDep) -> schemas.WorkOut:
    """The inspector record of one fused work."""
    work = await session.get(MapperWork, work_id)
    if work is None:
        raise HTTPException(status_code=404)
    return _work_out(work)


def _work_out(work: MapperWork) -> schemas.WorkOut:
    return schemas.WorkOut(
        id=work.id,
        canonical_id=work.canonical_id,
        doi=work.doi,
        openalex_id=work.openalex_id,
        pmid=work.pmid,
        pmcid=work.pmcid,
        arxiv_id=work.arxiv_id,
        s2_id=work.s2_id,
        title=work.title,
        year=work.year,
        type=work.type,
        venue=work.venue,
        abstract=work.abstract,
        language=work.language,
        is_retracted=work.is_retracted,
        cited_by=work.cited_by or {},
        topics=work.topics or [],
        authors=work.authors or [],
        referenced_openalex_ids=work.referenced_openalex_ids or [],
        related_openalex_ids=work.related_openalex_ids or [],
        per_source=work.per_source or {},
        sources=work.sources or [],
        tier=work.tier,
        fetched_at=work.fetched_at,
        fused_at=work.fused_at,
    )


LOOKUP_SYNC_LIMIT = 25


@router.post("/projects/{project_id}/works/lookup")
async def lookup_works(
    project: ProjectDep,
    body: schemas.LookupIn,
    session: SessionDep,
    response: Response,
) -> schemas.LookupSync | schemas.LookupJob:
    """Resolve ids to mapper_works rows. Up to 25 ids answer inline;
    larger lists run as a job (the response names it). The job copies
    this request's context, so its API calls use the requester's keys."""
    if len(body.ids) <= LOOKUP_SYNC_LIMIT:
        resolved = await works.lookup(session, body.ids, tier=body.tier, settings=project.settings)
        return schemas.LookupSync(works=resolved)
    job_id = await jobs.start(
        project.id,
        "works-lookup",
        lambda handle: _lookup_job(handle, body.ids, body.tier, project.settings),
    )
    response.status_code = 202
    return schemas.LookupJob(job_id=job_id)


async def _lookup_job(
    handle: Any,
    ids: list[str],
    tier: Tier,
    settings: dict[str, Any] | None,
) -> dict[str, Any]:
    """The job side of a large lookup: own session, own progress."""
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from ...db import get_engine

    handle.progress(total=len(ids))
    maker = async_sessionmaker(get_engine(), expire_on_commit=False)
    async with maker() as session:
        resolved = await works.lookup(session, ids, tier=tier, settings=settings)
        handle.progress(resolved=len(resolved))
        return {"works": resolved}
