"""Read deals: read_deals + read_deal_rules tables and a read_deal_id
column on cited_reference_facts / cited_reference_rollup.

Revision ID: 0026_read_deals
Revises: 0025_cited_reference_rollup
Create Date: 2026-12-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0026_read_deals"
down_revision: str | None = "0025_cited_reference_rollup"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "read_deals",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("institution_id", sa.Integer(), nullable=False),
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("publisher_name", sa.Text(), nullable=True),
        sa.Column("platform_url", sa.Text(), nullable=True),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("deal_id", sa.Integer(), nullable=True),
        sa.Column("start_year", sa.Integer(), nullable=True),
        sa.Column("end_year", sa.Integer(), nullable=True),
        sa.Column("evidence", sa.Text(), nullable=False),
        sa.Column("evidence_note", sa.Text(), nullable=True),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "kind IN ('read_only', 'read_publish')",
            name="ck_read_deals_kind",
        ),
        sa.CheckConstraint(
            "evidence IN ('budget_list', 'ezproxy', 'kbart', 'manual')",
            name="ck_read_deals_evidence",
        ),
        sa.ForeignKeyConstraint(["deal_id"], ["deals.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["institution_id"], ["institutions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("institution_id", "key", name="uq_read_deals_inst_key"),
    )
    op.create_table(
        "read_deal_rules",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("read_deal_id", sa.Integer(), nullable=False),
        sa.Column("rule_type", sa.Text(), nullable=False),
        sa.Column("value", sa.Text(), nullable=True),
        sa.Column("source_types", sa.ARRAY(sa.Text()), nullable=True),
        sa.Column("from_year", sa.Integer(), nullable=True),
        sa.Column("to_year", sa.Integer(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "rule_type IN ('issn', 'source', 'publisher', 'deal_journals')",
            name="ck_read_deal_rules_type",
        ),
        sa.CheckConstraint(
            "value IS NOT NULL OR rule_type = 'deal_journals'",
            name="ck_read_deal_rules_value",
        ),
        sa.ForeignKeyConstraint(["read_deal_id"], ["read_deals.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_read_deal_rules_deal", "read_deal_rules", ["read_deal_id"])

    op.add_column(
        "cited_reference_facts",
        sa.Column("read_deal_id", sa.Integer(), nullable=True),
    )
    op.create_foreign_key(
        "fk_cited_reference_facts_read_deal",
        "cited_reference_facts",
        "read_deals",
        ["read_deal_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.add_column(
        "cited_reference_rollup",
        sa.Column("read_deal_id", sa.Integer(), nullable=True),
    )
    op.create_foreign_key(
        "fk_cited_reference_rollup_read_deal",
        "cited_reference_rollup",
        "read_deals",
        ["read_deal_id"],
        ["id"],
        ondelete="SET NULL",
    )
    # Covering indexes for the cited-references aggregates (citing list,
    # cocitation): every /cited query filters institution + citing_year,
    # mostly with the clean flag, then groups by pure_uuid or source_id.
    # Index-only scans keep the first-page listing and the pair matrix
    # within the 500 ms budget on live-sized data.
    op.create_index(
        "ix_cited_facts_inst_year_work",
        "cited_reference_facts",
        ["institution_id", "citing_year", "pure_uuid", "journal_issn_l", "source_id"],
        postgresql_where=sa.text("NOT is_retracted AND NOT is_paratext"),
    )
    op.create_index(
        "ix_cited_facts_inst_year_source",
        "cited_reference_facts",
        ["institution_id", "citing_year", "source_id", "pure_uuid"],
        postgresql_where=sa.text("NOT is_retracted AND NOT is_paratext AND source_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_cited_facts_inst_year_source", table_name="cited_reference_facts")
    op.drop_index("ix_cited_facts_inst_year_work", table_name="cited_reference_facts")
    op.drop_constraint(
        "fk_cited_reference_rollup_read_deal", "cited_reference_rollup", type_="foreignkey"
    )
    op.drop_column("cited_reference_rollup", "read_deal_id")
    op.drop_constraint(
        "fk_cited_reference_facts_read_deal", "cited_reference_facts", type_="foreignkey"
    )
    op.drop_column("cited_reference_facts", "read_deal_id")
    op.drop_index("ix_read_deal_rules_deal", table_name="read_deal_rules")
    op.drop_table("read_deal_rules")
    op.drop_table("read_deals")
