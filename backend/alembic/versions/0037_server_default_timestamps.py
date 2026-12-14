"""Server defaults for two NOT NULL timestamps.

Migration 0033 created funder_ror_map.updated_at without the now()
default its model declares (models/base.py, _tstamp), and
openalex_publishers.fetched_at has the same gap. Tests build the schema
from the models (Base.metadata.create_all), so only a migrated database
lacked the defaults, and the first live funder-ror-map stage failed on
it (NotNullViolationError: null value in column "updated_at").

Revision ID: 0037_server_default_timestamps
Revises: 0036_journal_host_types
Create Date: 2026-12-14
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0037_server_default_timestamps"
down_revision: str | None = "0036_journal_host_types"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

COLUMNS = (("funder_ror_map", "updated_at"), ("openalex_publishers", "fetched_at"))


def upgrade() -> None:
    for table, column in COLUMNS:
        op.alter_column(
            table,
            column,
            existing_type=sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            existing_nullable=False,
        )


def downgrade() -> None:
    for table, column in COLUMNS:
        op.alter_column(
            table,
            column,
            existing_type=sa.DateTime(timezone=True),
            server_default=None,
            existing_nullable=False,
        )
