"""Request and response models of the mapper HTTP surface.

Mapper-specific models live beside the routers (not in the shared
schemas package) so each stage slice owns its additions; the shapes are
part of the contract in docs/dev/lit-wizard/IMPLEMENTATION.md.
"""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from ...models.mapper import JobStatus, ProjectState, ScreeningLabel

Tier = Literal["light", "full"]


class StatusOut(BaseModel):
    enabled: bool
    server_budget_usd: float
    sources: list[str]


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    brief: str = ""
    institution_code: str | None = None


class ProjectPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    brief: str | None = None
    institution_code: str | None = None
    settings: dict[str, Any] | None = None
    vocabulary: dict[str, Any] | None = None
    query_tree: dict[str, Any] | None = None
    map_spec: dict[str, Any] | None = None


class ProjectOut(BaseModel):
    id: str
    name: str
    brief: str
    institution_code: str | None
    settings: dict[str, Any]
    vocabulary: dict[str, Any]
    query_tree: dict[str, Any]
    map_spec: dict[str, Any]
    created_at: datetime
    updated_at: datetime


class PaperPut(BaseModel):
    state: ProjectState
    note: str | None = None
    round: int | None = None
    provenance: list[dict[str, Any]] | None = None


class BudgetOut(BaseModel):
    server_budget_usd: float
    server_spent_today: float
    server_remaining_usd: float | None


class WorkSummary(BaseModel):
    id: int
    title: str
    year: int | None
    type: str | None
    venue: str | None
    doi: str | None
    openalex_id: str | None
    cited_by: dict[str, Any]
    sources: list[str]
    is_retracted: bool


class PaperOut(BaseModel):
    work_id: int
    state: ProjectState
    round: int
    note: str | None
    screening_label: ScreeningLabel | None
    provenance: list[dict[str, Any]]
    updated_at: datetime
    work: WorkSummary


class EventOut(BaseModel):
    id: int
    kind: str
    payload: dict[str, Any]
    created_at: datetime


class UsageRow(BaseModel):
    source: str
    call_class: str
    calls: int
    cost_usd: float
    cache_hits: int


class UsageOut(BaseModel):
    rows: list[UsageRow]
    cost_today: float
    cache_hits_today: int
    server_budget_usd: float
    server_spent_today: float
    server_remaining_usd: float | None
    openalex_daily_remaining_usd: float | None = None
    openaire_calls_this_hour: int = 0


class KeysCheckIn(BaseModel):
    """Keys arrive in the X-Mapper-Keys header; the body is reserved."""

    email: str | None = None


class KeysCheckOut(BaseModel):
    sources: dict[str, bool]
    budget: BudgetOut


class LookupIn(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=200)
    tier: Tier = "light"


class LookupSync(BaseModel):
    """A small lookup answered now: requested id -> mapper_works id."""

    works: dict[str, int]


class LookupJob(BaseModel):
    """A large lookup runs as a job; poll the jobs endpoint."""

    job_id: str


class WorkOut(BaseModel):
    """The inspector record: per-source values, topics per scheme,
    citation counts per source."""

    id: int
    canonical_id: str
    doi: str | None
    openalex_id: str | None
    pmid: str | None
    pmcid: str | None
    arxiv_id: str | None
    s2_id: str | None
    title: str
    year: int | None
    type: str | None
    venue: str | None
    abstract: str | None
    language: str | None
    is_retracted: bool
    cited_by: dict[str, Any]
    topics: list[dict[str, Any]]
    authors: list[dict[str, Any]]
    referenced_openalex_ids: list[str]
    related_openalex_ids: list[str]
    per_source: dict[str, Any]
    sources: list[str]
    tier: str
    fetched_at: datetime
    fused_at: datetime


class JobOut(BaseModel):
    id: str
    kind: str
    status: JobStatus
    progress: dict[str, Any]
    result: dict[str, Any] | None
    error: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
