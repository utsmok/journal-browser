"""Channel-level columns (JUFO, HK-dir) and the FundRef -> ROR funder map.

journals gains the national publication-level registers keyed on issn_l:
jufo_id + jufo_level/level_year (Finnish Publication Forum, 0 to 3) and
hkdir_id + hkdir_level/level_year (the Norwegian register, 0/1/2/X).
funder_ror_map indexes the FundRef external ids of the ROR data dump so
funder identity resolves through ROR first (Crossref is replacing Funder
Registry ids with ROR ids); harvest/funder_ror_map.py writes it and
backfills the ror columns of jisc_funders/openalex_funders from it.

Revision ID: 0033_channel_levels_funder_ror
Revises: 0032_ai_policy
Create Date: 2026-12-12
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0033_channel_levels_funder_ror"
down_revision: str | None = "0032_ai_policy"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("journals", sa.Column("jufo_id", sa.Text(), nullable=True))
    op.add_column("journals", sa.Column("jufo_level", sa.Integer(), nullable=True))
    op.add_column("journals", sa.Column("jufo_level_year", sa.Integer(), nullable=True))
    op.add_column("journals", sa.Column("hkdir_id", sa.Text(), nullable=True))
    op.add_column("journals", sa.Column("hkdir_level", sa.String(length=3), nullable=True))
    op.add_column("journals", sa.Column("hkdir_level_year", sa.Integer(), nullable=True))
    op.create_table(
        "funder_ror_map",
        sa.Column("fundref", sa.Text(), nullable=False),
        sa.Column("ror", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("fundref"),
    )


def downgrade() -> None:
    op.drop_table("funder_ror_map")
    op.drop_column("journals", "hkdir_level_year")
    op.drop_column("journals", "hkdir_level")
    op.drop_column("journals", "hkdir_id")
    op.drop_column("journals", "jufo_level_year")
    op.drop_column("journals", "jufo_level")
    op.drop_column("journals", "jufo_id")
