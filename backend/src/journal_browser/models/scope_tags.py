"""Journal scope tags (GLiClass zero-shot classification).

One row per (journal, label) that the model scored at or above the
label's threshold. harvest/journal_scope_tags.py (jobs/tag_journal_scope.py)
writes the rows and needs torch, which lives in the optional `scope-tags`
dependency group — not in the default install or images. The model columns
pin the checkpoint that scored the row; search facets read the table
through services/search (services/search/facets.py, filter-panel.tsx).
"""

from datetime import datetime

from sqlalchemy import CheckConstraint, Float, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, _tstamp


class JournalScopeTag(Base):
    """Zero-shot scope label for one journal, from the pilot's shipped set."""

    __tablename__ = "journal_scope_tags"
    __table_args__ = (
        CheckConstraint("score >= 0 AND score <= 1", name="ck_journal_scope_tags_score_range"),
    )

    issn_l: Mapped[str] = mapped_column(
        String(9),
        ForeignKey("journals.issn_l", ondelete="CASCADE"),
        primary_key=True,
    )
    label: Mapped[str] = mapped_column(Text, primary_key=True)
    # Sigmoid probability from the model, kept so the facet can be
    # re-thresholded without rerunning the model.
    score: Mapped[float] = mapped_column(Float, nullable=False)
    model: Mapped[str] = mapped_column(Text, nullable=False)
    model_revision: Mapped[str] = mapped_column(String(40), nullable=False)
    tagged_at: Mapped[datetime] = _tstamp()
