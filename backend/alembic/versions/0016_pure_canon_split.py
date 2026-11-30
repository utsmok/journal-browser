"""Give the pure_canon stats rows their own OA split.

The journal and publisher "Open access over time" charts drew the count
of the institution's own works (institution_works_stats rows with source
pure_canon) with the colours of the OpenAlex institution-filter rows. The
two sources count different populations, so a bar often did not match its
segments. Both now come from one row, so every pure_canon row carries the
split of the works it counts (works.oa_status, NULL counted as closed).
Existing rows are filled here once; write_pure_canon_stats keeps them
current.

Revision ID: 0016_pure_canon_split
Revises: 0015_drop_semantic_search
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from journal_browser.queries import work_type_not_excluded

revision: str = "0016_pure_canon_split"
down_revision: str | None = "0015_drop_semantic_search"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STATUSES = ("gold", "hybrid", "green", "bronze", "diamond", "closed")


def upgrade() -> None:
    # Same population as write_pure_canon_stats, minus the data window:
    # the rows to fill already sit inside it and carry the year.
    not_excluded = work_type_not_excluded(sa.text("w.work_type"))
    type_not_excluded = str(not_excluded.compile(compile_kwargs={"literal_binds": True}))
    counted = ",\n                ".join(
        f"count(*) FILTER (WHERE coalesce(w.oa_status, 'closed') = '{s}') AS oa_{s}"
        for s in STATUSES
    )
    set_columns = ",\n           ".join(f"oa_{s} = c.oa_{s}" for s in STATUSES)
    op.execute(f"""
        UPDATE institution_works_stats AS s
        SET {set_columns}
        FROM (
            SELECT w.institution_id, w.journal_issn_l, w.year,
                   {counted}
            FROM works AS w
            WHERE w.retired_at IS NULL
              AND w.journal_issn_l IS NOT NULL
              AND {type_not_excluded}
            GROUP BY w.institution_id, w.journal_issn_l, w.year
        ) AS c
        WHERE s.source = 'pure_canon'
          AND s.institution_id = c.institution_id
          AND s.issn_l = c.journal_issn_l
          AND s.year = c.year
    """)


def downgrade() -> None:
    # The split is only read by code from this revision on; the rows go
    # back to counts without colours.
    op.execute(
        "UPDATE institution_works_stats SET oa_gold = 0, oa_hybrid = 0, oa_green = 0, "
        "oa_bronze = 0, oa_diamond = 0, oa_closed = 0 WHERE source = 'pure_canon'"
    )
