import os
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import AliasChoices, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Works of these types are not research output this app describes and stay
# out of every count, list, and stat (author pages, works stats, trends):
# preprints and books would inflate open-access numbers; datasets,
# software, peer reviews, errata, paratext, and similar artifacts are not
# the works Pure registers or the pages compare. Book chapters and book
# parts stay IN — conference proceedings hide there. Compared via
# normalize_work_type, so the bare and info:eu-repo/semantics/ spellings
# in works.work_type collapse onto one form.
EXCLUDED_WORK_TYPES = frozenset(
    {
        "preprint",
        "postedcontent",
        "workingpaper",
        "book",
        "monograph",
        "dataset",
        "software",
        "other",
        "erratum",
        "supplementarymaterials",
        "peerreview",
        "paratext",
        "referenceentry",
        "bookreview",
        "retraction",
        "libguides",
        "standard",
    }
)

# openalex_works rows rebuilt by the author sweep carry this value in
# works.source; serving queries filter it out.
AUTHOR_SWEEP_PREFIX = "author-sweep"

# Root of people.utwente.nl: person pages, photos, and the JSON-RPC
# endpoint all hang off it (harvest/people_utwente.py, services/authors.py).
PEOPLE_BASE_URL = "https://people.utwente.nl/"


def normalize_work_type(value: str | None) -> str:
    """Bare, lower-cased work type so source spellings collapse onto one
    form: 'info:eu-repo/semantics/bookPart' and 'book-part' -> 'bookpart'."""
    return (value or "").replace("info:eu-repo/semantics/", "").replace("-", "").strip().lower()


def work_type_excluded(value: str | None) -> bool:
    return normalize_work_type(value) in EXCLUDED_WORK_TYPES


class Settings(BaseSettings):
    @field_validator("institution_code")
    @classmethod
    def _code_shape(cls, v: str) -> str:
        code = v.strip().lower()
        if not code or not code.replace("-", "").isalnum():
            raise ValueError(f"invalid institution_code {code!r}: [a-z0-9-]+ expected")
        return code

    # populate_by_name: the admin API revalidates a model_dump() (field
    # names) through model_validate; alias-only lookup would reject those.
    # env_ignore_empty: compose passes unset variables through as "", which
    # must mean "use the default", not "parse an empty list/bool/int".
    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="JB_",
        extra="ignore",
        populate_by_name=True,
        env_ignore_empty=True,
    )

    database_url: str = "postgresql+asyncpg://journal:journal@localhost:5433/journalbrowser"
    # Statement timeout for the API engine (ms), applied via asyncpg
    # server_settings; harvest/job engines set their own. A pathological
    # query (publisher deals 2026-11-19: 5-10 minute nested loops piling
    # up connections) fails one request instead of wedging the pool.
    # Default sits above the measured cold publisher-snapshot build
    # (~59 s under harvest load); lower via env for stricter cuts.
    statement_timeout_ms: int = 60_000
    # RAM the three in-process caches (search facets, list snapshots and
    # stale detail bundles) may hold together, estimated from the cached
    # objects. Above it the least recently used entry goes first. The
    # entry caps alone let a few hundred multi-megabyte snapshots add up
    # to gigabytes; one publisher snapshot holds ~111 MB in RAM.
    cache_max_mb: int = 640
    # API engine pool. One request can hold five connections (its own plus
    # four from services/concurrency.py `together()`), and stale-while-
    # revalidate rebuilds each take one more, so the driver defaults
    # (5 + 10) queue requests under load. Postgres allows 97 ordinary
    # connections (max_connections 100); the scheduler's job engines and
    # an admin-triggered job in this process draw from the same number.
    db_pool_size: int = 10
    db_max_overflow: int = 20
    # Seconds a request waits for a connection before it fails.
    db_pool_timeout: int = 30

    # ut-metadata Postgres (canonical Twente publications). Empty = the
    # feature is off: every endpoint keeps its works_stats-only behavior.
    # Connection is lazy and read-only; the app boots fine when unset or
    # unreachable.
    ut_metadata_dsn: str = ""
    # Reads the JB_-prefixed name or the common bare export in ~/.zshrc.
    openalex_api_key: str = Field(
        "", validation_alias=AliasChoices("JB_OPENALEX_API_KEY", "OPENALEX_API_KEY")
    )
    # Daily USD floor for the OpenAlex budget: stages stop cleanly when the
    # remaining budget falls below it (see harvest.common.openalex_budget_ok).
    openalex_reserve_usd: float = 0.25
    # Server keys for the mapper's opt-in work sources; empty runs them
    # anonymously (Semantic Scholar anonymous requests get 403).
    semanticscholar_api_key: str = Field("", validation_alias="SEMANTICSCHOLAR_API_KEY")
    pubmed_api_key: str = Field("", validation_alias="PUBMED_API_KEY")
    zenodo_api_token: str = Field("", validation_alias="ZENODO_API_TOKEN")
    contact_email: str = Field(
        "",
        validation_alias=AliasChoices("JB_CONTACT_EMAIL", "CONTACT_EMAIL"),
    )
    cors_origins: list[str] = ["http://localhost:3000"]

    # The browser's home institution (first-boot seed for the default
    # institutions row; afterwards the table is authoritative). Another
    # university sets these values and nothing else; display strings in the
    # frontend come from /meta. institution_code is the URL path segment
    # ([a-z0-9-]+), e.g. ut or rug.
    institution_code: str = "ut"
    institution_name: str = "University of Twente"
    institution_short: str = "Twente"
    institution_ror: str = "https://ror.org/006hf6230"
    library_url: str = "https://www.utwente.nl/library"
    oa_guide_url: str = (
        "https://www.utwente.nl/en/service-portal/university-library/"
        "publication-archiving/open-access"
    )
    support_email: str = "open-access@utwente.nl"
    # Personal contact shown in the footer; empty = row hidden.
    admin_contact: str | None = None
    research_portal_url: str = "https://research.utwente.nl"
    # Resolved OpenAlex institution id (I...). Empty = resolved from the ROR
    # on first harvest and stored in the institutions table.
    institution_openalex_id: str = ""

    # OpenAIRE organization id (openorgs____::...) for the product harvest.
    # Not derivable from the ROR; REQUIRED for another institution.
    openaire_org_id: str | None = None
    # OpenAIRE OAuth2 credentials (client credentials or refresh token) and
    # Graph API version ("v4" default, or "v3" stable parameter-based backend).
    # Secrets use SecretStr so they stay out of logs and settings dumps.
    openaire_client_id: str = Field(
        "",
        validation_alias=AliasChoices("JB_OPENAIRE_CLIENT_ID", "OPENAIRE_CLIENT_ID"),
    )
    openaire_client_secret: SecretStr | None = Field(
        default=None,
        repr=False,
        validation_alias=AliasChoices("JB_OPENAIRE_CLIENT_SECRET", "OPENAIRE_CLIENT_SECRET"),
    )
    openaire_refresh_token: SecretStr | None = Field(
        default=None,
        repr=False,
        validation_alias=AliasChoices("JB_OPENAIRE_REFRESH_TOKEN", "OPENAIRE_REFRESH_TOKEN"),
    )
    openaire_api_version: Literal["v3", "v4"] = Field(
        "v4",
        validation_alias=AliasChoices("JB_OPENAIRE_API_VERSION", "OPENAIRE_API_VERSION"),
    )

    # Permanent raw landing zone for downloaded files (CSVs, HTML, JSON).
    landing_dir: str = "landing"

    # Admin panel password (/api/v1/admin + /admin). Empty = panel disabled.
    admin_password: str = ""

    # Curation report output path (reconcile job).
    curation_report_path: str = "landing/reports/curation_report.html"

    # Publication-year data window (inclusive). JB_DATA_WINDOW_START shrinks
    # a deployment's harvest (e.g. 2025); NULL end = open (to now).
    data_window_start: int = 2020
    data_window_end: int | None = None

    @field_validator("data_window_end", mode="before")
    @classmethod
    def _window_end_zero_means_open(cls, v: object) -> object:
        # docker-compose/.env default END=0 as the open-ended sentinel;
        # without this it ships as year 0 and the window is empty.
        return None if v in (0, "0", "") else v

    # Bootstrap job mode: auto = only on an empty DB, always, off.
    bootstrap: str = "auto"

    enable_journal_citations: bool = False

    # Anonymous usage-event intake (paths, searches, dwell, client errors).
    # False = the ingest endpoint accepts batches and drops them.
    enable_usage_tracking: bool = True
    # Record raw client IPs on stored usage_events rows (for country
    # enrichment). False keeps visits, searches, and errors with ip=NULL.
    enable_usage_ip_tracking: bool = False
    # Cited-works dashboard (/cited/...): the reference lists of the
    # institution's works. False 404s the whole surface.
    enable_cited_works: bool = False
    # Literature mapper (/mapper and /api/v1/mapper). False 404s the
    # whole surface; flip on only when the mapper ships.
    enable_mapper: bool = False
    # Daily USD budget a project may draw from the server OpenAlex key
    # (mapper_requests costs since 00:00 UTC); above it the API answers
    # 402 openalex_budget and the UI asks for the user's own key.
    mapper_server_budget_usd: float = 0.10
    # Mapper freshness window in days: works fetched (or canon asks
    # answered) within it are reused, not re-fetched. The shared HTTP
    # cache TTL matches it.
    mapper_freshness_days: int = 30
    # Null raw usage-event IPs older than this many days (rows and country
    # stay). 0 disables the nightly prune loop entirely.
    usage_retention_days: int = 90
    # Trust CF-Connecting-IP from a private/loopback proxy (Cloudflare).
    # Leave False behind non-Cloudflare institutional proxies.
    trust_cf_header: bool = False
    jisc_api_key: str = ""
    # Zenodo OAuth application for jobs/publish_dumps_zenodo.py.
    zenodo_client_id: str = ""
    zenodo_client_secret: str = ""

    # Per-client /api request limits per minute (ratelimit.py); 0 turns a
    # group off. "heavy" is CSV exports and the embedding-model endpoints.
    rate_limit_per_minute: int = 600
    rate_limit_heavy_per_minute: int = 60
    rate_limit_feedback_per_minute: int = 10

    # Pure OAI-PMH endpoint (anonymous) and request pacing.
    pure_oai_base_url: str = "https://ris.utwente.nl/ws/oai"
    pure_oai_min_spacing: float = 1.0

    # Author identity source: "local" (journal-browser's own harvests —
    # the standalone default) or "utmd" (the ut-metadata DSN accelerator,
    # requires a DSN on the institution row or the global fallback).
    author_source: str = "local"
    # Per-author OpenAlex works-enrichment sweep budget (authors per run,
    # 50 batched A-ids per keyed call). 0 disables the sweep.
    openalex_author_sweep_max_authors: int = 2000

    # ORCID public API token for a registered client: lifts the daily
    # read quota from 25,000 (per IP, keyless) to 100,000 per client id.
    # Optional; every ORCID harvest route stays readable without it.
    orcid_api_token: str = ""
    # Days an author's ORCID works + employments read stays fresh; the
    # nightly harvest re-reads authors older than this, in rotating
    # slices that stay far below the daily quota.
    orcid_refresh_days: int = 30
    # Authors with an ORCID that one run reads per institution (two reads
    # each: works and employments). The nightly job covers every hosted
    # institution, so with two institutions the first fill, when every
    # author is stale, stays near 17,000 reads, inside the keyless 25,000
    # reads/day quota; later runs re-read far fewer authors than this.
    orcid_max_authors_per_run: int = 4000
    # Authors without an ORCID whose name-based ORCID discovery this run
    # may search (rotating slice, no-external-id authors first).
    # Discovery results are candidates only and never confirm an
    # identity. 0 disables discovery.
    orcid_discovery_max_authors: int = 300
    # Expanded-search hits stored per searched author (the review queue
    # shows them as candidates).
    orcid_max_candidates_per_author: int = 5
    # Works with a DOI that one Scholexplorer run asks per institution, two
    # requests each at about one request per second. 1500 works take about
    # 50 minutes. Never-checked works come first, then the oldest check.
    scholix_limit: int = 1500
    # Days a work's Scholexplorer dataset and software links stay fresh.
    # Datasets are often deposited long after the paper, so the nightly
    # run asks again for works checked longer ago than this.
    scholix_ttl_days: int = 365

    # Cited-works harvest (harvest/cited_works.py): the reference lists of
    # the institution's works from from_year onward, then the metadata of
    # every distinct cited work. Singleton GETs bill $0, so the rps knob
    # only shares the key's per-second limit with the other sweeps.
    cited_works_from_year: int = 2020
    # Citing year the cited endpoints count up to by default: the previous
    # calendar year, or this setting when it is lower (a higher value is
    # ignored, because the current year is never complete). Set it while a
    # data freeze pins the last complete citing year below the calendar,
    # for example when a backfill is still arriving; the page can include
    # later years per request with `partial=true`.
    cited_complete_through_year: int | None = None
    # Days before a fetched reference list is fetched again.
    cited_works_refs_ttl_days: int = 180
    # Days before a fetched cited work is fetched again (closed works use
    # the closed TTL, because a green copy can appear later).
    cited_works_ttl_days: int = 180
    cited_works_closed_ttl_days: int = 90
    # Client pace for the backfill: the key's ceiling is 30 requests per
    # second, so 20 leaves room for the nightly waves.
    cited_works_rps: float = 20
    # Cited works one nightly run fetches at most (--limit default).
    cited_works_nightly_limit: int = 50_000

    # Admin-curated ISSN ignore-list: treated as nonexistent on every
    # journal surface (search, facets, similar, author venues; detail 404s).
    ignored_issns: list[str] = []

    @property
    def window_years(self) -> list[int]:
        """Inclusive publication-year window, capped at the current year."""
        import datetime as dt

        last = self.data_window_end if self.data_window_end is not None else dt.date.today().year
        return list(range(self.data_window_start, min(last, dt.date.today().year) + 1))

    @property
    def ror_id(self) -> str:
        return self.institution_ror.rstrip("/").rsplit("/", 1)[-1]


# Settings overlay file: the admin panel's PUT writes here and every
# get_settings() call picks up edits live (mtime check). Env stays the
# fallback; YAML values win. Path override: JB_SETTINGS_YAML.
SETTINGS_YAML_ENV = "JB_SETTINGS_YAML"

_cache: dict[str, Any] = {}


def settings_yaml_path() -> Path:
    return Path(os.environ.get(SETTINGS_YAML_ENV, "settings.yaml"))


def load_settings_yaml() -> dict[str, Any]:
    """The overlay doc, {} when the file is missing or unreadable. YAML
    syntax errors still raise: a typo'd file must be visible, not silently
    dropped."""
    try:
        raw = settings_yaml_path().read_text(encoding="utf-8")
    except OSError:
        return {}
    data = yaml.safe_load(raw)
    return data if isinstance(data, dict) else {}


def _bridge_openalex_pacing_env() -> None:
    """Map JB_OPENALEX_MIN_INTERVAL_S onto the bibliofabric OpenAlex client's
    per-second rate (requests per second = 1 / interval). The bibliofabric
    client reads OPENALEX_MAX_REQUESTS_PER_SECOND itself when it is built,
    so every OpenAlexClient in the process honors the pacing knob without
    each construction site needing to pass it. An explicit
    OPENALEX_MAX_REQUESTS_PER_SECOND wins."""
    raw = os.environ.get("JB_OPENALEX_MIN_INTERVAL_S")
    if not raw:
        return
    try:
        interval = float(raw)
    except (TypeError, ValueError):
        return
    # An interval of 0 (or less) means "no floor": leave the client's own
    # default rate in place instead of dividing by zero.
    if interval <= 0:
        return
    os.environ.setdefault("OPENALEX_MAX_REQUESTS_PER_SECOND", f"{1.0 / interval:.6f}")


def get_settings() -> Settings:
    """Env-built Settings with settings.yaml merged over it. Reloads when
    the file's mtime changes, so admin edits land without a restart; with
    no file this is exactly the env behavior."""
    _bridge_openalex_pacing_env()
    path = settings_yaml_path()
    try:
        mtime: float | None = path.stat().st_mtime
    except OSError:
        mtime = None
    if _cache.get("mtime") != mtime or "settings" not in _cache:
        base = Settings()
        overlay = load_settings_yaml() if mtime is not None else {}
        # A YAML null (a bare `key:`) means "use the default": the seeded
        # settings.yaml.example ships empty keys, and a null must neither
        # crash validation nor shadow the JB_* env fallback.
        merged = {
            **base.model_dump(),
            **{k: v for k, v in overlay.items() if v is not None},
        }
        try:
            _cache["settings"] = Settings.model_validate(merged)
            # Only pin the mtime on success: a partial-file read retries.
            _cache["mtime"] = mtime
        except Exception:
            # In-place writes are not atomic: a concurrent read can catch a
            # truncated file. Keep the last good overlay until the write is
            # done (the next mtime check re-reads).
            if "settings" not in _cache:
                raise
    return _cache["settings"]


def reset_settings_cache() -> None:
    """Drop the cached Settings (the admin PUT after writing YAML; tests)."""
    _cache.clear()
