"""openaire_work_facts: stamp the links sweep per work.

The links sweep chose works without a fresh openaire_work_links row, so a
work with no relations was fetched again on every run. The stamp on the
facts row records every fetch, with or without relations.

Revision ID: 0046_openaire_links_fetched
Revises: 0045_opindx_journals
Create Date: 2026-12-19
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0046_openaire_links_fetched"
down_revision: str | None = "0045_opindx_journals"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "openaire_work_facts",
        sa.Column("links_fetched_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("openaire_work_facts", "links_fetched_at")
