"""openaire_enriched: OpenAIRE answers for DOIs the identity match missed.

Works without a confirmed openaire work_identity never get a facts row,
even though the Graph can answer per DOI (batch_get_by_doi). The enrich
sweep stores what the works view reads from those answers - abstract and
license - keyed by DOI, and lands the verbatim payload in source_records
where dedupe unifies it with the org sweep's rows.

Revision ID: 0044_openaire_enriched
Revises: 0043_openaire_work_links
Create Date: 2026-12-19
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0044_openaire_enriched"
down_revision: str | None = "0043_openaire_work_links"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "openaire_enriched",
        sa.Column("doi", sa.Text(), nullable=False),
        # The OpenAIRE record id that answered.
        sa.Column("source_pk", sa.Text(), nullable=False),
        sa.Column("abstract", sa.Text(), nullable=True),
        sa.Column("license", sa.Text(), nullable=True),
        sa.Column(
            "fetched_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.PrimaryKeyConstraint("doi"),
    )


def downgrade() -> None:
    op.drop_table("openaire_enriched")
