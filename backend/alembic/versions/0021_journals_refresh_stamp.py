"""Journals carry a last-refreshed stamp (openalex_payload_at): the weekly
refresh-stale slice orders on it. source_records.harvested_at cannot serve
because ingest skips an unchanged payload (same content_hash), leaving
unchanged journals permanently "oldest". The migration backfills the stamp
from the latest stored sources payload per journal, so the first slices
pick up where the corpus actually stands.

Revision ID: 0021_journals_refresh_stamp
Revises: 0020_facts_resolved_w_id
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0021_journals_refresh_stamp"
down_revision: str | None = "0020_facts_resolved_w_id"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "journals",
        sa.Column("openalex_payload_at", postgresql.TIMESTAMP(timezone=True), nullable=True),
    )
    op.execute(
        """
        UPDATE journals j
        SET openalex_payload_at = l.at
        FROM (
            SELECT sr.source_pk, max(sr.harvested_at) AS at
            FROM source_records sr
            WHERE sr.source = 'openalex' AND sr.entity_type = 'sources'
            GROUP BY sr.source_pk
        ) l
        WHERE j.openalex_id = l.source_pk
        """
    )


def downgrade() -> None:
    op.drop_column("journals", "openalex_payload_at")
