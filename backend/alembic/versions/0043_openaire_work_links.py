"""openaire_work_links: relations of the institution's confirmed works.

The Graph /research-products/links route answers, per DOI, the records
the work links to (a project that funded it, a dataset, the alternative
versions). One row per (work, relation, target identifier) lets the work
view count and show those links; rows refresh on a 90-day TTL.

Revision ID: 0043_openaire_work_links
Revises: 0042_openaire_facts_abstract
Create Date: 2026-12-19
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0043_openaire_work_links"
down_revision: str | None = "0042_openaire_facts_abstract"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "openaire_work_links",
        sa.Column("institution_id", sa.Integer(), nullable=False),
        sa.Column("pure_uuid", sa.Text(), nullable=False),
        # The OpenAIRE record id that fed this row.
        sa.Column("source_pk", sa.Text(), nullable=False),
        sa.Column("relation", sa.Text(), nullable=False),
        sa.Column("target_pid", sa.Text(), nullable=False),
        # Scheme of target_pid ("doi", "pmc", ...), NULL when the graph
        # names none.
        sa.Column("target_pid_scheme", sa.Text(), nullable=True),
        sa.Column("target_type", sa.Text(), nullable=True),
        # "scheme:pid" or bare "pid" — PK element because target_pid alone
        # collides across schemes, and a NULL-able scheme cannot sit in a
        # primary key.
        sa.Column("target_key", sa.Text(), nullable=False),
        sa.Column(
            "fetched_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.ForeignKeyConstraint(
            ["institution_id"],
            ["institutions.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["institution_id", "pure_uuid"],
            ["works.institution_id", "works.pure_uuid"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("institution_id", "pure_uuid", "relation", "target_key"),
    )
    op.create_index(
        "ix_openaire_work_links_fetched",
        "openaire_work_links",
        ["institution_id", "fetched_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_openaire_work_links_fetched", table_name="openaire_work_links")
    op.drop_table("openaire_work_links")
