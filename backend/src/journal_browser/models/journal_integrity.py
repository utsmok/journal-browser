"""Per-journal integrity signals: precomputed retraction rates,
hyperprolific-author shares, and the matches against the two free
watchlists (hijacked journals, DOAJ withdrawals).

The signals are shown per journal, never combined into a score. The
per-journal row is written only by harvest/journal_integrity.py
(jobs/build_journal_integrity.py); the watchlist tables are full-replace
loads of the two free files (websources/hijacked, websources/doaj_changelog),
so serving reads only precomputed data.
"""

from datetime import date, datetime
from typing import Any

from sqlalchemy import CheckConstraint, Date, DateTime, Integer, Text, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base


class JournalIntegrity(Base):
    """One journal's integrity signals, precomputed at build time.

    ``retractions`` keeps the per-year numerators and denominators over
    the journal's works in the local store ({year: {works, flagged,
    confirmed, openalex_only}}) plus the window totals, so the rate per
    10,000 works and its trend render without requerying. Numerator and
    denominator cover the same store rows (openalex_works deduplicated by
    w_id; retractions counted per DOI). ``hyperprolific`` is the share of
    the journal's recent store authors whose OpenAlex profile shows more
    than 25 works in one year. ``hijacked`` / ``doaj_withdrawal`` are the
    watchlist matches (None = no match). ``built_at`` stamps the build;
    a NULL column means the signal was not computable, never "no
    problem".
    """

    __tablename__ = "journal_integrity"

    issn_l: Mapped[str] = mapped_column(Text, primary_key=True)
    retractions: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )
    hyperprolific: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )
    hijacked: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    doaj_withdrawal: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )
    built_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class HijackedJournalEntry(Base):
    """One row of the Retraction Watch Hijacked Journal Checker sheet
    (websources/hijacked): the hijacked clone's title, URL and ISSNs plus
    the original journal it impersonates. Full-replace load; ``load_seq``
    orders rows within one load. ``issn`` holds the first normalized ISSN
    (or None), while ``issns`` and ``original_issns`` retain every
    normalized ISSN extracted from each cell in sheet order.
    """

    __tablename__ = "hijacked_journal_entries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    load_seq: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    url: Mapped[str | None] = mapped_column(Text, nullable=True)
    issn: Mapped[str | None] = mapped_column(Text, nullable=True)
    issns: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, default=list, server_default=text("'{}'::text[]")
    )
    original_title: Mapped[str | None] = mapped_column(Text, nullable=True)
    original_issn: Mapped[str | None] = mapped_column(Text, nullable=True)
    original_issns: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, default=list, server_default=text("'{}'::text[]")
    )

    __table_args__ = (
        CheckConstraint("issn IS NULL OR issn ~ '^\\d{4}-\\d{3}[\\dX]$'", name="ck_hijacked_issn"),
    )


class DoajWithdrawal(Base):
    """One row of the DOAJ change log's withdrawn tab
    (websources/doaj_changelog): a journal removed from DOAJ, when, and
    the published reason. Full-replace load of both the current tab and
    the historical one; ``withdrawn_on`` is the date DOAJ records."""

    __tablename__ = "doaj_withdrawals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    issn: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    withdrawn_on: Mapped[date] = mapped_column(Date, nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
