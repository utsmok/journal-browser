"""Opindx (OJF) dataset rows: one journal's citation-impact scores per year."""

from datetime import datetime

from sqlalchemy import (
    Boolean,
    Float,
    Index,
    Integer,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, _tstamp


class OpindxJournal(Base):
    """One row of the Opindx OJF scores CSV for one citation year
    (harvest/opindx.py, Zenodo concept 23599869, CC-BY-4.0).

    Keyed by (score_year, canonical_journal_key), the dataset's reviewed
    identity: a valid ISSN-L, or "oa:" plus the OpenAlex source URL when
    no linking ISSN exists. The identity columns the discrepancy pass
    and journal pages read (title, publisher, ISSNs, OA flag) stay next
    to the scores so the pass needs no second lookup; the raw per-field
    citation counters stay in the landing CSV."""

    __tablename__ = "opindx_journals"

    score_year: Mapped[int] = mapped_column(Integer, primary_key=True)
    canonical_journal_key: Mapped[str] = mapped_column(Text, primary_key=True)
    openalex_id: Mapped[str | None] = mapped_column(Text, nullable=True, index=True)
    issn_l: Mapped[str | None] = mapped_column(Text, nullable=True, index=True)
    issns: Mapped[str | None] = mapped_column(Text, nullable=True)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    publisher: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_open_access: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    # Matched to an approved Norwegian Register entry this year.
    in_n: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    norwegian_level: Mapped[str | None] = mapped_column(Text, nullable=True)
    ojf_raw: Mapped[float | None] = mapped_column(Float, nullable=True)
    ojf_filtered: Mapped[float | None] = mapped_column(Float, nullable=True)
    # defined / no_raw_citable_items / ref_denominator_collapse
    ojf_status_filtered: Mapped[str | None] = mapped_column(Text, nullable=True)
    # freeze_eligible / provisional
    maturity_status: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Dataset provenance: the snapshot run ("data-2026-09-v5") and its
    # pinned OpenAlex snapshot date.
    dataset_run: Mapped[str | None] = mapped_column(Text, nullable=True)
    openalex_snapshot: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = _tstamp()

    __table_args__ = (Index("ix_opindx_journals_year_issnl", "score_year", "issn_l"),)
