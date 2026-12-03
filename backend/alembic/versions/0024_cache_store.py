"""The persistent second level of the in-process caches: one serialized
entry per (store, key) in cache_store, written by services/cache.py after
a cache miss is built and read back after a restart.

Revision ID: 0024_cache_store
Revises: 0023_collab_author_works_index
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0024_cache_store"
down_revision: str | None = "0023_collab_author_works_index"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "cache_store",
        sa.Column("store", sa.Text(), nullable=False),
        sa.Column("key_hash", sa.String(length=40), nullable=False),
        sa.Column("key_text", sa.Text(), nullable=False),
        sa.Column("build", sa.String(length=12), nullable=False),
        sa.Column("fmt", sa.Text(), nullable=False),
        sa.Column("payload", sa.LargeBinary(), nullable=False),
        sa.Column("nbytes", sa.Integer(), nullable=False),
        sa.Column(
            "stored_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("store", "key_hash"),
        prefixes=["UNLOGGED"],
    )
    # The prune deletes by age and by build; the byte cap walks stored_at.
    op.create_index("ix_cache_store_stored_at", "cache_store", ["stored_at"])


def downgrade() -> None:
    op.drop_index("ix_cache_store_stored_at", table_name="cache_store")
    op.drop_table("cache_store")
