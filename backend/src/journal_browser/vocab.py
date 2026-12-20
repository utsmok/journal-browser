"""Single home for every API vocabulary; DB CHECK constraints, pydantic
models, and the generated TypeScript unions all derive from these enums
(via FastAPI response models + openapi-typescript). A new value lands here
first, then in the owning CHECK constraint."""

from enum import StrEnum


class OaType(StrEnum):
    """Journal-level OA classification (journals.oa_type; the services/search/
    package SQL case + Python mirror, search filter vocabulary).

    Member order is the facet display order (most open first); every
    oa_type facet/composition dict iterates OA_TYPES, so do not reorder
    alphabetically."""

    DIAMOND = "diamond"
    GOLD = "gold"
    HYBRID = "hybrid"
    GENERIC = "generic"
    SUBSCRIPTION = "subscription"


class GreenOa(StrEnum):
    """Best green (self-archiving) route per Jisc Open Policy Finder
    (journals.jisc_allows_sa_* / jisc_in_opf; search filter + facet
    vocabulary). "none" = swept but no route permitted (or OA prohibited
    outright); never-swept journals land in no bucket."""

    SUBMITTED = "submitted"
    ACCEPTED = "accepted"
    PUBLISHED = "published"
    NONE = "none"


class DealStatus(StrEnum):
    """deals.status (ck_deals_status)."""

    CURRENT = "current"
    ARCHIVE = "archive"


class DealJournalSource(StrEnum):
    """deal_journals.source (provenance of the membership row)."""

    JCT = "jct"
    MANUAL = "manual"
    PUBLISHER_PATTERN = "publisher-pattern"


class FeedbackCategory(StrEnum):
    """feedback_items.category (ck_feedback_items_category)."""

    BUG = "bug"
    DATA = "data"
    FEATURE = "feature"
    IMPROVEMENT = "improvement"
    OTHER = "other"


class FeedbackStatus(StrEnum):
    """feedback_items.status (ck_feedback_status)."""

    TODO = "todo"
    IN_PROGRESS = "in_progress"
    DONE = "done"
    WONTFIX = "wontfix"


class FeedbackPriority(StrEnum):
    """feedback_items.priority (ck_feedback_priority)."""

    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    CRITICAL = "critical"


class WorkOaStatus(StrEnum):
    """works.oa_status and openalex_works.oa_status
    (ck_works_oa_status / ck_openalex_works_oa_status)."""

    GOLD = "gold"
    HYBRID = "hybrid"
    GREEN = "green"
    BRONZE = "bronze"
    DIAMOND = "diamond"
    CLOSED = "closed"


class WorksSource(StrEnum):
    """institution_works_stats.works_count_source (which pipeline filled the
    yearly counts)."""

    PURE_CANON = "pure_canon"
    OPENALEX_INSTITUTION_FILTER = "openalex_institution_filter"


class ApcSource(StrEnum):
    """Which dataset a shown APC comes from. openalex and doaj are publisher
    list prices (journals.list_price_source); openapc is the mean amount
    actually paid, shown only for journals without a list price."""

    OPENALEX = "openalex"
    DOAJ = "doaj"
    OPENAPC = "openapc"


class HarvestStatus(StrEnum):
    """harvest_runs.status (ck_harvest_runs_status)."""

    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    # A newer start_run of the same job key closed this row; not a failure.
    SUPERSEDED = "superseded"


class IdentityStatus(StrEnum):
    """author_identities.status (ck_author_identities_status)."""

    CONFIRMED = "confirmed"
    CANDIDATE = "candidate"
    REJECTED = "rejected"


class WorkIdentityStatus(StrEnum):
    """work_identity.status (ck_work_identity_status).

    'confirmed' = DOI-verified link (auto, admin-reaffirmed); 'missing' =
    recorded lookup miss (no evidence, not low confidence); 'candidate' =
    fuzzy match awaiting review.
    """

    CONFIRMED = "confirmed"
    MISSING = "missing"
    CANDIDATE = "candidate"


class FreshnessSchedule(StrEnum):
    """Which wave runs a data source (services/freshness.py): the nightly
    refresh wave, the weekly source wave, or none (the job runs by hand)."""

    NIGHTLY = "nightly"
    WEEKLY = "weekly"
    MANUAL = "manual"


class FreshnessStatus(StrEnum):
    """How fresh a data source is, judged from harvest_runs. ok: a run
    succeeded within the expected interval. overdue: none did. failed: the
    newest run failed."""

    OK = "ok"
    OVERDUE = "overdue"
    FAILED = "failed"


class CitedKind(StrEnum):
    """Content kind of one cited reference (cited_reference_facts.kind and
    cited_reference_rollup.kind; ck_cited_reference_*_kind), derived from
    the cited work in this order: `unknown` when the publisher lineage is
    missing (top_publisher_id NULL), `repository` for the no-publisher
    bundle and repository sources, `book` for book work types and e-book
    platforms, `serial` for everything else with a known publisher. The
    rules live in journal_browser.queries.cited_kind_sql."""

    UNKNOWN = "unknown"
    REPOSITORY = "repository"
    BOOK = "book"
    SERIAL = "serial"


#: Canonical UT faculty names; an org display name matching one of these
#: (exactly, so "Faculty Council of EEMCS" and friends never match) decides
#: the faculty, in the authors harvest and the work-unit derivation
#: (journal_browser.queries.CITED_WORK_UNITS_SQL). The short codes are the
#: aliases the Pure profiles carry; they canonicalize to the full name.
FACULTIES = (
    "Faculty of Science and Technology",
    "Faculty of Engineering Technology",
    "Faculty of Behavioural, Management and Social Sciences",
    "Faculty of Geo-Information Science and Earth Observation",
    "Faculty of Electrical Engineering, Mathematics and Computer Science",
)

#: Short codes map onto the canonical full name.
FACULTY_ALIASES = {
    "TNW": FACULTIES[0],
    "ET": FACULTIES[1],
    "BMS": FACULTIES[2],
    "ITC": FACULTIES[3],
    "EEMCS": FACULTIES[4],
}

#: The university root's display name in the Pure org tree.
UNIVERSITY_ROOT_NAME = "University of Twente"


def canonical_faculty(name: str) -> str:
    """Full faculty name for any member of the faculty name set."""
    return FACULTY_ALIASES.get(name, name)


#: OPF location slugs that represent actual self-archiving repositories
#: (excludes websites, academic social networks, authors_homepage, and
#: this_journal). Verified against the live jisc_policies corpus.
REPOSITORY_LOCATIONS: frozenset[str] = frozenset(
    {
        "any_repository",
        "funder_designated_location",
        "institutional_repository",
        "named_repository",
        "non_commercial_institutional_repository",
        "non_commercial_repository",
        "non_commercial_subject_repository",
        "preprint_repository",
        "subject_repository",
    }
)
