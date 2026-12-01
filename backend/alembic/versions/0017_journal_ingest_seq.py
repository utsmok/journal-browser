"""Stamp journal upserts with a sequence so derived steps can follow them.

The OpenAlex journal upserts (sweep, delta, refresh, deal seed) set
journals.ingest_seq from journals_ingest_seq. Each journal-derived step
keeps a watermark (harvest_state local/journal_follow/<step>, stats.seq)
and processes only the rows stamped after it, so the bootstrap can run
those steps beside the sweep instead of after it. Existing rows get a
stamp in issn_l order and every watermark starts at the current maximum,
so a filled database does not reprocess its journals.

embedding_text_hash records the text each embedding was computed from,
so the embeddings step skips journals whose text did not change.

harvest_state gains the 'paused' status: a credit-priced harvest that
stopped at the OpenAlex budget reserve and resumes after the reset.

Revision ID: 0017_journal_ingest_seq
Revises: 0016_pure_canon_split
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0017_journal_ingest_seq"
down_revision: str | None = "0016_pure_canon_split"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen copy of the follower step names at this revision.
FOLLOWERS = ("scimagojr", "flags", "doaj", "ltwa-abbrevs", "embeddings")

STATUSES = "'running', 'completed', 'failed', 'superseded'"


def upgrade() -> None:
    op.execute("CREATE SEQUENCE journals_ingest_seq")
    op.add_column("journals", sa.Column("ingest_seq", sa.BigInteger(), nullable=True))
    op.add_column("journals", sa.Column("embedding_text_hash", sa.Text(), nullable=True))
    op.execute("""
        UPDATE journals AS j SET ingest_seq = s.seq
        FROM (
            SELECT issn_l, nextval('journals_ingest_seq') AS seq
            FROM (SELECT issn_l FROM journals ORDER BY issn_l) AS ordered
        ) AS s
        WHERE j.issn_l = s.issn_l
    """)
    op.create_index("ix_journals_ingest_seq", "journals", ["ingest_seq"])
    op.drop_constraint("ck_harvest_state_status", "harvest_state", type_="check")
    op.create_check_constraint(
        "ck_harvest_state_status", "harvest_state", f"status IN ({STATUSES}, 'paused')"
    )
    values = ", ".join(f"('{name}')" for name in FOLLOWERS)
    op.execute(f"""
        INSERT INTO harvest_state (source, entity_type, filter_set, status, stats)
        SELECT 'local', 'journal_follow', step.name, 'completed',
               jsonb_build_object('seq', coalesce((SELECT max(ingest_seq) FROM journals), 0))
        FROM (VALUES {values}) AS step(name)
    """)


def downgrade() -> None:
    op.execute(
        "DELETE FROM harvest_state WHERE source = 'local' "
        "AND entity_type IN ('journal_follow', 'paused')"
    )
    op.execute("UPDATE harvest_state SET status = 'completed' WHERE status = 'paused'")
    op.drop_constraint("ck_harvest_state_status", "harvest_state", type_="check")
    op.create_check_constraint(
        "ck_harvest_state_status", "harvest_state", f"status IN ({STATUSES})"
    )
    op.drop_index("ix_journals_ingest_seq", table_name="journals")
    op.drop_column("journals", "embedding_text_hash")
    op.drop_column("journals", "ingest_seq")
    op.execute("DROP SEQUENCE journals_ingest_seq")
