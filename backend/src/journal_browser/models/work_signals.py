"""Per-DOI work-signal stores: citation counts, retraction checks, free
full text, and the copy-citation cache.

The upstream sources answer per DOI, so every table is keyed by the
normalized DOI (works may repeat one DOI across institutions). Each
harvest stores its raw answers in source_records and derives its table;
the ``checked_at`` stamps let the sweeps skip fresh rows (the
``works.funders_checked_at`` convention). Serving joins by DOI: the
journal works list (services.detail_enrichment), the CSV exports
(services.exports), and the author page's canon works.
"""

from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Integer,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base


class WorkCitationCount(Base):
    """Citation count of one DOI, for works the OpenAlex store misses.

    OpenCitations COCI derives its counts from Crossref references, so
    the numbers run below OpenAlex's; serving shows them only on rows
    with no store row and labels them OpenCitations (never blended).
    """

    __tablename__ = "work_citation_counts"

    doi: Mapped[str] = mapped_column(Text, primary_key=True)
    citation_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    source: Mapped[str] = mapped_column(Text, nullable=False, server_default="opencitations")
    checked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        CheckConstraint(
            "source = 'opencitations'",
            name="ck_work_citation_counts_source",
        ),
    )


class WorkRetraction(Base):
    """Crossref's answer for one OpenAlex-flagged retracted work.

    ``openalex_is_retracted`` mirrors the store flag the sweep selected
    on; ``crossref_is_retracted`` is Crossref's verdict (None = Crossref
    answered no record). ``notice_doi`` is the DOI of the first
    retraction notice (Crossmark entries win over Retraction Watch);
    the raw work payload keeps every notice. ``agreement`` says how the
    two sources compare: confirmed (both flag it), openalex_only
    (Crossref shows no retraction), crossref_missing (no Crossref
    record at all).
    """

    __tablename__ = "work_retractions"

    doi: Mapped[str] = mapped_column(Text, primary_key=True)
    openalex_is_retracted: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false"
    )
    crossref_is_retracted: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    notice_doi: Mapped[str | None] = mapped_column(Text, nullable=True)
    agreement: Mapped[str] = mapped_column(Text, nullable=False)
    checked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        CheckConstraint(
            "agreement IN ('confirmed', 'openalex_only', 'crossref_missing')",
            name="ck_work_retractions_agreement",
        ),
    )


class WorkFullText(Base):
    """Europe PMC's answer for one DOI: where its free copy lives.

    ``in_epmc`` is the source's own inEPMC flag (Europe PMC holds the
    full text); ``pmcid`` and ``pmid`` name it. ``is_open_access`` is
    the source's isOpenAccess flag when given. The corpus is
    PubMed/MEDLINE, so non-biomedical works get a row with in_epmc
    false once checked, which keeps them out of the weekly sweep until
    the TTL expires.
    """

    __tablename__ = "work_fulltext_links"

    doi: Mapped[str] = mapped_column(Text, primary_key=True)
    pmid: Mapped[str | None] = mapped_column(Text, nullable=True)
    pmcid: Mapped[str | None] = mapped_column(Text, nullable=True)
    in_epmc: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    is_open_access: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    checked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class WorkCitationFormat(Base):
    """One rendered citation of one DOI (copy-citation endpoint cache).

    ``csl`` keeps the raw CSL JSON doi.org negotiated, so a new style
    never re-fetches; ``citation`` is the rendered text. Rows older than
    the serving TTL re-fetch on the next request.
    """

    __tablename__ = "work_citation_cache"

    doi: Mapped[str] = mapped_column(Text, primary_key=True)
    style: Mapped[str] = mapped_column(Text, primary_key=True)
    citation: Mapped[str] = mapped_column(Text, nullable=False)
    csl: Mapped[Any] = mapped_column(JSONB, nullable=False)
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        CheckConstraint(
            "style IN ('apa', 'bibtex')",
            name="ck_work_citation_cache_style",
        ),
    )
