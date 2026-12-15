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


class DegradedRouting(BaseModel):
    """A recent works lookup fell back to all-sources routing because the
    doi.org agency lookup failed (bibliocanon's ``routing_error``)."""

    at: datetime
    n: int
    error: str | None


class UsageOut(BaseModel):
    rows: list[UsageRow]
    cost_today: float
    cache_hits_today: int
    server_budget_usd: float
    server_spent_today: float
    server_remaining_usd: float | None
    openalex_daily_remaining_usd: float | None = None
    openaire_calls_this_hour: int = 0
    routing_degraded: DegradedRouting | None = None


class StalenessResult(BaseModel):
    """Whether one stored stage result is out of date, and why."""

    stale: bool
    reasons: list[str] = []
    at: datetime | None = None


class StalenessOut(BaseModel):
    """Staleness of the persisted stage results: the screening harvest
    against the current query, the map artifacts against the current
    spec, institution and harvest."""

    harvest: StalenessResult
    map: StalenessResult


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


# --- Screening stage (screening slice) ---


class ScreeningItemOut(BaseModel):
    """One paper for the screening queue. The browser model trains on the
    labeled rows and ranks the unlabeled ones; ``cited_core`` feeds the
    "why this ranks high" line."""

    work_id: int
    title: str
    abstract: str | None
    year: int | None
    venue: str | None
    doi: str | None
    openalex_id: str | None
    state: ProjectState
    screening_label: ScreeningLabel | None
    note: str | None
    cited_core: int


class ScreeningItemsOut(BaseModel):
    items: list[ScreeningItemOut]


class ScreeningLabelIn(BaseModel):
    """One screening decision. ``null`` undoes a label; ``reason`` is the
    exclusion note (kept on the paper)."""

    work_id: int
    label: ScreeningLabel | None = None
    reason: str | None = Field(default=None, max_length=2000)


class OpenaireProjectOut(BaseModel):
    id: str
    code: str | None
    acronym: str | None
    title: str | None
    funder: str | None
    work_ids: list[int]


class OpenaireProjectsOut(BaseModel):
    projects: list[OpenaireProjectOut]
    works: dict[str, list[str]]
    missing: list[int]


class OptionStatusOut(BaseModel):
    available: bool
    reason: str | None = None
    downloaded: bool | None = None
    needs_opt_in: bool | None = None


class OptionsStatusOut(BaseModel):
    sapbert: OptionStatusOut
    gliner: OptionStatusOut


class SynonymsIn(BaseModel):
    terms: list[str] = Field(min_length=1, max_length=100)
    candidates: list[str] = Field(min_length=1, max_length=2000)
    threshold: float = Field(default=0.6, ge=0.0, le=1.0)
    top_k: int = Field(default=8, ge=1, le=25)


class SynonymHit(BaseModel):
    text: str
    score: float


class SynonymsOut(BaseModel):
    synonyms: dict[str, list[SynonymHit]]


# --- Stage 1: brief and seeds (seeds slice) ---


class ReferenceIn(BaseModel):
    """One pasted reference or title to match against the sources."""

    title: str = Field(min_length=1, max_length=500)
    authors: list[str] = []
    year: int | None = None
    doi: str | None = None


class SeedImportIn(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=200)


class SeedImportRow(BaseModel):
    requested: str
    work_id: int
    title: str | None = None


class SeedImportOut(BaseModel):
    """Ids that became core papers, plus the ones that matched nothing."""

    imported: list[SeedImportRow]
    unmatched: list[str]


class SeedImportJob(BaseModel):
    """A large seed list runs as a job; poll the jobs endpoint."""

    job_id: str


class MatchCandidate(BaseModel):
    source: str
    score: float
    openalex_id: str | None = None
    doi: str | None = None
    title: str | None = None
    year: int | None = None
    authors: list[str] = []


class ReferenceMatchRow(BaseModel):
    requested: ReferenceIn
    status: Literal["auto", "confirm", "none"]
    score: float
    candidates: list[MatchCandidate]


class SeedMatchIn(BaseModel):
    references: list[ReferenceIn] = Field(min_length=1, max_length=25)


class PureWorkRow(BaseModel):
    """One Pure work of the project institution an author search found.

    ``openalex_id`` is the W-id the database holds for the DOI; null
    means the import runs by DOI."""

    pure_uuid: str
    title: str
    year: int | None = None
    doi: str | None = None
    work_type: str | None = None
    openalex_id: str | None = None
    author: str | None = None


class PureSearchOut(BaseModel):
    institution: str | None
    rows: list[PureWorkRow]


# --- Stage 1b: the inspector's citation links and version groups ---


class WorkEdgeOut(BaseModel):
    """One merged citation link after version roll-up: the sources that
    agree are the edge's confidence."""

    citing: int
    cited: int
    sources: list[str]
    from_reference_list: bool


class VersionMemberOut(BaseModel):
    """One preprint/published version in a group."""

    work_id: int
    primary: bool
    title: str
    year: int | None
    type: str | None
    doi: str | None
    openalex_id: str | None
    arxiv_id: str | None


class VersionGroupOut(BaseModel):
    primary: int | None
    members: list[VersionMemberOut]
    member_ids: list[int]


class WorkLinksOut(BaseModel):
    edges: list[WorkEdgeOut]
    versions: list[VersionGroupOut]


class EnrichOut(BaseModel):
    """The work's per_source after the free enrichment calls (iCite RCR
    for the PubMed id, DataCite related identifiers for the DOI)."""

    work_id: int
    per_source: dict[str, Any]


# --- Stage 2: explore (explorer slice) ---


class ExploreIn(BaseModel):
    mode: Literal["foundations", "new", "similar", "recommendations", "query", "all"]
    round: int = Field(default=1, ge=1, le=999)
    # Load-more page for the citing search (1 = the default round).
    page: int = Field(default=1, ge=1, le=100)
    # Year-range and work-type scope applied before the graph is built.
    year_from: int | None = Field(default=None, ge=1000, le=3000)
    year_to: int | None = Field(default=None, ge=1000, le=3000)
    types: list[str] = Field(default=[], max_length=20)


class ExploreJob(BaseModel):
    job_id: str


class CitingStat(BaseModel):
    """Per selection paper: citing works loaded so far vs the total
    OpenAlex reports (the cap note and load-more button)."""

    work_id: int
    total: int
    loaded: int


class ExplorerFeature(BaseModel):
    """The raw per-score numbers; the browser turns them into scores."""

    out_links: int
    in_links: int
    cocitation: float
    coupling: float
    similarity: float | None
    excluded_share: float
    year: int | None


class ConnectionOut(BaseModel):
    """One selection paper a candidate links to, and through which
    sources (the inspector's "cited by k selected papers")."""

    work_id: int
    cites: bool
    cited_by: bool
    sources: list[str] = []


class PaperLite(BaseModel):
    """A paper row without inspector detail."""

    work_id: int
    state: ProjectState
    round: int
    title: str
    year: int | None
    type: str | None
    venue: str | None
    doi: str | None
    openalex_id: str | None
    cited_by: dict[str, Any]
    sources: list[str]
    is_retracted: bool


class CandidateOut(PaperLite):
    features: ExplorerFeature
    connections: list[ConnectionOut]


class RoundStat(BaseModel):
    round: int
    new_includes: int


class ExplorerOut(BaseModel):
    """Selection, candidates with features, stored edges among the shown
    papers, and the per-round include counts for the stopping line."""

    selection: list[PaperLite]
    candidates: list[CandidateOut]
    edges: list[tuple[int, int]]
    rounds: list[RoundStat]
    citing: list[CitingStat] = []


class RoundsOut(BaseModel):
    """New includes per round; the bottom bar's round breakdown."""

    rounds: list[RoundStat]


class ExplorePriceIn(BaseModel):
    mode: Literal["foundations", "new", "similar", "recommendations", "query", "all"]


class ExplorePriceOut(BaseModel):
    """The price of one expansion round, from the OpenAlex price list."""

    action: str
    calls: dict[str, int]
    usd: float


class ConnectorIn(BaseModel):
    group_a: list[int] = Field(min_length=1, max_length=100)
    group_b: list[int] = Field(min_length=1, max_length=100)
    max_paths: int = Field(default=5, ge=1, le=20)


class ConnectorPath(BaseModel):
    """Work ids from group A to group B; hops[i] names the direction of
    the edge from path[i] to path[i+1] ("cites" or "cited_by")."""

    path: list[int]
    hops: list[str]


class ConnectorOut(BaseModel):
    paths: list[ConnectorPath]
