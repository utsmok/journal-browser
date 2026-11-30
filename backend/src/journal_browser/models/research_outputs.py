"""Datasets and software around the institution's research.

`research_outputs` is a shared canon keyed on the bare lowercase DOI of a
dataset or software record, whatever source landed it first (DataCite and
Zenodo records whose creators carry an author's ORCID, or a Scholexplorer
link that names the record as the target of an institutional work). The
two edge tables are institution-scoped: `research_output_authors` links an
output to local authors through the exact creator ORCID, and
`work_research_links` links an institutional work to an output through the
relationship Scholexplorer reports. Edges derive from the stored payloads
(harvest.research_outputs) and survive re-harvests only while the evidence
does.

Provenance rule: every value the frontend shows comes from one row's
`source` column, so the author page can attach a SourceNote per record.
"""

from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    SmallInteger,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, _tstamp

#: How an output row landed. A row keeps the source that first created it;
#: a richer later source never overwrites it.
OUTPUT_SOURCES = ("datacite", "zenodo", "scholix")

#: Coarse kind shown in the UI. Everything that is not a dataset or
#: software record lands as "other" so the row is not lost.
OUTPUT_TYPES = ("dataset", "software", "other")


class ResearchOutput(Base):
    """One dataset or software record, keyed on its bare lowercase DOI."""

    __tablename__ = "research_outputs"

    doi: Mapped[str] = mapped_column(Text, primary_key=True)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    item_type: Mapped[str] = mapped_column(Text, nullable=False, server_default="other")
    title: Mapped[str] = mapped_column(Text, nullable=False)
    publisher: Mapped[str | None] = mapped_column(Text, nullable=True)
    publication_year: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    landing_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Creators the harvest saw, as [{"name", "orcid"}]; the author edges
    # below carry the part the frontend needs (the matched local authors).
    creators: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    harvested_at: Mapped[datetime] = _tstamp()

    __table_args__ = (
        CheckConstraint(
            "source IN ('datacite', 'zenodo', 'scholix')",
            name="ck_research_outputs_source",
        ),
        CheckConstraint(
            "item_type IN ('dataset', 'software', 'other')",
            name="ck_research_outputs_item_type",
        ),
    )


class ResearchOutputAuthor(Base):
    """One author of one output, matched by the exact creator ORCID.

    The join is exact (no fuzzy matching): a row exists only when a
    creator's ORCID nameIdentifier equals an `authors.orcid` value of the
    same institution.
    """

    __tablename__ = "research_output_authors"

    institution_id: Mapped[int] = mapped_column(
        ForeignKey("institutions.id", ondelete="CASCADE"), primary_key=True
    )
    output_doi: Mapped[str] = mapped_column(
        ForeignKey("research_outputs.doi", ondelete="CASCADE"), primary_key=True
    )
    author_pure_uuid: Mapped[str] = mapped_column(Text, primary_key=True)
    orcid: Mapped[str] = mapped_column(Text, nullable=False)

    __table_args__ = (
        ForeignKeyConstraint(
            ["institution_id", "author_pure_uuid"],
            ["authors.institution_id", "authors.pure_uuid"],
            ondelete="CASCADE",
        ),
        Index(
            "ix_research_output_authors_author",
            "institution_id",
            "author_pure_uuid",
        ),
    )


class WorkResearchLink(Base):
    """One Scholexplorer relationship from an institutional work to an output.

    `relation` keeps the Scholix relationship name verbatim ("IsSupplementTo",
    "References", ...); several relations between the same pair each get a
    row.
    """

    __tablename__ = "work_research_links"

    institution_id: Mapped[int] = mapped_column(
        ForeignKey("institutions.id", ondelete="CASCADE"), primary_key=True
    )
    work_pure_uuid: Mapped[str] = mapped_column(Text, primary_key=True)
    output_doi: Mapped[str] = mapped_column(
        ForeignKey("research_outputs.doi", ondelete="CASCADE"), primary_key=True
    )
    relation: Mapped[str] = mapped_column(Text, primary_key=True)

    __table_args__ = (
        ForeignKeyConstraint(
            ["institution_id", "work_pure_uuid"],
            ["works.institution_id", "works.pure_uuid"],
            ondelete="CASCADE",
        ),
        Index("ix_work_research_links_output", "output_doi"),
    )
