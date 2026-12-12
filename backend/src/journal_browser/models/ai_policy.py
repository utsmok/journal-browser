"""Parsed AI-training and text-mining policy per platform host."""

from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, CheckConstraint, String, Text
from sqlalchemy.dialects.postgresql import JSONB, TIMESTAMP
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base


class AiPolicy(Base):
    """What one publisher-platform host discloses about AI training and
    text and data mining (websources/aipolicy, harvest/ai_policies).

    One row per registrable host. The robots verdicts are the RFC 9309
    answer for the ``/`` path per agent group ("allow"/"disallow"; NULL
    = robots.txt missing or the agent never mentioned). content_usage
    holds the aipref ``Content-Usage`` rules verbatim
    ({"path": ..., "train-ai": "n"}). tdm_reservation is the W3C TDMRep
    answer ("reserved"/"open"), whichever of the well-known JSON, the
    HTTP headers or the meta tags answered first (tdm_source). error
    keeps the last probe's transport failure so the weekly job retries
    the host; NULL plus a stale fetched_at is simply due for a reprobe.
    """

    __tablename__ = "ai_policies"

    host: Mapped[str] = mapped_column(Text, primary_key=True)
    gptbot: Mapped[str | None] = mapped_column(String(8), nullable=True)
    ccbot: Mapped[str | None] = mapped_column(String(8), nullable=True)
    google_extended: Mapped[str | None] = mapped_column(String(8), nullable=True)
    claudebot: Mapped[str | None] = mapped_column(String(8), nullable=True)
    # The "*" fallback group's verdict for "/".
    star: Mapped[str | None] = mapped_column(String(8), nullable=True)
    content_usage: Mapped[list[Any] | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    # RSL "License:" line from robots.txt (an absolute license-file URL).
    rsl_license_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    tdm_reservation: Mapped[str | None] = mapped_column(String(8), nullable=True)
    tdm_policy_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Which carrier answered: "json" (well-known file), "headers"
    # (homepage) or "meta" (homepage HTML).
    tdm_source: Mapped[str | None] = mapped_column(String(8), nullable=True)
    ai_txt_present: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    ai_txt_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Per-document HTTP status; NULL = the fetch failed (see error).
    http_statuses: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    fetched_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default="now()"
    )

    __table_args__ = (
        CheckConstraint(
            "gptbot IN ('allow', 'disallow') AND ccbot IN ('allow', 'disallow') "
            "AND google_extended IN ('allow', 'disallow') "
            "AND claudebot IN ('allow', 'disallow') AND star IN ('allow', 'disallow')",
            name="ck_ai_policies_verdicts",
        ),
        CheckConstraint(
            "tdm_reservation IN ('reserved', 'open')",
            name="ck_ai_policies_tdm_reservation",
        ),
        CheckConstraint(
            "tdm_source IN ('json', 'headers', 'meta')",
            name="ck_ai_policies_tdm_source",
        ),
    )
