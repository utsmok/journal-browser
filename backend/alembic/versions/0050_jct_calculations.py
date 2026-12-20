"""jct_calculations: cached raw JCT /calculate answers (JB-15 part 2).

One row per (journal, JCT funder id, institution ROR) as the query was
sent, with the raw answer JSON, JCT's overall boolean and the mapped
three-state verdict. Prefilled monthly for NWO and Horizon Europe,
filled on demand for the other mapped funders.

Revision ID: 0050_jct_calculations
Revises: 0049_issn_portal_checked_at
Create Date: 2026-12-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0050_jct_calculations"
down_revision: str | None = "0049_issn_portal_checked_at"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "jct_calculations",
        sa.Column("issn_l", sa.String(length=9), nullable=False),
        sa.Column("jct_funder", sa.Text(), nullable=False),
        sa.Column("ror", sa.Text(), nullable=False),
        sa.Column(
            "raw",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("compliant", sa.Boolean(), nullable=True),
        sa.Column("verdict", sa.Text(), nullable=False),
        sa.Column(
            "fetched_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "verdict IN ('compliant', 'non-compliant', 'cannot tell')",
            name="ck_jct_calc_verdict",
        ),
        sa.ForeignKeyConstraint(["issn_l"], ["journals.issn_l"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("issn_l", "jct_funder", "ror"),
    )


def downgrade() -> None:
    op.drop_table("jct_calculations")
