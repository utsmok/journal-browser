"""Per-journal archive holdings: the journal_archives table.

One row per (issn_l, archive, source) — Portico holdings, the stored DOAJ
persistence values, and the Crossref work `archive` names, rebuilt
wholesale by harvest/preservation.py (jobs/harvest_preservation.py). No
backfill here, the first job run fills the table.

Revision ID: 0030_journal_archives
Revises: 0029_venue_fusion
Create Date: 2026-12-12
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0030_journal_archives"
down_revision: str | None = "0029_venue_fusion"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "journal_archives",
        sa.Column("issn_l", sa.String(length=9), nullable=False),
        sa.Column("archive", sa.Text(), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("status", sa.Text(), nullable=True),
        sa.Column("years_text", sa.Text(), nullable=True),
        sa.Column("first_year", sa.Integer(), nullable=True),
        sa.Column("last_year", sa.Integer(), nullable=True),
        sa.Column("source_url", sa.Text(), nullable=True),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("issn_l", "archive", "source"),
        sa.ForeignKeyConstraint(
            ["issn_l"],
            ["journals.issn_l"],
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "source IN ('portico', 'doaj', 'crossref')",
            name="ck_journal_archives_source",
        ),
    )


def downgrade() -> None:
    op.drop_table("journal_archives")
