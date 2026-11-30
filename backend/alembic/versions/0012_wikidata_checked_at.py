"""journals.wikidata_checked_at: the stamp that lets the Wikidata gap fill
move through the journal list across runs.

Revision ID: 0012_wikidata_checked_at
Revises: 0011_merge_bibliofabric_sources
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0012_wikidata_checked_at"
down_revision: str | None = "0011_merge_bibliofabric_sources"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Nullable without a default: Postgres adds the column without
    # rewriting the journals table.
    op.add_column(
        "journals",
        sa.Column("wikidata_checked_at", postgresql.TIMESTAMP(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("journals", "wikidata_checked_at")
