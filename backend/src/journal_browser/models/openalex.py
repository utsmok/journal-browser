"""OpenAlex works store + author identity review rows.

openalex_works is the normalized projection of the institution-scoped
OpenAlex works sweep (works_stats source_records) plus the budget-capped
per-author enrichment; it replaces the DSN's works-side features (journal
works tab, openalex-only merge, authorship edges). author_identities is
the review surface of the identity cascade: candidates never silently
become facts.
"""

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TIMESTAMP
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, _tstamp


class OpenalexWork(Base):
    """One OpenAlex work of the institution's population.

    authorships is the compact form [{a: bare A-id, n: display name,
    o: bare orcid}] — enough for identity resolution and the authorship
    edges without re-fetching. Full-replace per institution at rebuild;
    the same publication under two W-ids is tolerated (latest wins).
    """

    __tablename__ = "openalex_works"

    institution_id: Mapped[int] = mapped_column(
        ForeignKey("institutions.id", ondelete="CASCADE"), primary_key=True
    )
    w_id: Mapped[str] = mapped_column(Text, primary_key=True)
    doi_normalized: Mapped[str | None] = mapped_column(Text, nullable=True)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    work_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    oa_status: Mapped[str | None] = mapped_column(Text, nullable=True)
    venue_issn_l: Mapped[str | None] = mapped_column(Text, nullable=True)
    venue_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    # OpenAlex work language (ISO 639-1); feeds the modal journals.language.
    language: Mapped[str | None] = mapped_column(Text, nullable=True)
    # OpenAlex primary-location source type (journal, repository,
    # conference, ...); gap queries drop repository rows — a repository
    # copy is not evidence a work is missing from Pure, and the
    # institution's own research information system is repository-typed.
    source_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    authorships: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'")
    )
    cited_by_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    fwci: Mapped[float | None] = mapped_column(Float, nullable=True)
    is_retracted: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    # Provenance tag of the feeding harvest (works_stats / author:<n>).
    source: Mapped[str] = mapped_column(Text, nullable=False, server_default="works_stats")
    # OpenAlex work parts (Graph v12, 2026-11-15): parent works of this
    # work (chapter of a book, figure of a paper) in compact form
    # [{id: bare W-id, name: display name, rel: link type}]. is_part
    # drives the standalone/chapter/part serving filter. Payloads
    # harvested before v12 carry no parent_works; jobs/backfill_parts.py
    # fills those rows per DOI and stamps parts_checked_at.
    parent_works: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'")
    )
    is_part: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    # When the parts backfill fetched this row's DOI (regardless of
    # outcome); NULL marks the backfill's pending queue.
    parts_checked_at: Mapped[datetime | None] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )
    # CSV-export fields projected from the latest works_stats payload
    # (publication date, OA urls, distinct institution RORs exactly as
    # raw_export_fields renders them). Columns instead of a per-row
    # source_records payload read: the export query used to drag tens of
    # KB of TOASTed jsonb per row for these four cells. Rebuilt with the
    # store (full-replace per institution); 0068 backfilled existing rows.
    publication_date: Mapped[str | None] = mapped_column(Text, nullable=True)
    pdf_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    landing_page_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    institution_rors: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = _tstamp()

    __table_args__ = (
        CheckConstraint(
            "oa_status IN ('gold', 'hybrid', 'green', 'bronze', 'diamond', 'closed')",
            name="ck_openalex_works_oa_status",
        ),
        # Non-unique on purpose: merged OpenAlex profiles can carry one
        # publication under two W-ids with the same DOI; the serving paths
        # dedupe by DOI. The PK (institution_id, w_id) keeps rows distinct.
        Index(
            "ix_openalex_works_inst_doi",
            "institution_id",
            "doi_normalized",
            postgresql_where=text("doi_normalized IS NOT NULL"),
        ),
        # Covers the venue-scoped gap and chapter counts (is_part,
        # parent_works, work_type, year) without a heap fetch; migration
        # 0022 replaced the partial (institution_id, venue_issn_l) index
        # with it.
        Index(
            "ix_openalex_works_inst_venue_cover",
            "institution_id",
            "venue_issn_l",
            postgresql_include=[
                "is_part",
                "parent_works",
                "source",
                "source_type",
                "work_type",
                "year",
                "doi_normalized",
            ],
        ),
        Index(
            "ix_openalex_works_inst_year",
            "institution_id",
            "year",
            postgresql_where=text("year IS NOT NULL"),
        ),
    )


class OpenalexWorkAuthor(Base):
    """One attribution edge of the institution's store rows: work `w_id`
    names OpenAlex author `author_id` (lower-cased bare A-id, from the
    authorships projection; rebuilt with the store, full-replace per
    institution).

    Replaces the author_aids array probe: faculty-sized units carry
    ~1,200 author ids, the overlap matched most of the store so the
    planner skipped the GIN and the per-row && compare spent ~45 s on
    the EEMCS org-unit gap query. The author-first PK turns attribution
    into one indexed probe set (unit: author_id IN (...); work-joined
    EXISTS probes decorrelate into the same semi-join).
    """

    __tablename__ = "openalex_work_authors"

    institution_id: Mapped[int] = mapped_column(
        ForeignKey("institutions.id", ondelete="CASCADE"), primary_key=True
    )
    author_id: Mapped[str] = mapped_column(Text, primary_key=True)
    w_id: Mapped[str] = mapped_column(Text, primary_key=True)


class OpenalexWorkParent(Base):
    """One parent work (OpenAlex part-of) named by the institution's store
    rows: jobs/backfill_parts.py registers every distinct parent_works
    W-id and fills title/doi/work_type with one free single-entity GET.
    The fetched row is authoritative (the children's parent_works `name`
    is the pre-fetch fallback). Pure registration is derived at query
    time (EXISTS on doi_normalized against the works table) — a parent
    without a DOI cannot match and counts as unregistered.
    """

    __tablename__ = "openalex_work_parents"

    institution_id: Mapped[int] = mapped_column(
        ForeignKey("institutions.id", ondelete="CASCADE"), primary_key=True
    )
    parent_w_id: Mapped[str] = mapped_column(Text, primary_key=True)
    doi_normalized: Mapped[str | None] = mapped_column(Text, nullable=True)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    work_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = _tstamp()


class AuthorIdentity(Base):
    """One external identity proposal/decision for a local author.

    status: 'confirmed' (orcid-exact, corroborated, or admin-promoted),
    'candidate' (ambiguous or weakest-rung — review needed, never
    auto-promoted), 'rejected' (admin-decided, sticky across re-runs).
    Soft-keyed on purpose: the authors table is full-replaced per ingest,
    and identities are durable state that must survive it. The additive
    openalex_ids build consults this table: confirmed ids enter
    authors.openalex_ids, rejected ids stay out.
    """

    __tablename__ = "author_identities"

    institution_id: Mapped[int] = mapped_column(
        ForeignKey("institutions.id", ondelete="CASCADE"), primary_key=True
    )
    author_pure_uuid: Mapped[str] = mapped_column(Text, primary_key=True)
    source: Mapped[str] = mapped_column(Text, primary_key=True, server_default="openalex")
    external_id: Mapped[str] = mapped_column(Text, primary_key=True)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="candidate")
    method: Mapped[str | None] = mapped_column(Text, nullable=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    n_works: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    orcid_corroborated: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    evidence: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'")
    )
    updated_at: Mapped[datetime] = _tstamp()

    __table_args__ = (
        CheckConstraint(
            "status IN ('confirmed', 'candidate', 'rejected')",
            name="ck_author_identities_status",
        ),
        CheckConstraint(
            "source IN ('openalex', 'openaire', 'people', 'orcid')",
            name="ck_author_identities_source",
        ),
        Index(
            "ix_author_identities_inst_author",
            "institution_id",
            "author_pure_uuid",
        ),
        Index(
            "ix_author_identities_inst_status",
            "institution_id",
            "status",
        ),
    )


class OpenalexFunder(Base):
    """OpenAlex funder canon (jobs/harvest_openalex_funders.py).

    ror is the bare lowercase ROR id ("04ad7pn51"), fundref the bare
    FundRef number ("100009795") so jisc_funders/openaire_funders join
    directly.
    """

    __tablename__ = "openalex_funders"

    openalex_id: Mapped[str] = mapped_column(Text, primary_key=True)
    ror: Mapped[str | None] = mapped_column(Text, nullable=True)
    fundref: Mapped[str | None] = mapped_column(Text, nullable=True)
    display_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    country_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    grant_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    works_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cited_by_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    updated_at: Mapped[datetime] = _tstamp()


class FunderAward(Base):
    """One grant behind a work_funders award line (jobs/harvest_funder_awards.py).

    Keyed on the bare OpenAlex funder id plus the award string exactly as
    work_funders stores it, so the funder pages can join the two tables on
    the raw value. openalex_award_id is the matched OpenAlex award ("G…"
    id); it stays NULL when OpenAlex has no award for the pair, which is
    common — amounts arrive for only some funders, and unmatched pairs keep
    their row so the nightly TTL sweep does not re-query them forever. Raw
    payloads live in source_records (source openalex, entity award).
    """

    __tablename__ = "funder_awards"

    funder_openalex_id: Mapped[str] = mapped_column(Text, primary_key=True)
    award: Mapped[str] = mapped_column(Text, primary_key=True)
    # Bare OpenAlex award id ("G8506002601"); NULL = nothing matched.
    openalex_award_id: Mapped[str | None] = mapped_column(Text, nullable=True, index=True)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    funder_scheme: Mapped[str | None] = mapped_column(Text, nullable=True)
    funding_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    amount_usd: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    currency: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Upstream sends ISO dates, sometimes year-only; kept verbatim.
    start_date: Mapped[str | None] = mapped_column(Text, nullable=True)
    end_date: Mapped[str | None] = mapped_column(Text, nullable=True)
    lead_investigator_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    lead_investigator_orcid: Mapped[str | None] = mapped_column(Text, nullable=True)
    funded_works_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    harvested_at: Mapped[datetime] = _tstamp()

    __table_args__ = (
        CheckConstraint(
            "end_date IS NULL OR start_date IS NULL OR end_date >= start_date",
            name="ck_funder_awards_period",
        ),
        CheckConstraint(
            "currency IS NULL OR char_length(currency) <= 8", name="ck_funder_awards_currency"
        ),
    )
