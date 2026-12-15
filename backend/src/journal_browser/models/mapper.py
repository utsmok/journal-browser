"""Literature mapper schema: projects, fused works, request log, papers,
events, topic links, jobs, and artifacts.

All mapper tables are created in one migration (0039_mapper); later mapper
slices must not add migrations. The project id (32 hex chars from
secrets.token_hex(16)) is the only way to reach project rows: no listing
endpoint exists. `mapper_requests` deliberately has no project foreign key
so the call log survives a deleted project.
"""

from typing import Any, Literal

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Numeric,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TIMESTAMP
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, _tstamp

PROJECT_STATES = ("core", "included", "candidate", "excluded")
PAPER_DIRECTIONS = ("references", "citing", "related", "recommendations")
REQUEST_CLASSES = (
    "search",
    "filter",
    "group_by",
    "single",
    "semantic",
    "autocomplete",
    "text",
    "content",
    "other",
)
CREDENTIALS = ("server", "user", "anonymous", "registered")
JOB_STATUSES = ("queued", "running", "done", "failed", "interrupted", "cancelled")
TIER_VALUES = ("light", "full")
SCREENING_LABELS = ("relevant", "irrelevant")
TOPIC_LINK_METHODS = ("co-assignment", "published", "embedding", "exact")


def _project_fk() -> ForeignKey:
    return ForeignKey("mapper_projects.id", ondelete="CASCADE")


def _work_fk() -> ForeignKey:
    return ForeignKey("mapper_works.id", ondelete="CASCADE")


def _default_obj() -> dict[str, Any]:
    return {}


#: Shared value sets; routers and services import these instead of
#: redefining the literals.
ProjectState = Literal["core", "included", "candidate", "excluded"]
ScreeningLabel = Literal["relevant", "irrelevant"]
JobStatus = Literal["queued", "running", "done", "failed", "interrupted", "cancelled"]


class MapperProject(Base):
    """One literature-mapping project. The id is the access secret."""

    __tablename__ = "mapper_projects"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    brief: Mapped[str] = mapped_column(Text, nullable=False, default="")
    institution_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Per-project JSON blobs: user settings (europepmc: true, ...), the
    # vocabulary stage output, the query tree, and the map specification.
    settings: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=_default_obj, server_default=text("'{}'::jsonb")
    )
    vocabulary: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=_default_obj, server_default=text("'{}'::jsonb")
    )
    query_tree: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=_default_obj, server_default=text("'{}'::jsonb")
    )
    map_spec: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=_default_obj, server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[Any] = _tstamp()
    updated_at: Mapped[Any] = _tstamp()


class MapperWork(Base):
    """Projection of one fused bibliocanon work for fast queries.

    Raw responses and per-source records live in the canon SQLite store at
    {landing_dir}/mapper/canon.sqlite; this row carries what list views and
    the inspector need. Unique partial indexes keep one row per DOI,
    OpenAlex id, and PMID; a fused work that carries several of them is
    merged into the oldest matching row (projects.merge helpers).
    """

    __tablename__ = "mapper_works"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    canonical_id: Mapped[str] = mapped_column(Text, nullable=False)
    doi: Mapped[str | None] = mapped_column(Text, nullable=True)
    openalex_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    pmid: Mapped[str | None] = mapped_column(Text, nullable=True)
    pmcid: Mapped[str | None] = mapped_column(Text, nullable=True)
    arxiv_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    s2_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    type: Mapped[str | None] = mapped_column(Text, nullable=True)
    venue: Mapped[str | None] = mapped_column(Text, nullable=True)
    abstract: Mapped[str | None] = mapped_column(Text, nullable=True)
    language: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_retracted: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    # {source: cited-by count} as reported by each source.
    cited_by: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=_default_obj, server_default=text("'{}'::jsonb")
    )
    # Flattened bibliocanon topics: [{scheme, id, name, score, major, trust, source, level}].
    topics: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    authors: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    referenced_openalex_ids: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, default=list
    )
    related_openalex_ids: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, default=list
    )
    # Field values per source for the inspector: abstract presence, type,
    # language, cited-by count, retraction, license.
    per_source: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=_default_obj, server_default=text("'{}'::jsonb")
    )
    # Which sources answered for this work.
    sources: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default=list)
    tier: Mapped[str] = mapped_column(Text, nullable=False, default="light")
    embedding: Mapped[Any] = mapped_column(Vector(384), nullable=True)
    embedding_text_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    fetched_at: Mapped[Any] = _tstamp()
    fused_at: Mapped[Any] = _tstamp()

    __table_args__ = (
        CheckConstraint("tier IN ('light', 'full')", name="ck_mapper_works_tier"),
        Index(
            "uq_mapper_works_doi",
            "doi",
            unique=True,
            postgresql_where=text("doi IS NOT NULL"),
        ),
        Index(
            "uq_mapper_works_openalex_id",
            "openalex_id",
            unique=True,
            postgresql_where=text("openalex_id IS NOT NULL"),
        ),
        Index(
            "uq_mapper_works_pmid",
            "pmid",
            unique=True,
            postgresql_where=text("pmid IS NOT NULL"),
        ),
    )


class MapperCitationEdge(Base):
    """One citation edge as observed by one source (no merge across sources)."""

    __tablename__ = "mapper_citation_edges"

    citing_id: Mapped[int] = mapped_column(
        ForeignKey("mapper_works.id", ondelete="CASCADE", name="fk_mapper_citation_edges_citing"),
        primary_key=True,
    )
    cited_id: Mapped[int] = mapped_column(
        ForeignKey("mapper_works.id", ondelete="CASCADE", name="fk_mapper_citation_edges_cited"),
        primary_key=True,
    )
    source: Mapped[str] = mapped_column(Text, primary_key=True)
    from_reference_list: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    observed_at: Mapped[Any] = _tstamp()

    __table_args__ = (Index("ix_mapper_citation_edges_cited_id", "cited_id"),)


class MapperExpansion(Base):
    """Marks which (work, direction, source) expansions already ran."""

    __tablename__ = "mapper_expansions"

    work_id: Mapped[int] = mapped_column(_work_fk(), primary_key=True)
    direction: Mapped[str] = mapped_column(Text, primary_key=True)
    source: Mapped[str] = mapped_column(Text, primary_key=True)
    expanded_at: Mapped[Any] = _tstamp()
    n_results: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    __table_args__ = (
        CheckConstraint(
            "direction IN ('references', 'citing', 'related', 'recommendations')",
            name="ck_mapper_expansions_direction",
        ),
    )


class MapperRequest(Base):
    """One logged mapper API call (project_id null = not tied to a project).

    Rows are written asynchronously by the request log queue so client
    listeners never block. credential 'server'/'registered'/'anonymous' are
    the site's own keys, 'user' is a browser-supplied key. POST bodies
    (Semantic Scholar recommendations) are stored inline; URLs are stored
    credential-free.
    """

    __tablename__ = "mapper_requests"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    project_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    method: Mapped[str] = mapped_column(Text, nullable=False, default="GET")
    endpoint: Mapped[str] = mapped_column(Text, nullable=False)
    params: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=_default_obj, server_default=text("'{}'::jsonb")
    )
    status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    call_class: Mapped[str] = mapped_column(Text, nullable=False, default="other")
    cost_usd: Mapped[Any] = mapped_column(
        # Numeric(10,6): the smallest logged cost is $0.0001.
        Numeric(10, 6),
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    cache_hit: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    credential: Mapped[str] = mapped_column(Text, nullable=False, default="server")
    body: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[Any] = _tstamp()

    __table_args__ = (
        CheckConstraint(
            "call_class IN (" + ", ".join(f"'{c}'" for c in REQUEST_CLASSES) + ")",
            name="ck_mapper_requests_call_class",
        ),
        CheckConstraint(
            "credential IN (" + ", ".join(f"'{c}'" for c in CREDENTIALS) + ")",
            name="ck_mapper_requests_credential",
        ),
        Index("ix_mapper_requests_project_created", "project_id", "created_at"),
        Index("ix_mapper_requests_source_created", "source", "created_at"),
    )


class MapperProjectPaper(Base):
    """One paper in one project with its state and provenance trail."""

    __tablename__ = "mapper_project_papers"

    project_id: Mapped[str] = mapped_column(_project_fk(), primary_key=True)
    work_id: Mapped[int] = mapped_column(_work_fk(), primary_key=True)
    state: Mapped[ProjectState] = mapped_column(Text, nullable=False, default="candidate")
    # [{via, from_work_id, clause, direction, source, round, at}, ...].
    provenance: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    round: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    screening_label: Mapped[ScreeningLabel | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[Any] = _tstamp()

    __table_args__ = (
        CheckConstraint(
            "state IN ('core', 'included', 'candidate', 'excluded')",
            name="ck_mapper_project_papers_state",
        ),
        CheckConstraint(
            "screening_label IS NULL OR screening_label IN ('relevant', 'irrelevant')",
            name="ck_mapper_project_papers_screening_label",
        ),
    )


class MapperProjectEvent(Base):
    """Append-only project log: state changes, query runs, job outcomes."""

    __tablename__ = "mapper_project_events"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    project_id: Mapped[str] = mapped_column(_project_fk(), nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=_default_obj, server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[Any] = _tstamp()


class MapperTopicLink(Base):
    """A topic crosswalk pair with its association measures.

    project_id null rows are global (published crosswalk tables). The
    unique constraint treats NULLs as equal, so one row per pair per
    project per method.
    """

    __tablename__ = "mapper_topic_links"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    project_id: Mapped[str | None] = mapped_column(_project_fk(), nullable=True)
    scheme_a: Mapped[str] = mapped_column(Text, nullable=False)
    term_a: Mapped[str] = mapped_column(Text, nullable=False)
    scheme_b: Mapped[str] = mapped_column(Text, nullable=False)
    term_b: Mapped[str] = mapped_column(Text, nullable=False)
    p_b_given_a: Mapped[float] = mapped_column(nullable=False)
    pmi: Mapped[float] = mapped_column(nullable=False)
    jaccard: Mapped[float | None] = mapped_column(nullable=True)
    support: Mapped[int | None] = mapped_column(Integer, nullable=True)
    method: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str | None] = mapped_column(Text, nullable=True)
    computed_at: Mapped[Any] = _tstamp()

    __table_args__ = (
        CheckConstraint(
            "method IN ('co-assignment', 'published', 'embedding', 'exact')",
            name="ck_mapper_topic_links_method",
        ),
        UniqueConstraint(
            "project_id",
            "scheme_a",
            "term_a",
            "scheme_b",
            "term_b",
            "method",
            name="uq_mapper_topic_links_pair",
            postgresql_nulls_not_distinct=True,
        ),
    )


class MapperJob(Base):
    """One background mapper job; the asyncio task lives in jobs.py."""

    __tablename__ = "mapper_jobs"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    project_id: Mapped[str] = mapped_column(_project_fk(), nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[JobStatus] = mapped_column(Text, nullable=False, default="queued")
    progress: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=_default_obj, server_default=text("'{}'::jsonb")
    )
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[Any] = _tstamp()
    started_at: Mapped[Any] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    finished_at: Mapped[Any] = mapped_column(TIMESTAMP(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'running', 'done', 'failed', 'interrupted', 'cancelled')",
            name="ck_mapper_jobs_status",
        ),
    )


class MapperArtifact(Base):
    """Free-form per-slice JSON payloads keyed by (project, kind, key)."""

    __tablename__ = "mapper_artifacts"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    project_id: Mapped[str] = mapped_column(_project_fk(), nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    key: Mapped[str] = mapped_column(Text, nullable=False)
    data: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=_default_obj, server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[Any] = _tstamp()

    __table_args__ = (
        UniqueConstraint("project_id", "kind", "key", name="uq_mapper_artifacts_key"),
    )
