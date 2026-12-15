"""Mapper query-stage routes: compile preview, live counts with core
coverage, revision suggestions, and price previews.

The tree comes from the request body when given (so the stage can show
counts for unsaved edits) and falls back to the stored project tree.
"""

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from ...db import get_session
from ...models import MapperProject
from ...services.mapper import compile as compile_mod
from ...services.mapper import context
from ...services.mapper import projects as projects_service
from ...services.mapper import query as query_service

router = APIRouter(tags=["mapper-query"])

SessionDep = Annotated[AsyncSession, Depends(get_session)]
ProjectDep = Annotated[MapperProject, Depends(context.mapper_context)]


class QueryIn(BaseModel):
    """A tree to evaluate; omitted means the stored one."""

    tree: dict[str, Any] | None = None


class DialectQueryOut(BaseModel):
    """One dialect's compiled query string plus its warnings."""

    query: str
    warnings: list[str]


class DialectsOut(BaseModel):
    epmc: DialectQueryOut
    pubmed: DialectQueryOut
    s2: DialectQueryOut


class PreviewOut(BaseModel):
    """Local compile of a tree: OpenAlex params plus the export string."""

    filter: dict[str, Any]
    query_string: str
    warnings: list[str]
    n_terms: int
    n_blocks: int
    scope: dict[str, Any]
    dialects: DialectsOut


class TermCountOut(BaseModel):
    id: str
    block_id: str | None
    count: int
    core: int
    unique: int
    unique_local: int


class BlockCountOut(BaseModel):
    id: str
    count: int
    core: int
    refine: bool
    unique: int
    expand: int
    expand_local: int


class MissedCandidateOut(BaseModel):
    text: str
    source: str
    works: int
    mesh: str | None = None


class MissedCoreOut(BaseModel):
    work_id: int
    title: str | None
    year: int | None
    missing_blocks: list[str]
    present_terms: list[str]
    candidates: list[MissedCandidateOut] = []


class CoreCoverageOut(BaseModel):
    per_term: dict[str, list[int]]
    per_block: dict[str, list[int]]
    missed: list[MissedCoreOut]


class YearCountOut(BaseModel):
    year: int | None
    count: int


class CountsOut(BaseModel):
    empty: bool
    warnings: list[str]
    query_string: str
    filter: dict[str, Any]
    n_terms: int
    n_blocks: int
    per_term: list[TermCountOut]
    per_block: list[BlockCountOut]
    total: int
    years: list[YearCountOut]
    core: CoreCoverageOut
    refine: list[BlockCountOut]


class SuggestionTermOut(BaseModel):
    text: str
    works: int
    source: str
    mode: Literal["phrase", "stem"] = "phrase"


class SuggestionsOut(BaseModel):
    rm3: list[SuggestionTermOut]
    not_candidates: list[SuggestionTermOut]
    warnings: list[str]


class PriceIn(BaseModel):
    action: str = Field(pattern="^(counts|harvest)$")
    tree: dict[str, Any] | None = None
    total: int | None = Field(default=None, ge=0)


class PriceOut(BaseModel):
    action: str
    calls: dict[str, int]
    usd: float
    pages: int | None = None


def _core_out(coverage: dict[str, Any]) -> CoreCoverageOut:
    return CoreCoverageOut(
        per_term=coverage["per_term"],
        per_block=coverage["per_block"],
        missed=[MissedCoreOut(**row) for row in coverage["missed"]],
    )


@router.post("/projects/{project_id}/query/preview", response_model=PreviewOut)
async def preview(project: ProjectDep, body: QueryIn) -> PreviewOut:
    """Compile a tree locally: OpenAlex filter params, the export
    string, the Europe PMC, PubMed and Semantic Scholar queries,
    warnings, and the project's scope filters. No network."""
    tree = body.tree if body.tree is not None else (project.query_tree or {})
    result = compile_mod.compile(tree)
    dialects = compile_mod.dialects(tree)
    return PreviewOut(
        filter=result["filter"],
        query_string=result["query_string"],
        warnings=result["warnings"],
        n_terms=result["n_terms"],
        n_blocks=result["n_blocks"],
        scope=compile_mod.scope_filters(project),
        dialects=DialectsOut(
            epmc=DialectQueryOut(**dialects["epmc"]),
            pubmed=DialectQueryOut(**dialects["pubmed"]),
            s2=DialectQueryOut(**dialects["s2"]),
        ),
    )


@router.post("/projects/{project_id}/query/counts", response_model=CountsOut)
async def counts(project: ProjectDep, body: QueryIn, session: SessionDep) -> CountsOut:
    """Live counts per term, per block and total, the year histogram,
    local core coverage with the missed-core panel, and refinement
    flags. Filter-only calls, priced in the usage bar."""
    data = await query_service.counts(session, project, body.tree)
    return CountsOut(
        empty=data["empty"],
        warnings=data["warnings"],
        query_string=data["query_string"],
        filter=data["filter"],
        n_terms=data["n_terms"],
        n_blocks=data["n_blocks"],
        per_term=[TermCountOut(**row) for row in data["per_term"]],
        per_block=[BlockCountOut(**row) for row in data["per_block"]],
        total=data["total"],
        years=[YearCountOut(**row) for row in data["years"]],
        core=_core_out(data["core"]),
        refine=[BlockCountOut(**row) for row in data["refine"]],
    )


@router.post("/projects/{project_id}/query/suggest", response_model=SuggestionsOut)
async def suggest(project: ProjectDep, body: QueryIn, session: SessionDep) -> SuggestionsOut:
    """RM3-lite expansion terms from the query's top results and NOT
    candidates from excluded papers."""
    data = await query_service.suggestions(session, project, body.tree)
    return SuggestionsOut(
        rm3=[SuggestionTermOut(**row) for row in data["rm3"]],
        not_candidates=[SuggestionTermOut(**row) for row in data["not_candidates"]],
        warnings=data["warnings"],
    )


class ExportIn(BaseModel):
    """One exported query string (a copy from the export panel)."""

    query: str


@router.post("/projects/{project_id}/query/export", status_code=204)
async def record_export(project: ProjectDep, body: ExportIn, session: SessionDep) -> None:
    """Log an export so the project's report tab shows which query went
    to which database, with the date."""
    await projects_service.log_event(
        session, project.id, "query.export", {"query": body.query.strip()}
    )


@router.post("/projects/{project_id}/query/price", response_model=PriceOut)
async def price(project: ProjectDep, body: PriceIn) -> PriceOut:
    """The price of the next action (counts or harvest) before running
    it, from the OpenAlex price list. An omitted tree prices the
    stored one, like the other query routes."""
    if body.action == "harvest":
        return PriceOut(**query_service.price_harvest(body.total))
    tree = body.tree if body.tree is not None else (project.query_tree or {})
    return PriceOut(**query_service.price_counts(tree, project))
