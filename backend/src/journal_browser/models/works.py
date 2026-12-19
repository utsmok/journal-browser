from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    SmallInteger,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, _tstamp


class Work(Base):
    """Canonical institution work harvested from its Pure via OAI-PMH."""

    __tablename__ = "works"

    institution_id: Mapped[int] = mapped_column(ForeignKey("institutions.id"), primary_key=True)
    pure_uuid: Mapped[str] = mapped_column(Text, primary_key=True)
    doi_normalized: Mapped[str | None] = mapped_column(Text, nullable=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    norm_title: Mapped[str] = mapped_column(Text, nullable=False)
    year: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    work_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    publisher: Mapped[str | None] = mapped_column(Text, nullable=True)
    cerif_issn: Mapped[str | None] = mapped_column(Text, nullable=True)
    oa_status: Mapped[str | None] = mapped_column(Text, nullable=True)
    journal_issn_l: Mapped[str | None] = mapped_column(
        Text, ForeignKey("journals.issn_l"), nullable=True
    )
    first_seen_run: Mapped[int] = mapped_column(ForeignKey("harvest_runs.id"), nullable=False)
    last_seen_run: Mapped[int] = mapped_column(ForeignKey("harvest_runs.id"), nullable=False)
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Per-work funders-fetch state (harvest.work_funders): when this
    # work's OpenAlex awards were last fetched. Zero-award works carry no
    # work_funders row, so without this stamp they would stay eligible
    # forever and be re-fetched every nightly sweep (migration 0069).
    funders_checked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Per-work Scholexplorer-link state (harvest.research_outputs): when
    # this work's DOI was last asked for dataset/software links. Works with
    # no links carry no link row, so without this stamp they would be
    # re-queried every nightly sweep.
    scholix_checked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    updated_at: Mapped[datetime] = _tstamp()

    __table_args__ = (
        CheckConstraint(
            "oa_status IN ('gold', 'hybrid', 'green', 'bronze', 'diamond', 'closed')",
            name="ck_works_oa_status",
        ),
        # Pure occasionally carries one publication under two uuids; the
        # twin keeps the DOI and the other row stays NULL-doi.
        Index(
            "uq_works_inst_doi",
            "institution_id",
            "doi_normalized",
            unique=True,
            postgresql_where=text("doi_normalized IS NOT NULL"),
        ),
        Index(
            "ix_works_inst_journal",
            "institution_id",
            "journal_issn_l",
            postgresql_where=text("journal_issn_l IS NOT NULL"),
        ),
    )


# ON CONFLICT targets live as literals in harvest code; this constant is
# the single name the model, the migration, and those statements share.
WORK_IDENTITY_UQ = "uq_work_identity_source"


class WorkIdentity(Base):
    """Cross-source identity link between an external record and a work.

    matched_by: 'doi' (auto-confirm), 'trgm:<threshold>[+v][+a]' (fuzzy,
    curation candidates), or 'verbatim' (shared source string).
    """

    __tablename__ = "work_identity"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    institution_id: Mapped[int] = mapped_column(ForeignKey("institutions.id"), nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    source_pk: Mapped[str] = mapped_column(Text, nullable=False)
    work_id: Mapped[str] = mapped_column(Text, nullable=False)
    matched_by: Mapped[str] = mapped_column(Text, nullable=False)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="candidate")
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = _tstamp()
    updated_at: Mapped[datetime] = _tstamp()

    __table_args__ = (
        CheckConstraint(
            "status IN ('confirmed', 'missing', 'candidate')",
            name="ck_work_identity_status",
        ),
        CheckConstraint(
            "matched_by ~ '^(doi|verbatim|trgm:.+)$'",
            name="ck_work_identity_matched_by",
        ),
        ForeignKeyConstraint(
            ["institution_id", "work_id"],
            ["works.institution_id", "works.pure_uuid"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("institution_id", "source", "source_pk", name=WORK_IDENTITY_UQ),
        Index("ix_work_identity_inst_work", "institution_id", "work_id"),
    )


class WorkFunder(Base):
    """Funder/grant rows per UT work, harvested from OpenAlex works awards."""

    __tablename__ = "work_funders"

    institution_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    pure_uuid: Mapped[str] = mapped_column(Text, primary_key=True)
    funder_openalex_id: Mapped[str] = mapped_column(Text, primary_key=True)
    funder_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    award: Mapped[str | None] = mapped_column(Text, nullable=True)
    harvested_at: Mapped[datetime] = _tstamp()

    __table_args__ = (
        ForeignKeyConstraint(
            ["institution_id", "pure_uuid"],
            ["works.institution_id", "works.pure_uuid"],
            ondelete="CASCADE",
        ),
    )


class OpenaireWorkFacts(Base):
    """OpenAIRE-derived facts per confirmed OpenAIRE work identity.

    Derived store, rebuilt from the latest source_records payload by
    harvest.openaire_facts (full idempotent refresh keyed on the confirmed
    work_identity set): usage counts, the diamond flag, the OA color and
    the license/fulltext/embargo facts serve journal detail enrichment;
    fos/projects feed the detail card's subject and funder breakdowns.
    Labels stay as OpenAIRE serves them (oa_color verbatim, 'FOS' scheme
    values verbatim) so a later re-derive never rewrites history.
    """

    __tablename__ = "openaire_work_facts"

    institution_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("institutions.id", ondelete="CASCADE"), primary_key=True
    )
    pure_uuid: Mapped[str] = mapped_column(Text, primary_key=True)
    # Provenance: the OpenAIRE record id that fed this row.
    source_pk: Mapped[str] = mapped_column(Text, nullable=False)
    views: Mapped[int | None] = mapped_column(Integer, nullable=True)
    downloads: Mapped[int | None] = mapped_column(Integer, nullable=True)
    diamond: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    # OpenAIRE openAccessColor, verbatim (e.g. 'gold', 'hybrid').
    oa_color: Mapped[str | None] = mapped_column(Text, nullable=True)
    # ResearchProduct.license (first non-empty instance license).
    license: Mapped[str | None] = mapped_column(Text, nullable=True)
    # ResearchProduct.open_access_url (first OPEN instance url).
    oa_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Longest usable ResearchProduct description (the abstract). Surfaces on
    # works without an OpenAlex record, labeled as OpenAIRE's copy.
    abstract: Mapped[str | None] = mapped_column(Text, nullable=True)
    # When the links sweep last fetched this work's Graph relations; null
    # until the first fetch. A work without relations is stamped too.
    links_fetched_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Max embargo end across instances.
    embargo_end: Mapped[date | None] = mapped_column(Date, nullable=True)
    # Sorted unique FOS subject values ("0101 mathematics", ...).
    fos: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'"))
    # Project list [{id, funder, code, acronym}] as stored verbatim above.
    projects: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'"))
    updated_at: Mapped[datetime] = _tstamp()

    __table_args__ = (
        ForeignKeyConstraint(
            ["institution_id", "pure_uuid"],
            ["works.institution_id", "works.pure_uuid"],
            ondelete="CASCADE",
        ),
    )
