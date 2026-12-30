"""Store all extracted ISSNs per hijacked journal entry.

Many rows in the Retraction Watch Hijacked Journal Checker list both print
and electronic ISSNs in one cell (comma- or semicolon-separated). Adding
`issns` and `original_issns` text-array columns preserves every normalized
ISSN from each cell while keeping the single `issn` and `original_issn`
columns populated with the first ISSN for existing callers and
`ck_hijacked_issn`.

Revision ID: 0055_hijacked_journal_issns
Revises: 0054_cited_refs_source
Create Date: 2026-12-30
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0055_hijacked_journal_issns"
down_revision: str | None = "0054_cited_refs_source"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "hijacked_journal_entries",
        sa.Column(
            "issns",
            postgresql.ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::text[]"),
        ),
    )
    op.add_column(
        "hijacked_journal_entries",
        sa.Column(
            "original_issns",
            postgresql.ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::text[]"),
        ),
    )
    op.execute(
        "UPDATE hijacked_journal_entries SET issns = ARRAY[issn] WHERE issn IS NOT NULL"
    )
    op.execute(
        "UPDATE hijacked_journal_entries SET original_issns = ARRAY[original_issn] "
        "WHERE original_issn IS NOT NULL"
    )


def downgrade() -> None:
    op.drop_column("hijacked_journal_entries", "original_issns")
    op.drop_column("hijacked_journal_entries", "issns")
