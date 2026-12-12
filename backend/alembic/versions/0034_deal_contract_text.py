"""Deal contract text: offline Docling conversion of contract_url PDFs.

contract_text carries the markdown, contract_text_sha256 the hash of the
PDF bytes it was converted from, contract_text_at stamps a successful
conversion (null while the last attempt failed), and contract_text_error
the last failure. jobs/extract_contract_text.py writes them; no backfill
here, the first run fills the table.

Revision ID: 0034_deal_contract_text
Revises: 0033_channel_levels_funder_ror
Create Date: 2026-12-12
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0034_deal_contract_text"
down_revision: str | None = "0033_channel_levels_funder_ror"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("deals", sa.Column("contract_text", sa.Text(), nullable=True))
    op.add_column("deals", sa.Column("contract_text_sha256", sa.String(length=64), nullable=True))
    op.add_column(
        "deals",
        sa.Column("contract_text_at", postgresql.TIMESTAMP(timezone=True), nullable=True),
    )
    op.add_column("deals", sa.Column("contract_text_error", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("deals", "contract_text_error")
    op.drop_column("deals", "contract_text_at")
    op.drop_column("deals", "contract_text_sha256")
    op.drop_column("deals", "contract_text")
