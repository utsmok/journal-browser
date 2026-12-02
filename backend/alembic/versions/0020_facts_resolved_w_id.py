"""Cited facts carry the merged-work id (resolved_w_id): the unit=cited
counts count distinct works with coalesce(resolved_w_id, cited_w_id).
Facts are rebuilt wholesale by the harvest, so the column starts NULL and
the next projection fills it.

Revision ID: 0020_facts_resolved_w_id
Revises: 0019_cited_works
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0020_facts_resolved_w_id"
down_revision: str | None = "0019_cited_works"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "cited_reference_facts",
        sa.Column("resolved_w_id", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("cited_reference_facts", "resolved_w_id")
