"""The collaboration partner detail breaks its joint works down by the
authors' faculty, research group and name. Each lookup joins author_works
on (institution_id, work_pure_uuid); with only the primary key, which
starts with author_pure_uuid, every lookup walked the whole index (28 s
per request on the live database).

The query analysis created this index on the benchmark database by hand
and migration 0022 then missed it, so the benchmark ran with it and the
live database did not.

Revision ID: 0023_collab_author_works_index
Revises: 0022_query_indexes
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op

revision: str = "0023_collab_author_works_index"
down_revision: str | None = "0022_query_indexes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NAME = "collab_author_works_inst_work"


def _create(rest: str) -> None:
    """CREATE INDEX CONCURRENTLY IF NOT EXISTS, after dropping an invalid
    index of that name (same handling as 0022: a failed concurrent build
    leaves one behind)."""
    if not context.is_offline_mode():
        invalid = op.get_bind().scalar(
            sa.text(
                "SELECT NOT i.indisvalid FROM pg_index i"
                " JOIN pg_class c ON c.oid = i.indexrelid"
                " JOIN pg_namespace n ON n.oid = c.relnamespace"
                " WHERE c.relname = :name AND n.nspname = current_schema()"
            ),
            {"name": _NAME},
        )
        if invalid:
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {_NAME}")
    op.execute(f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {_NAME} {rest}")


def upgrade() -> None:
    with op.get_context().autocommit_block():
        _create("ON author_works (institution_id, work_pure_uuid) INCLUDE (author_pure_uuid)")


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {_NAME}")
