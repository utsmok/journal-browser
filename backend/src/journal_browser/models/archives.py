"""Per-journal digital-preservation archive holdings (harvest/preservation.py).

One row per (issn_l, archive, source): what archive holds the journal's
content, said by which source. Rebuilt wholesale by
jobs/harvest_preservation.py from Portico's holdings workbook, the stored
DOAJ persistence values and the Crossref work payloads in source_records;
a journal none of the three lists is the `no_known_archive` case the
journal detail endpoint reports.
"""

from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, _tstamp

#: The sources the rebuild fills; the CheckConstraint pins them so a new
#: source is a deliberate schema change.
ARCHIVE_SOURCES = ("portico", "doaj", "crossref")


class JournalArchive(Base):
    """One (journal, archive, source) holdings statement."""

    __tablename__ = "journal_archives"
    __table_args__ = (
        CheckConstraint(
            "source IN ('portico', 'doaj', 'crossref')",
            name="ck_journal_archives_source",
        ),
    )

    issn_l: Mapped[str] = mapped_column(
        String(9), ForeignKey("journals.issn_l", ondelete="CASCADE"), primary_key=True
    )
    # The archive's display name ("CLOCKSS", "Portico", "PKP PN", a
    # national library); free text because the sources do not share an
    # identifier vocabulary.
    archive: Mapped[str] = mapped_column(Text, primary_key=True)
    source: Mapped[str] = mapped_column(String(16), primary_key=True)
    # The source's own status word when it has one (Portico: "preserved" /
    # "queued"); DOAJ and Crossref state membership without a status.
    status: Mapped[str | None] = mapped_column(Text, nullable=True)
    # The source's own years wording, kept verbatim where it exists
    # (Portico's Years cell).
    years_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Parsed coverage span when the source states one: Portico's Years
    # cell, or the issued-year span of the Crossref works that name the
    # archive. None where the source says nothing parseable.
    first_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Where the statement can be checked (the Portico holdings file, the
    # DOAJ journal record); NULL when no stable page exists.
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = _tstamp()
