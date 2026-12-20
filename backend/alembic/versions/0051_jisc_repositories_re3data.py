"""jisc_repositories re3data fact columns (certificates, PID systems, licences).

Revision ID: 0051_jisc_repositories_re3data
Revises: 0050_jct_calculations
Create Date: 2026-12-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0051_jisc_repositories_re3data"
down_revision: str | None = "0050_jct_calculations"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "jisc_repositories",
        sa.Column("re3data_id", sa.Text(), nullable=True),
    )
    op.add_column(
        "jisc_repositories",
        sa.Column(
            "re3data_certificates",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
    )
    op.add_column(
        "jisc_repositories",
        sa.Column(
            "re3data_pid_systems",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
    )
    op.add_column(
        "jisc_repositories",
        sa.Column(
            "re3data_licenses",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_column("jisc_repositories", "re3data_licenses")
    op.drop_column("jisc_repositories", "re3data_pid_systems")
    op.drop_column("jisc_repositories", "re3data_certificates")
    op.drop_column("jisc_repositories", "re3data_id")
