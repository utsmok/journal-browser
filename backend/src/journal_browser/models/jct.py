"""Journal Checker Tool /calculate cache (services/jct_calculate.py).

One row per (journal, JCT funder id, institution ROR) exactly as the
query was sent: the raw answer JSON plus the parsed overall verdict.
Refreshed by the monthly prefill (jobs/harvest_jct_calculate.py) and
filled on demand by the compliance endpoint for the funders the prefill
does not cover. Never merged into OJB's own verdict (JB-15).
"""

from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, _tstamp


class JctCalculation(Base):
    """Cached raw JCT /calculate answer for one (journal, funder, ror)."""

    __tablename__ = "jct_calculations"

    issn_l: Mapped[str] = mapped_column(
        String(9), ForeignKey("journals.issn_l", ondelete="CASCADE"), primary_key=True
    )
    #: The JCT funder id from journalcheckertool.org/funder-ids/ as sent
    #: (for example netherlandsorganisationforscientificresearchnwo), not
    #: our jisc_funders id: one JCT id answers for every OPF funder that
    #: maps to it (the UKRI councils, Horizon Europe and its ERC).
    jct_funder: Mapped[str] = mapped_column(Text, primary_key=True)
    #: The institution ROR id as sent, bare ("006hf6230"); "" when the
    #: query carried no ror.
    ror: Mapped[str] = mapped_column(Text, primary_key=True, default="")
    #: The verbatim /calculate response, extra fields included.
    raw: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    #: JCT's overall answer, None when JCT itself returned null.
    compliant: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    #: The three-state verdict the UI shows: compliant | non-compliant |
    #: cannot tell (null overall means no route confirmed compliance).
    verdict: Mapped[str] = mapped_column(Text, nullable=False)
    fetched_at: Mapped[datetime] = _tstamp()

    __table_args__ = (
        CheckConstraint(
            "verdict IN ('compliant', 'non-compliant', 'cannot tell')",
            name="ck_jct_calc_verdict",
        ),
    )
