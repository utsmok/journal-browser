"""Cited-works harvest tables (docs/plans/cited-works.md).

`citing_work_refs` and `work_references` store the reference links of the
institution's Pure works; `cited_works` is the fetch queue and the
projection of every distinct cited OpenAlex work, shared by all
institutions; `cited_reference_facts` is the flat serving table the
dashboard reads, rebuilt by the project step. Raw payloads of cited works
live in source_records (entity_type cited_work) and are pruned with the
other entity types.
"""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, TIMESTAMP
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, _tstamp

#: The fetch-status vocabulary every cited-works table shares.
REF_STATUSES = ("pending", "ok", "not_found", "failed")

#: Shared row id for cited works with no publisher: the primary location's
#: source is a repository, or the lineage root is not a publisher (an
#: institution id). These works keep every total and analysis; grouped per
#: publisher they form one "No publisher" bundle row whose imprint level
#: (host_org_id) carries the primary source id, so the expanded row lists
#: the repositories. top_publisher_name stays NULL. This is distinct from
#: the unknown publisher (top_publisher_id NULL): metadata missing.
NO_PUBLISHER_ID = "no-publisher"


class CitingWorkRef(Base):
    """One citing W-id of one Pure work: whether its reference list was
    fetched. Primary key (institution_id, w_id, pure_uuid) because one
    W-id can belong to two Pure works and one Pure work can carry two
    W-ids. Seeded by harvest.cited_works.seed from the confirmed
    work_identity rows; `citing_year`/`citing_work_type` copy the works
    columns so the facts table needs no join."""

    __tablename__ = "citing_work_refs"

    institution_id: Mapped[int] = mapped_column(
        ForeignKey("institutions.id", ondelete="CASCADE"), primary_key=True
    )
    w_id: Mapped[str] = mapped_column(Text, primary_key=True)
    pure_uuid: Mapped[str] = mapped_column(Text, primary_key=True)
    citing_year: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    citing_work_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Length of referenced_works; null until fetched (and for a 404).
    refs_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Which source gave a non-empty list: OpenAlex, the article's own JATS
    # reference list, or both. Null when neither did.
    refs_source: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Entries in the article's own reference list (Europe PMC JATS): 0
    # when the document has a body and lists none, null until asked and
    # whenever jats_refs_reason says why no list could be read.
    jats_refs_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    jats_refs_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="pending")
    fetched_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = _tstamp()

    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'ok', 'not_found', 'failed')",
            name="ck_citing_work_refs_status",
        ),
        CheckConstraint(
            "refs_source IN ('openalex', 'jats', 'both')",
            name="ck_citing_work_refs_refs_source",
        ),
        CheckConstraint(
            "jats_refs_reason IN ('no_full_text', 'withheld', 'no_body', 'bad_document')",
            name="ck_citing_work_refs_jats_refs_reason",
        ),
        # A count or a reason, never both.
        CheckConstraint(
            "NOT (jats_refs_count IS NOT NULL AND jats_refs_reason IS NOT NULL)",
            name="ck_citing_work_refs_jats_state",
        ),
        ForeignKeyConstraint(
            ["institution_id", "pure_uuid"],
            ["works.institution_id", "works.pure_uuid"],
            ondelete="CASCADE",
        ),
    )


class WorkReference(Base):
    """One reference edge from a citing Pure work to a cited OpenAlex
    work, deduplicated across the Pure work's W-ids. The edges of a Pure
    work are replaced in one transaction when its references are fetched
    again. Reference lists are not stored raw: this table is their
    content. `refs_source` says which list named the reference: OpenAlex,
    the article's own JATS reference list, or both."""

    __tablename__ = "work_references"

    institution_id: Mapped[int] = mapped_column(
        ForeignKey("institutions.id", ondelete="CASCADE"), primary_key=True
    )
    pure_uuid: Mapped[str] = mapped_column(Text, primary_key=True)
    cited_w_id: Mapped[str] = mapped_column(Text, primary_key=True)
    refs_source: Mapped[str] = mapped_column(Text, nullable=False, server_default="openalex")

    __table_args__ = (
        ForeignKeyConstraint(
            ["institution_id", "pure_uuid"],
            ["works.institution_id", "works.pure_uuid"],
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "refs_source IN ('openalex', 'jats', 'both')",
            name="ck_work_references_refs_source",
        ),
        Index("ix_work_references_cited_w_id", "cited_w_id"),
    )


class CitedWork(Base):
    """One distinct cited OpenAlex work, shared by all institutions: the
    fetch queue (status, attempts, fetched_at, resolved_w_id) and the
    projection of the latest payload in one row. `journal_issn_l` is
    resolved outside the payload projection: journals.issn_l where
    journals.openalex_id = source_id, else source_issn_l. Raw payloads
    land in source_records (entity_type cited_work) through IngestSession.
    """

    __tablename__ = "cited_works"

    w_id: Mapped[str] = mapped_column(Text, primary_key=True)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="pending")
    # Failed attempts since the last success; 5 gives up.
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    # Last successful fetch or 404.
    fetched_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    # The id the response names when it differs from w_id (merged works).
    resolved_w_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    doi_normalized: Mapped[str | None] = mapped_column(Text, nullable=True)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    work_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    language: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_retracted: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    is_paratext: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    publication_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    publication_date: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_issn_l: Mapped[str | None] = mapped_column(Text, nullable=True)
    journal_issn_l: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_is_oa: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    source_in_doaj: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    host_org_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    host_org_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    # OpenAlex host-organization lineage, self first and root last.
    publisher_lineage: Mapped[list[str] | None] = mapped_column(ARRAY(Text), nullable=True)
    publisher_lineage_names: Mapped[list[str] | None] = mapped_column(ARRAY(Text), nullable=True)
    # The lineage root (last element); "Unknown publisher" when null.
    top_publisher_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    top_publisher_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_oa: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    oa_status: Mapped[str | None] = mapped_column(Text, nullable=True)
    oa_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    any_repository_has_fulltext: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    best_oa_host: Mapped[str | None] = mapped_column(Text, nullable=True)
    best_oa_version: Mapped[str | None] = mapped_column(Text, nullable=True)
    best_oa_license: Mapped[str | None] = mapped_column(Text, nullable=True)
    primary_license: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Distinct sorted licences over all locations.
    licenses: Mapped[list[str] | None] = mapped_column(ARRAY(Text), nullable=True)
    apc_list_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    cited_by_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    primary_topic_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    subfield: Mapped[str | None] = mapped_column(Text, nullable=True)
    field: Mapped[str | None] = mapped_column(Text, nullable=True)
    domain: Mapped[str | None] = mapped_column(Text, nullable=True)
    # A chapter's book, a figure's paper (first parent_works entry).
    parent_w_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = _tstamp()

    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'ok', 'not_found', 'failed')",
            name="ck_cited_works_status",
        ),
        CheckConstraint(
            "oa_status IN ('gold', 'hybrid', 'green', 'bronze', 'diamond', 'closed')",
            name="ck_cited_works_oa_status",
        ),
        CheckConstraint(
            "best_oa_host IN ('publisher', 'repository')",
            name="ck_cited_works_best_oa_host",
        ),
        # The fetch loop reads exactly the rows this index lists.
        Index(
            "ix_cited_works_status_todo",
            "status",
            postgresql_where=text("status <> 'ok'"),
        ),
        Index("ix_cited_works_top_publisher", "top_publisher_id"),
    )


class CitedReferenceFact(Base):
    """One reference link with the cited work's attributes copied in: the
    flat serving table (dashboard phase). Rebuilt wholesale per
    institution by harvest.cited_works.project from work_references,
    citing_work_refs and cited_works. `age_years` is citing_year minus
    publication_year (negatives kept, null when either is null);
    `cited_is_own` marks references to the institution's own confirmed
    works; `deal_id` is the institution's current deal that lists the
    cited work's journal (latest end_year wins); `read_deal_id` is the
    institution's current read deal that covers the cited work (rule
    precedence issn > source > publisher > deal_journals, ties to the
    lowest read_deals.id; read deals with a past end_year never match)."""

    __tablename__ = "cited_reference_facts"

    institution_id: Mapped[int] = mapped_column(
        ForeignKey("institutions.id", ondelete="CASCADE"), primary_key=True
    )
    pure_uuid: Mapped[str] = mapped_column(Text, primary_key=True)
    cited_w_id: Mapped[str] = mapped_column(Text, ForeignKey("cited_works.w_id"), primary_key=True)
    citing_year: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    citing_work_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    age_years: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    cited_is_own: Mapped[bool] = mapped_column(Boolean, nullable=False)
    deal_id: Mapped[int | None] = mapped_column(ForeignKey("deals.id"), nullable=True)
    read_deal_id: Mapped[int | None] = mapped_column(
        ForeignKey("read_deals.id", ondelete="SET NULL"), nullable=True
    )
    # Copies of the cited_works projection columns the dashboard filters
    # and charts read; rebuilt, never written elsewhere.
    publication_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    work_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    language: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    # The cited work's merged id when it differs from cited_w_id; the
    # unit=cited counts probe both.
    resolved_w_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    journal_issn_l: Mapped[str | None] = mapped_column(Text, nullable=True)
    host_org_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    host_org_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    top_publisher_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    top_publisher_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_oa: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    oa_status: Mapped[str | None] = mapped_column(Text, nullable=True)
    best_oa_host: Mapped[str | None] = mapped_column(Text, nullable=True)
    best_oa_license: Mapped[str | None] = mapped_column(Text, nullable=True)
    primary_topic_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    subfield: Mapped[str | None] = mapped_column(Text, nullable=True)
    field: Mapped[str | None] = mapped_column(Text, nullable=True)
    domain: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Content kind derived from the cited work (journal_browser.queries
    # .cited_kind_sql): unknown | repository | book | serial. Nullable
    # until the projection (or migration 0028) stamps it; reads treat
    # NULL as unknown.
    kind: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_retracted: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    is_paratext: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")

    __table_args__ = (
        ForeignKeyConstraint(
            ["institution_id", "pure_uuid"],
            ["works.institution_id", "works.pure_uuid"],
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "kind IN ('unknown', 'repository', 'book', 'serial')",
            name="ck_cited_reference_facts_kind",
        ),
        Index("ix_cited_reference_facts_inst_year", "institution_id", "citing_year"),
        Index("ix_cited_reference_facts_inst_publisher", "institution_id", "top_publisher_id"),
        Index("ix_cited_reference_facts_inst_journal", "institution_id", "journal_issn_l"),
    )


class CitedReferenceRollup(Base):
    """Pre-aggregated publisher/facet rollup of `cited_reference_facts`.

    Drops `pure_uuid`, `cited_w_id`, `source_id`, `publication_year`, and
    `age_years` to achieve ~5x row compression for fast reference-level
    totals, facets, publisher tables, and trends. Rebuilt per institution
    by `harvest.cited_works.project`.
    """

    __tablename__ = "cited_reference_rollup"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    institution_id: Mapped[int] = mapped_column(
        ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False
    )
    citing_year: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    citing_work_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    top_publisher_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    top_publisher_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    host_org_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    host_org_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    work_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    oa_status: Mapped[str | None] = mapped_column(Text, nullable=True)
    best_oa_license: Mapped[str | None] = mapped_column(Text, nullable=True)
    field: Mapped[str | None] = mapped_column(Text, nullable=True)
    deal_id: Mapped[int | None] = mapped_column(ForeignKey("deals.id"), nullable=True)
    read_deal_id: Mapped[int | None] = mapped_column(
        ForeignKey("read_deals.id", ondelete="SET NULL"), nullable=True
    )
    language: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Content kind twin of the facts column (ck_cited_reference_rollup_kind).
    kind: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_retracted: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    is_paratext: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    cited_is_own: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    ref_count: Mapped[int] = mapped_column(Integer, nullable=False)

    __table_args__ = (
        CheckConstraint(
            "kind IN ('unknown', 'repository', 'book', 'serial')",
            name="ck_cited_reference_rollup_kind",
        ),
        Index("ix_cited_reference_rollup_inst_year", "institution_id", "citing_year"),
        Index("ix_cited_reference_rollup_inst_pub", "institution_id", "top_publisher_id"),
    )


class CitedWorkUnit(Base):
    """Organisational unit of one citing work, derived from the work's own
    Pure affiliations (work_pure_authors.affiliations walked through
    pure_org_parents), not from the authors' current profiles; a work with
    no affiliation-derived unit at a level falls back to its confirmed
    authors' profile units (journal_browser.queries.CITED_WORK_UNITS_SQL,
    rebuilt per institution by harvest.cited_works.project). One row per
    distinct (work, level, unit); a work with no unit at a level has no
    row at that level. `unit` carries the org display name (the profile
    columns' vocabulary), so the units filter keeps one value space.
    Levels: faculty | group | institute."""

    __tablename__ = "cited_work_units"

    institution_id: Mapped[int] = mapped_column(
        ForeignKey("institutions.id", ondelete="CASCADE"), primary_key=True
    )
    pure_uuid: Mapped[str] = mapped_column(Text, primary_key=True)
    level: Mapped[str] = mapped_column(Text, primary_key=True)
    unit: Mapped[str] = mapped_column(Text, primary_key=True)

    __table_args__ = (
        CheckConstraint(
            "level IN ('faculty', 'group', 'institute')",
            name="ck_cited_work_units_level",
        ),
        Index("ix_cited_work_units_inst_level_unit", "institution_id", "level", "unit"),
    )
