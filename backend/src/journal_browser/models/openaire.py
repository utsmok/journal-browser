"""OpenAIRE graph v3 canon entities."""

from datetime import datetime
from typing import Any

from sqlalchemy import (
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, _tstamp


class OpenaireFunder(Base):
    """OpenAIRE graph v3 funder (jobs/harvest_openaire_funders.py).

    ror is the bare lowercase ROR id when the payload yields one, else
    NULL; joins openalex_funders.ror / jisc_funders.ror directly.
    """

    __tablename__ = "openaire_funders"

    openaire_id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str | None] = mapped_column(Text, nullable=True)
    short_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    website_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    jurisdiction: Mapped[str | None] = mapped_column(Text, nullable=True)
    ror: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = _tstamp()


class OpenaireFunderStream(Base):
    """Top funding streams (funding level 0) per OpenAIRE funder.

    Harvested from the explore backend's facetSearch (portal-search
    projects): the level-0 facet values with project counts for each
    OPENAIRE_FUNDER_CODES entry. Top 10 per funder (facet cap); grant
    amounts are NOT harvested — the payloads leave them zero/missing for
    most funders, so sums would mislead."""

    __tablename__ = "openaire_funder_streams"

    funder_openaire_id: Mapped[str] = mapped_column(
        Text, ForeignKey("openaire_funders.openaire_id", ondelete="CASCADE"), primary_key=True
    )
    level0_id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str | None] = mapped_column(Text, nullable=True)
    n_projects: Mapped[int] = mapped_column(Integer, nullable=False)
    updated_at: Mapped[datetime] = _tstamp()


class OpenairePerson(Base):
    """One OpenAIRE person record fetched by a stored author ORCID
    (jobs/harvest_openaire_persons.py, persons.batch_get_by_orcid).

    Evidence only: the payload backs the author page's OpenAIRE
    affiliation note and never overwrites a canonical author name. One
    row per (institution, ORCID); an ORCID without a graph person record
    stays absent, and the next refresh retries it.

    author_pure_uuid is plain data, not a foreign key: the nightly
    author ingest full-replaces the authors table, and an FK with
    ON DELETE CASCADE (the original shape) wiped this table every
    night right after the weekly harvest filled it. Stale rows for
    authors that left the roster are harmless — the author page reads
    by (institution, orcid) of a live record."""

    __tablename__ = "openaire_persons"

    institution_id: Mapped[int] = mapped_column(
        ForeignKey("institutions.id", ondelete="CASCADE"), primary_key=True
    )
    orcid: Mapped[str] = mapped_column(Text, primary_key=True)
    author_pure_uuid: Mapped[str] = mapped_column(Text, nullable=False)
    openaire_person_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    display_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    fetched_at: Mapped[datetime] = _tstamp()


class OpenaireWorkLink(Base):
    """One relation target of a confirmed OpenAIRE work identity, from the
    Graph links route (harvest/openaire_links.py).

    One row per (work, relation, target identifier): a work funded by a
    project carries the grant's rows, an extended version carries the
    other version's. target_key — "scheme:pid", or the bare pid when the
    graph names no scheme — sits in the PK because the scheme is
    nullable. Rows refresh on a 90-day TTL; rows of works whose identity
    is no longer confirmed are pruned each run."""

    __tablename__ = "openaire_work_links"

    institution_id: Mapped[int] = mapped_column(
        ForeignKey("institutions.id", ondelete="CASCADE"), primary_key=True
    )
    pure_uuid: Mapped[str] = mapped_column(Text, primary_key=True)
    source_pk: Mapped[str] = mapped_column(Text, nullable=False)
    relation: Mapped[str] = mapped_column(Text, primary_key=True)
    target_pid: Mapped[str] = mapped_column(Text, nullable=False)
    target_pid_scheme: Mapped[str | None] = mapped_column(Text, nullable=True)
    target_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    target_key: Mapped[str] = mapped_column(Text, primary_key=True)
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["institution_id", "pure_uuid"],
            ["works.institution_id", "works.pure_uuid"],
            ondelete="CASCADE",
        ),
        Index("ix_openaire_work_links_fetched", "institution_id", "fetched_at"),
    )


class OpenaireEnriched(Base):
    """OpenAIRE answer for a work DOI the identity match never confirmed
    (harvest/openaire_enrich.py, research_products.batch_get_by_doi).

    Keyed by bare lowercase DOI because unconfirmed works have no
    pure_uuid anchor. The verbatim payload lands in source_records
    (entity 'work', deduped with the org sweep's rows); this row keeps
    just what the works view reads, so the refresh TTL is cheap to
    check. Unmatched DOIs store a miss sentinel (source_pk NULL) so
    they rest for ttl_days instead of being re-queried on every run."""

    __tablename__ = "openaire_enriched"

    doi: Mapped[str] = mapped_column(Text, primary_key=True)
    source_pk: Mapped[str | None] = mapped_column(Text, nullable=True)
    abstract: Mapped[str | None] = mapped_column(Text, nullable=True)
    license: Mapped[str | None] = mapped_column(Text, nullable=True)
    fetched_at: Mapped[datetime] = _tstamp()
