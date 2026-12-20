"""journals.issn_portal_checked_at: fusion stamp for ISSN Portal answers (JB-12).

Revision ID: 0049_issn_portal_checked_at
Revises: 0048_funder_compliance_answers
Create Date: 2026-12-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0049_issn_portal_checked_at"
down_revision: str | None = "0048_funder_compliance_answers"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "journals",
        sa.Column(
            "issn_portal_checked_at",
            postgresql.TIMESTAMP(timezone=True),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_column("journals", "issn_portal_checked_at")
