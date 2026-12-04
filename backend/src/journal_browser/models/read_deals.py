"""Read deals: UT-wide full-text read/subscription access, kept in their
own tables on purpose (docs/plans/cited-works.md, owner decision 2026-12).
A read deal names a platform the library pays for reading access to; it
is independent of the publishing `deals` (a read_publish read deal may
point at the publishing deal that shares its contract). The projection
stamps `cited_reference_facts.read_deal_id` with the current read deal
that covers each cited work, so the /cited dashboard can separate "what
UT can read" from "what UT can publish in".
"""

from datetime import datetime

from sqlalchemy import (
    ARRAY,
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, _tstamp

#: What a read deal grants.
READ_DEAL_KINDS = ("read_only", "read_publish")

#: Where the evidence for the deal came from.
READ_DEAL_EVIDENCE = ("budget_list", "ezproxy", "kbart", "manual")

#: How a rule matches a cited work: issn on journal_issn_l (an ISSN-L),
#: source on source_id (bare OpenAlex id), publisher on any bare id in
#: publisher_lineage, deal_journals on the effective covered journal list
#: of the linked publishing deal.
READ_RULE_TYPES = ("issn", "source", "publisher", "deal_journals")


class ReadDeal(Base):
    __tablename__ = "read_deals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    institution_id: Mapped[int] = mapped_column(
        ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False
    )
    # Stable slug from the seed file; the seed job upserts by it.
    key: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    publisher_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    platform_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    # The publishing deal of a read_publish contract; NULL for read_only.
    deal_id: Mapped[int | None] = mapped_column(
        ForeignKey("deals.id", ondelete="SET NULL"), nullable=True
    )
    start_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # A deal whose end_year is past no longer counts as current access.
    end_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    evidence: Mapped[str] = mapped_column(Text, nullable=False)
    evidence_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = _tstamp()

    __table_args__ = (
        UniqueConstraint("institution_id", "key", name="uq_read_deals_inst_key"),
        CheckConstraint(
            "kind IN ('read_only', 'read_publish')",
            name="ck_read_deals_kind",
        ),
        CheckConstraint(
            "evidence IN ('budget_list', 'ezproxy', 'kbart', 'manual')",
            name="ck_read_deals_evidence",
        ),
    )


class ReadDealRule(Base):
    """One match rule of a read deal. `value` is the bare ISSN-L / source
    id / publisher id (NULL for deal_journals); `source_types` narrows the
    cited work's source_type (NULL = any); `from_year`/`to_year` bound the
    CITED work's publication_year, and a bounded rule never matches a
    cited work without a publication year."""

    __tablename__ = "read_deal_rules"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    read_deal_id: Mapped[int] = mapped_column(
        ForeignKey("read_deals.id", ondelete="CASCADE"), nullable=False
    )
    rule_type: Mapped[str] = mapped_column(Text, nullable=False)
    value: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_types: Mapped[list[str] | None] = mapped_column(ARRAY(Text), nullable=True)
    from_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    to_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        CheckConstraint(
            "rule_type IN ('issn', 'source', 'publisher', 'deal_journals')",
            name="ck_read_deal_rules_type",
        ),
        CheckConstraint(
            "value IS NOT NULL OR rule_type = 'deal_journals'",
            name="ck_read_deal_rules_value",
        ),
        Index("ix_read_deal_rules_deal", "read_deal_id"),
    )
