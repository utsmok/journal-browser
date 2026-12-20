"""homepage_checks: link checks of journal homepages in a disagreement.

Revision ID: 0052_homepage_checks
Revises: 0051_jisc_repositories_re3data
Create Date: 2026-12-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0052_homepage_checks"
down_revision: str | None = "0051_jisc_repositories_re3data"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "homepage_checks",
        sa.Column("url", sa.Text(), primary_key=True),
        sa.Column("status", sa.Integer(), nullable=True),
        sa.Column("final_url", sa.Text(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("checked_at", sa.TIMESTAMP(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("homepage_checks")
