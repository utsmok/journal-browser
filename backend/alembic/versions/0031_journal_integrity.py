"""Journal integrity signals: per-journal precomputed signals plus the
two free watchlists they match (hijacked journals, DOAJ withdrawals), and
the DOAJ Principles-of-Transparency fields on journals.

journal_integrity is written only by harvest/journal_integrity.py
(jobs/build_journal_integrity.py); hijacked_journal_entries and
doaj_withdrawals are full-replace loads of the two downloadable files
(websources/hijacked, websources/doaj_changelog). The signals are shown
per journal with their source; they are never combined into a score.

Revision ID: 0031_journal_integrity
Revises: 0030_journal_archives
Create Date: 2026-12-12
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0031_journal_integrity"
down_revision: str | None = "0030_journal_archives"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("journals", sa.Column("doaj_principles", postgresql.JSONB(), nullable=True))
    op.create_table(
        "journal_integrity",
        sa.Column("issn_l", sa.Text(), nullable=False),
        sa.Column("retractions", postgresql.JSONB(), nullable=True),
        sa.Column("hyperprolific", postgresql.JSONB(), nullable=True),
        sa.Column("hijacked", postgresql.JSONB(), nullable=True),
        sa.Column("doaj_withdrawal", postgresql.JSONB(), nullable=True),
        sa.Column(
            "built_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("issn_l"),
    )
    op.create_table(
        "hijacked_journal_entries",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("load_seq", sa.Integer(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("url", sa.Text(), nullable=True),
        sa.Column("issn", sa.Text(), nullable=True),
        sa.Column("original_title", sa.Text(), nullable=True),
        sa.Column("original_issn", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(
            "issn IS NULL OR issn ~ '^\\d{4}-\\d{3}[\\dX]$'", name="ck_hijacked_issn"
        ),
    )
    op.create_table(
        "doaj_withdrawals",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("issn", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("withdrawn_on", sa.Date(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    op.drop_table("doaj_withdrawals")
    op.drop_table("hijacked_journal_entries")
    op.drop_table("journal_integrity")
    op.drop_column("journals", "doaj_principles")
