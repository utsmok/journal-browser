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


# --- Search workspace (docs/dev/lit-wizard/REVAMP.md) ---

SearchMethod = Literal["keyword", "semantic", "references", "citing", "related", "recommended"]

ReasonKind = Literal[
    "cited_by_seeds",
    "cites_seeds",
    "keyword_rank",
    "semantic_rank",
    "similar",
    "cocited",
    "shared_refs",
    "cited_in_list",
    "related",
    "recommended",
    "many_methods",
]


class SearchJob(BaseModel):
    job_id: str


class SearchPriceOut(BaseModel):
    """The estimate of the next run, from the OpenAlex price list. The
    per-method map holds the USD each enabled method adds."""

    calls: dict[str, int]
    usd: float
    methods: dict[str, float]
    budget_remaining_usd: float | None


class SearchExpandIn(BaseModel):
    """Add the references or the citing works of these results to the
    next run (stored in settings.expanded), then start the run."""

    work_ids: list[int] = Field(min_length=1, max_length=50)
    direction: Literal["references", "citing"]


class PapersBulkIn(BaseModel):
    work_ids: list[int] = Field(min_length=1, max_length=1000)
    state: ProjectState


class PapersBulkOut(BaseModel):
    updated: int


class AutocompleteWork(BaseModel):
    """One OpenAlex autocomplete row for the seed box (free)."""

    openalex_id: str
    title: str
    hint: str | None
    cited_by_count: int | None


class ResultSignals(BaseModel):
    """The raw signals behind a score; null when the signal is absent."""

    keyword_rank: int | None
    semantic_rank: int | None
    # Seeds and kept papers this work cites / that cite this work.
    cites_seeds: int
    cited_by_seeds: int
    cocitation: float
    coupling: float
    similarity: float | None
    cited_in_list: int
    excluded_share: float


class ResultVia(BaseModel):
    """How one method found the work: the method, the input paper that
    led to it (null for keyword and meaning search), and its rank in that
    method's list when the method ranks."""

    method: SearchMethod
    from_work_id: int | None = None
    rank: int | None = None


class ResultReason(BaseModel):
    """One plain-language reason; the browser words it from the kind.
    ``value`` is the count, rank or similarity, ``of`` the total it is
    out of (for example 3 of 5 seeds)."""

    kind: ReasonKind
    value: float
    of: int | None = None


class ResultRow(BaseModel):
    work_id: int
    state: ProjectState
    rank: int
    # 0 to 100, relative to the best result.
    score: float
    title: str
    authors: list[str]
    year: int | None
    type: str | None
    venue: str | None
    doi: str | None
    openalex_id: str | None
    cited_by_count: int
    is_retracted: bool
    has_abstract: bool
    topic: str | None
    methods: list[SearchMethod]
    via: list[ResultVia]
    signals: ResultSignals
    reasons: list[ResultReason]
    cluster: int | None
    x: float | None
    y: float | None
    # Not in the top 50 of the previous run.
    new: bool


class ResultCluster(BaseModel):
    id: int
    label: str
    terms: list[str]
    size: int
    seeds: int
    kept: int
    mean_score: float


class MethodSummary(BaseModel):
    method: SearchMethod
    enabled: bool
    found: int
    note: str | None = None


class SearchRunOut(BaseModel):
    status: Literal["idle", "running", "done", "failed"]
    job_id: str | None
    stage: str | None
    started_at: datetime | None
    finished_at: datetime | None
    # The inputs changed since the last finished run.
    inputs_changed: bool
    usd: float
    methods: list[MethodSummary]


class TermSuggestion(BaseModel):
    term: str
    count: int
    source: Literal["seeds", "results"]


class MissedSeed(BaseModel):
    work_id: int
    words: list[str]


class Saturation(BaseModel):
    new_in_top50: int
    has_previous: bool


class ResultSuggestions(BaseModel):
    seeds: list[int]
    terms: list[TermSuggestion]
    missed_seeds: list[MissedSeed]
    off_topic_clusters: list[int]
    saturation: Saturation


class ResultCounts(BaseModel):
    seeds: int
    kept: int
    excluded: int
    candidates: int


class ResultsOut(BaseModel):
    run: SearchRunOut
    results: list[ResultRow]
    clusters: list[ResultCluster]
    edges: list[tuple[int, int]]
    suggestions: ResultSuggestions
    counts: ResultCounts
