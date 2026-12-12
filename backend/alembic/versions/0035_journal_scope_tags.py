"""Journal scope tags: zero-shot scope labels per journal.

journal_scope_tags holds one row per (journal, label) that
harvest/journal_scope_tags.py (jobs/tag_journal_scope.py) scored at or
above the label's threshold. Rows are model output, not editorial data:
score keeps the sigmoid probability, model/model_revision pin the
checkpoint, and services/search serves the table as search facets. The
job needs torch (optional `scope-tags` dependency group), so no backfill
runs here; the first job run fills the table.

Revision ID: 0035_journal_scope_tags
Revises: 0034_deal_contract_text
Create Date: 2026-12-12
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0035_journal_scope_tags"
down_revision: str | None = "0034_deal_contract_text"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "journal_scope_tags",
        sa.Column("issn_l", sa.String(length=9), nullable=False),
        sa.Column("label", sa.Text(), nullable=False),
        sa.Column("score", sa.Float(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("model_revision", sa.String(length=40), nullable=False),
        sa.Column(
            "tagged_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.CheckConstraint("score >= 0 AND score <= 1", name="ck_journal_scope_tags_score_range"),
        sa.ForeignKeyConstraint(["issn_l"], ["journals.issn_l"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("issn_l", "label"),
    )
    op.create_index(
        "ix_journal_scope_tags_label",
        "journal_scope_tags",
        ["label", "issn_l"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_journal_scope_tags_label", table_name="journal_scope_tags")
    op.drop_table("journal_scope_tags")
