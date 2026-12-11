"""Venue fusion columns: bibliocanon's fused venue facts on journals.

fused_has_apc carries the DOAJ charge declaration through bibliocanon's
authority rules (an OpenAlex list price no longer overrides a DOAJ
no-fee answer), fused_oa_model is the library's diamond/gold/open model,
and fused_provenance keeps the per-field source values for the OA-model
fields. harvest/venue_fusion.py (jobs/fuse_venues.py) writes them; no
backfill here, the first job run fills the table.

Revision ID: 0029_venue_fusion
Revises: 0028_cited_kind_and_work_units
Create Date: 2026-12-11
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0029_venue_fusion"
down_revision: str | None = "0028_cited_kind_and_work_units"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("journals", sa.Column("fused_has_apc", sa.Boolean(), nullable=True))
    op.add_column("journals", sa.Column("fused_oa_model", sa.String(length=8), nullable=True))
    op.add_column(
        "journals",
        sa.Column("fused_provenance", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "journals",
        sa.Column("fused_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("journals", "fused_at")
    op.drop_column("journals", "fused_provenance")
    op.drop_column("journals", "fused_oa_model")
    op.drop_column("journals", "fused_has_apc")
