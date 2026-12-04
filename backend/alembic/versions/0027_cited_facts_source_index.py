"""cited_reference_facts: institution + source index for focus-scoped
co-citation queries.

The focus queries (one cited source's facts, its co-citation pair join)
filter by (institution_id, source_id); the year-leading indexes of 0026
cannot serve them, so on live-sized data each focus view paid two parallel
seq scans (~570 ms). This index turns them into index-only seeks.

Created CONCURRENTLY like 0022, because live applies migrations while the
stack is up.

Revision ID: 0027_cited_facts_source_index
Revises: 0026_read_deals
Create Date: 2026-12-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op

revision: str = "0027_cited_facts_source_index"
down_revision: str | None = "0026_read_deals"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INDEX_SQL = (
    "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_cited_facts_inst_source "
    "ON cited_reference_facts (institution_id, source_id, pure_uuid) "
    "WHERE NOT is_retracted AND NOT is_paratext AND source_id IS NOT NULL"
)


def _drop() -> None:
    op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_cited_facts_inst_source")


def upgrade() -> None:
    if context.is_offline_mode():
        op.execute(INDEX_SQL.replace("CONCURRENTLY ", ""))
    else:
        with op.get_context().autocommit_block():
            # A failed previous attempt (concurrent harvest, cancelled
            # deploy) leaves an invalid index that IF NOT EXISTS would
            # keep for good.
            invalid = op.get_bind().scalar(
                sa.text(
                    "SELECT NOT i.indisvalid FROM pg_index i"
                    " JOIN pg_class c ON c.oid = i.indexrelid"
                    " JOIN pg_namespace n ON n.oid = c.relnamespace"
                    " WHERE c.relname = 'ix_cited_facts_inst_source'"
                    " AND n.nspname = current_schema()"
                )
            )
            if invalid:
                _drop()
            op.execute(INDEX_SQL)


def downgrade() -> None:
    if context.is_offline_mode():
        op.drop_index("ix_cited_facts_inst_source", table_name="cited_reference_facts")
    else:
        with op.get_context().autocommit_block():
            _drop()
