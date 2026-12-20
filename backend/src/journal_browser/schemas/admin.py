"""Admin, ops, feedback, docs, and usage Pydantic schemas."""

from datetime import datetime
from typing import Any, Literal

from bibliocanon.curation import FusionChange
from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..vocab import (
    DealJournalSource,
    DealStatus,
    FeedbackCategory,
    FeedbackPriority,
    FeedbackStatus,
    HarvestStatus,
    IdentityStatus,
    WorkIdentityStatus,
)
from .common import CapUsageEntry, SourceFreshness


class AdminRunOut(BaseModel):
    id: int
    source: str
    entity_type: str
    institution_id: int | None
    institution_code: str | None
    status: HarvestStatus
    started_at: datetime | None
    finished_at: datetime | None
    stats: dict[str, Any]


class AdminLastRunOut(BaseModel):
    id: int
    source: str
    entity_type: str
    institution_id: int | None
    institution_code: str | None
    status: HarvestStatus
    started_at: datetime | None
    finished_at: datetime | None


class AdminSummaryOut(BaseModel):
    """Dashboard counters for the admin overview (GET /admin/summary)."""

    failed_runs_24h: int
    running_runs: int
    flagged_deals: int
    open_feedback: int
    author_identity_candidates: int
    work_identity_candidates: int
    work_identity_missing: int
    last_run: AdminLastRunOut | None


class FlaggedDealOut(BaseModel):
    id: int
    publisher: str
    esac_id: str | None
    status: DealStatus
    duration: str | None
    journals: int
    reason: str | None


class AuthorIdentityAdminOut(BaseModel):
    """One identity-cascade row for the admin review list."""

    institution_id: int
    institution_code: str | None
    author_pure_uuid: str
    author_name: str | None
    source: str
    external_id: str
    status: IdentityStatus
    method: str | None
    confidence: float | None
    n_works: int
    orcid_corroborated: bool
    evidence: dict[str, Any]
    updated_at: datetime | None


class AdminExternalWorkOut(BaseModel):
    """One recent OpenAlex work of a candidate author, from the projection."""

    w_id: str
    title: str | None
    year: int | None
    doi: str | None
    venue: str | None


class AdminExternalAuthorOut(BaseModel):
    """Stored OpenAlex author profile (source_records) + recent works.

    Serves the identity review drawer from the harvest's stored payloads
    instead of the live API.
    """

    source_pk: str
    harvested_at: datetime | None
    author: dict[str, Any]
    works: list[AdminExternalWorkOut]


class WorkIdentityAdminOut(BaseModel):
    """One cross-source work-identity row for the admin review list.

    Flips are durable: every harvest write is on_conflict_do_nothing, so
    re-runs never overwrite an admin decision.
    """

    institution_id: int
    institution_code: str | None
    work_id: str
    work_title: str | None
    source: str
    source_pk: str
    matched_by: str
    confidence: float | None
    status: WorkIdentityStatus
    note: str | None
    updated_at: datetime | None


class AuthorIdentityPageOut(BaseModel):
    """Paged identity-cascade review queue (total is the unpaginated count)."""

    total: int
    offset: int = 0
    items: list[AuthorIdentityAdminOut]


class WorkIdentityPageOut(BaseModel):
    """Paged work-identity review queue (total is the unpaginated count)."""

    total: int
    offset: int = 0
    items: list[WorkIdentityAdminOut]


# --- Work identity bulk curation ---------------------------------------
# Admin bulk review of work_identity rows (POST /admin/work-identities/bulk
# and the jobs/bulk_work_identity.py deploy CLI). Kept as its own section;
# everything above serves the existing single-row surfaces.


class WorkIdentityBulkUpdate(BaseModel):
    """One row decision inside a bulk work-identity request."""

    source_pk: str
    status: WorkIdentityStatus
    note: str | None = Field(default=None, max_length=2000)


class WorkIdentityBulkIn(BaseModel):
    """POST /admin/work-identities/bulk: many rows, one reviewer, one source."""

    institution_id: int
    source: str
    reviewer: str = Field(max_length=200)
    updates: list[WorkIdentityBulkUpdate] = Field(max_length=5000)


class WorkIdentityBulkRowError(BaseModel):
    """One bulk row that could not be applied (e.g. unknown source_pk)."""

    source_pk: str
    error: str


class WorkIdentityBulkOut(BaseModel):
    """POST /admin/work-identities/bulk result: a tally plus per-row errors."""

    confirmed: int
    missing: int
    reopened: int
    unchanged: int
    errors: list[WorkIdentityBulkRowError] = []


class StatusChangeOut(BaseModel):
    """One audited admin status flip (status_changes rows)."""

    id: int
    table_name: str
    row_key: Any
    field: str
    old_value: str | None
    new_value: str
    note: str | None
    changed_by: str | None
    changed_at: datetime


class AdminInstitutionOut(BaseModel):
    code: str | None
    name: str
    short_name: str | None
    ror: str | None
    openalex_id: str | None
    pure_oai_base_url: str | None
    openaire_org_id: str | None
    data_window_start: int
    data_window_end: int | None
    library_url: str | None
    oa_guide_url: str | None
    support_email: str | None
    admin_contact: str | None
    research_portal_url: str | None
    active: bool
    require_confirmed_affiliation: bool
    # Set when this PUT rebuilt the institution's journal_flags rows
    # in-request (activation or a data-window change): the number of
    # materialized flags rows. None = no rebuild happened.
    rematerialized_journals: int | None = None


class OpsLastWaveStageOut(BaseModel):
    """One wave stage (a global harvest run) inside the latest wave cluster."""

    source: str
    entity_type: str
    status: str
    started_at: datetime | None
    finished_at: datetime | None


class OpsLastWaveOut(BaseModel):
    """The most recent burst of global harvest runs (the nightly wave)."""

    window_start: datetime | None
    window_end: datetime | None
    stages: list[OpsLastWaveStageOut]
    failed: int
    running: int


class OpsScheduleOut(BaseModel):
    """A scheduled job's cron expression and its next fire time (UTC)."""

    name: str
    cron: str
    from_env: bool
    next_run_utc: datetime | None
    error: str | None = None


class OpsBackupOut(BaseModel):
    """The newest backup archive, or why none is visible to the backend."""

    available: bool
    detail: str | None = None
    file: str | None = None
    size_bytes: int | None = None
    modified_at: datetime | None = None


class OpsPausedStepOut(BaseModel):
    """A harvest step paused at the OpenAlex daily budget reserve; the
    nightly wave resumes it after the 00:00 UTC reset."""

    step: str
    reason: str | None
    paused_at: datetime


class AdminOpsStatusOut(BaseModel):
    """Ops dashboard payload (GET /admin/ops/status)."""

    generated_at: datetime
    last_wave: OpsLastWaveOut | None
    schedules: list[OpsScheduleOut]
    backup: OpsBackupOut
    sources: list[SourceFreshness]
    tables: dict[str, datetime | None]
    latest_years: dict[str, int | None]
    paused: list[OpsPausedStepOut]


class AdminDealJournal(BaseModel):
    issn: str
    issn_l: str | None
    journal_name: str | None
    source: DealJournalSource
    excluded: bool


class AdminDealOut(BaseModel):
    id: int
    publisher_id: int | None
    publisher: str | None
    esac_id: str | None
    status: DealStatus
    start_year: int | None
    end_year: int | None
    corresponding_authors_only: bool | None
    capped: bool
    cap_numbers: dict[str, Any] | None
    cap_text: str | None
    cap_usage: list[CapUsageEntry] | None = None
    summary: str | None
    journal_count: int
    participations: list[str]
    needs_curation: bool
    needs_curation_reason: str | None
    curation_resolved_reason: str | None


class AdminDealDetail(AdminDealOut):
    journals: list[AdminDealJournal]


class FeedbackAdminOut(BaseModel):
    id: int
    title: str
    description: str
    category: FeedbackCategory | None
    status: FeedbackStatus
    priority: FeedbackPriority
    page_url: str | None
    page_data: dict[str, Any]
    resolution_notes: str | None
    created_at: datetime
    updated_at: datetime


class FeedbackPatchOut(BaseModel):
    id: int
    status: FeedbackStatus
    priority: FeedbackPriority


class DocEditOut(BaseModel):
    slug: str
    block_key: str
    edited: bool


# ── Docs responses (dict payload shapes in routers/docs.py) ────────────────


class DocMetaOut(BaseModel):
    slug: str
    title: str
    summary: str
    group: str
    order: int
    edits: int


class DocBlock(BaseModel):
    key: str
    type: str
    text: str
    level: int | None = None
    lang: str | None = None
    edited: bool = False


class DocDetailOut(BaseModel):
    slug: str
    title: str
    group: str
    order: int
    blocks: list[DocBlock]


class ContractTextOut(BaseModel):
    """A deal contract PDF converted to markdown, in the docs block shape
    the docs renderer consumes (routers/deals.py, jobs/extract_contract_text.py)."""

    deal_id: int
    publisher_name: str | None = None
    contract_url: str | None = None
    converted_at: datetime | None = None
    blocks: list[DocBlock]


class UsageDayCount(BaseModel):
    """Per-day usage-event counts, one entry per calendar day."""

    date: str
    page_view: int
    search: int
    error: int


class UsageTopPath(BaseModel):
    path: str
    page_views: int
    avg_duration_ms: float | None


class UsageTopQuery(BaseModel):
    query: str
    count: int
    zero_share: float


class UsageTopRef(BaseModel):
    ref_type: str
    ref_id: str
    count: int


class UsageErrorGroup(BaseModel):
    source: str | None
    status: int | None
    message: str | None
    count: int
    last_ts: datetime


class UsageCountryCount(BaseModel):
    country: str
    count: int


class UsageSearchSplit(BaseModel):
    """Search events split into real queries vs default browse loads."""

    browse: int
    queries: int


class UsageEventOut(BaseModel):
    """One raw usage event as stored (admin event list)."""

    model_config = ConfigDict(from_attributes=True)

    # asyncpg hands the INET column back as IPv4Address/IPv6Address, not str.
    @field_validator("ip", mode="before")
    @classmethod
    def _ip_as_str(cls, v: object) -> str | None:
        return None if v is None else str(v)

    id: int
    ts: datetime
    event_type: str
    path: str
    duration_ms: int | None
    query: str | None
    is_browse: bool
    results_count: int | None
    search_scope: str | None
    filters: dict[str, Any] | None
    ref_type: str | None
    ref_id: str | None
    source: str | None
    message: str | None
    detail: str | None
    status: int | None
    referrer: str | None
    ip: str | None
    country: str | None
    user_agent: str | None
    tz: str | None
    locale: str | None
    session_id: str


class UsageEventsPageOut(BaseModel):
    """One offset page of the admin usage event list."""

    total: int
    items: list[UsageEventOut]


class UsageSummaryOut(BaseModel):
    """Admin usage snapshot over the trailing `days` window."""

    days: int
    totals: dict[str, int]
    searches: UsageSearchSplit
    daily: list[UsageDayCount]
    top_paths: list[UsageTopPath]
    top_queries: list[UsageTopQuery]
    top_refs: list[UsageTopRef]
    errors: list[UsageErrorGroup]
    countries: list[UsageCountryCount]
    sessions: int


class CorrectionChannel(BaseModel):
    """Where one source takes corrections (bibliocanon's CORRECTIONS)."""

    who: str
    url: str | None = None
    format: str = "text"


class VenueDiscrepancyOut(BaseModel):
    """One journal field on which its sources disagree: each source's
    value, whose value the fused record uses, and where to report the
    others (services/venue_discrepancies.py)."""

    issn_l: str
    title: str | None = None
    openalex_id: str | None = None
    field: str
    level: str
    chosen: list[str] = []
    values: dict[str, Any] = {}
    dissent: list[str] = []
    rejected: dict[str, str] = {}
    """Dissenting sources whose value fails the field's check, with the
    reason; such a value is wrong whatever the other sources say."""
    fix_at: dict[str, CorrectionChannel] = {}


class VenueDiscrepancyGroupOut(BaseModel):
    """How many disagreements one source dissent on one field."""

    source: str
    field: str
    level: str
    count: int


class VenueAgreementOut(BaseModel):
    """How often two sources agree on one journal field."""

    field: str
    left: str
    right: str
    compared: int
    agreed: int
    minor: int
    conflicted: int
    rate: float | None = None


class VenueDiscrepancyIndex(BaseModel):
    """Every stored disagreement and the agreement table."""

    rows: list[VenueDiscrepancyOut]
    agreement: list[VenueAgreementOut]


class VenueDiscrepancyPageOut(BaseModel):
    """One page of journal disagreements with the counts per source."""

    total: int
    items: list[VenueDiscrepancyOut]
    groups: list[VenueDiscrepancyGroupOut]
    agreement: list[VenueAgreementOut]


class OpindxDiscrepancyOut(BaseModel):
    """One journal field where the Opindx OJF row and the stored OpenAlex
    record disagree: each side's value, whose value the fusion would use,
    and who dissents (services/opindx_discrepancies.py)."""

    issn_l: str | None = None
    title: str | None = None
    openalex_id: str | None = None
    canonical_journal_key: str
    score_year: int
    field: str
    level: str
    chosen: list[str] = []
    chosen_value: Any = None
    values: dict[str, Any] = {}
    dissent: list[str] = []


class OpindxDiscrepancyPageOut(BaseModel):
    """One page of Opindx/OpenAlex disagreements with the agreement
    table per field pair."""

    score_year: int
    total: int
    items: list[OpindxDiscrepancyOut]
    agreement: list[VenueAgreementOut]


class CorrectionDraftsOut(BaseModel):
    """The correction text for each dissenting source, ready to send."""

    issn_l: str
    field: str
    drafts: dict[str, str]


class PinPreviewOut(BaseModel):
    """What the next fusion would change with one field of the journal
    pinned to one source's value, and the OA model that follows from it;
    no changes when that source gave no value."""

    issn_l: str
    field: str
    source: str
    changes: list[FusionChange]
    oa_model_before: str | None
    oa_model_after: str | None


class VerificationCounts(BaseModel):
    """How many listed disagreements one field, source, or the whole
    listing reached in the raw-payload re-check (jobs/verify_discrepancies.py)."""

    confirmed: int = 0
    confirmed_absent: int = 0
    mismatched: int = 0
    payload_missing: int = 0


class RowVerificationOut(BaseModel):
    """The outcome of the deterministic re-check of one listed
    disagreement: every source's value re-derived from the stored raw
    payload, the dissent re-run through bibliocanon's comparator."""

    status: Literal["confirmed", "confirmed_absent", "mismatched", "payload_missing"]
    reasons: list[str] = []
    """Why a row is mismatched, in checked order."""
    missing: list[str] = []
    """Sources whose stored payload is absent or no longer parses."""
    evidence: str | None = None
    """For confirmed_absent rows, what confirms the kept answer without
    the stored payload (the DOAJ CSV feed flag and its date)."""


class VerifiedDiscrepancyOut(VenueDiscrepancyOut):
    """One listed disagreement with its verification outcome attached."""

    verification: RowVerificationOut


class VerificationSummaryOut(BaseModel):
    """The re-check totals: every listed row in one of the three
    outcomes, per field and per dissenting source."""

    generated_at: datetime
    rows_total: int
    confirmed: int = 0
    confirmed_absent: int = 0
    mismatched: int = 0
    payload_missing: int = 0
    by_field: dict[str, VerificationCounts] = {}
    by_source: dict[str, VerificationCounts] = {}
    unlisted_new: int = 0
    """Fields the stored payloads now fuse into a disagreement the
    listing does not carry yet (the next fusion will list them)."""


class DiscrepancyVerificationOut(BaseModel):
    """The stored re-check of the whole listing, one file per run
    (services/discrepancy_verification.py reads it for the public page)."""

    summary: VerificationSummaryOut
    rows: list[VerifiedDiscrepancyOut]


class HomepageLinkOut(BaseModel):
    """What the last link check found for one source's homepage: it does
    not load (``dead``, with the HTTP status when there was one) or it
    redirects to another site (``moved``, with that site)."""

    state: Literal["dead", "moved"]
    status: int | None = None
    moved_to: str | None = None
    checked_at: datetime


class PublicDiscrepancyOut(VenueDiscrepancyOut):
    """One listed disagreement shown on the public page: for rows whose
    kept answer the DOAJ CSV feed confirms without the stored record,
    the evidence sentence says so. Homepage rows carry the link check of
    each source's homepage that does not load or moved."""

    evidence: str | None = None
    links: dict[str, HomepageLinkOut] = {}


class PublicDiscrepancyPageOut(BaseModel):
    """One page of verified journal disagreements for the public
    discrepancies page, with the withheld-row counts."""

    total: int
    items: list[PublicDiscrepancyOut]
    groups: list[VenueDiscrepancyGroupOut]
    summary: VerificationSummaryOut


class DataIssueExample(BaseModel):
    """One record that shows a data issue: its key (an ISSN-L, a DOI, or
    OpenAlex author ids), the dissenting value, and the value OJB keeps."""

    key: str
    title: str | None = None
    value: Any = None
    kept: dict[str, Any] = {}
    note: str | None = None


class DataIssueOut(BaseModel):
    """One kind of data issue in one source, counted
    (services/data_issues.py)."""

    id: str
    entity: Literal["journal", "work", "author"]
    field: str
    source: str
    kind: str
    count: int
    examples: list[DataIssueExample] = []


class DataIssuesOut(BaseModel):
    """Every data issue OJB counts, for the public issue register.
    ``verified_at`` is the run of the disagreement re-check the journal
    counts come from."""

    generated_at: datetime
    verified_at: datetime | None = None
    issues: list[DataIssueOut]
