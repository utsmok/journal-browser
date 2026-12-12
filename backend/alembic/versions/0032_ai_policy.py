"""AI-policy table: parsed AI-training / TDM policy per platform host.

ai_policies holds one probe result per registrable host
(websources/aipolicy + harvest/ai_policies, jobs/probe_ai_policies.py);
publishers.platform_host carries the derived platform host so the
publisher page and the journal fallback need no re-derivation at serve
time. No backfill: the first weekly run fills both.

Revision ID: 0032_ai_policy
Revises: 0031_journal_integrity
Create Date: 2026-12-12
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0032_ai_policy"
down_revision: str | None = "0031_journal_integrity"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "ai_policies",
        sa.Column("host", sa.Text(), nullable=False),
        sa.Column("gptbot", sa.String(length=8), nullable=True),
        sa.Column("ccbot", sa.String(length=8), nullable=True),
        sa.Column("google_extended", sa.String(length=8), nullable=True),
        sa.Column("claudebot", sa.String(length=8), nullable=True),
        sa.Column("star", sa.String(length=8), nullable=True),
        sa.Column("content_usage", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("rsl_license_url", sa.Text(), nullable=True),
        sa.Column("tdm_reservation", sa.String(length=8), nullable=True),
        sa.Column("tdm_policy_url", sa.Text(), nullable=True),
        sa.Column("tdm_source", sa.String(length=8), nullable=True),
        sa.Column("ai_txt_present", sa.Boolean(), nullable=True),
        sa.Column("ai_txt_summary", sa.Text(), nullable=True),
        sa.Column("http_statuses", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column(
            "fetched_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "gptbot IN ('allow', 'disallow') AND ccbot IN ('allow', 'disallow') "
            "AND google_extended IN ('allow', 'disallow') "
            "AND claudebot IN ('allow', 'disallow') AND star IN ('allow', 'disallow')",
            name="ck_ai_policies_verdicts",
        ),
        sa.CheckConstraint(
            "tdm_reservation IN ('reserved', 'open')",
            name="ck_ai_policies_tdm_reservation",
        ),
        sa.CheckConstraint(
            "tdm_source IN ('json', 'headers', 'meta')",
            name="ck_ai_policies_tdm_source",
        ),
        sa.PrimaryKeyConstraint("host"),
    )
    op.add_column("publishers", sa.Column("platform_host", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("publishers", "platform_host")
    op.drop_table("ai_policies")
