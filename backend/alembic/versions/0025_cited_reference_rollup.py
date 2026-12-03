"""Add cited_reference_rollup table and populate from cited_reference_facts.

Revision ID: 0025_cited_reference_rollup
Revises: 0024_cache_store
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0025_cited_reference_rollup"
down_revision: str | None = "0024_cache_store"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "cited_reference_rollup",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("institution_id", sa.Integer(), nullable=False),
        sa.Column("citing_year", sa.SmallInteger(), nullable=False),
        sa.Column("citing_work_type", sa.Text(), nullable=True),
        sa.Column("top_publisher_id", sa.Text(), nullable=True),
        sa.Column("top_publisher_name", sa.Text(), nullable=True),
        sa.Column("host_org_id", sa.Text(), nullable=True),
        sa.Column("host_org_name", sa.Text(), nullable=True),
        sa.Column("source_type", sa.Text(), nullable=True),
        sa.Column("work_type", sa.Text(), nullable=True),
        sa.Column("oa_status", sa.Text(), nullable=True),
        sa.Column("best_oa_license", sa.Text(), nullable=True),
        sa.Column("field", sa.Text(), nullable=True),
        sa.Column("deal_id", sa.Integer(), nullable=True),
        sa.Column("language", sa.Text(), nullable=True),
        sa.Column("is_retracted", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("is_paratext", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("cited_is_own", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("ref_count", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["deal_id"], ["deals.id"]),
        sa.ForeignKeyConstraint(["institution_id"], ["institutions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_cited_reference_rollup_inst_year",
        "cited_reference_rollup",
        ["institution_id", "citing_year"],
    )
    op.create_index(
        "ix_cited_reference_rollup_inst_pub",
        "cited_reference_rollup",
        ["institution_id", "top_publisher_id"],
    )

    op.execute(
        """
        INSERT INTO cited_reference_rollup (
            institution_id,
            citing_year,
            citing_work_type,
            top_publisher_id,
            top_publisher_name,
            host_org_id,
            host_org_name,
            source_type,
            work_type,
            oa_status,
            best_oa_license,
            field,
            deal_id,
            language,
            is_retracted,
            is_paratext,
            cited_is_own,
            ref_count
        )
        SELECT
            institution_id,
            citing_year,
            citing_work_type,
            top_publisher_id,
            top_publisher_name,
            host_org_id,
            host_org_name,
            source_type,
            work_type,
            oa_status,
            best_oa_license,
            field,
            deal_id,
            language,
            is_retracted,
            is_paratext,
            cited_is_own,
            COUNT(*)::integer
        FROM cited_reference_facts
        GROUP BY
            institution_id,
            citing_year,
            citing_work_type,
            top_publisher_id,
            top_publisher_name,
            host_org_id,
            host_org_name,
            source_type,
            work_type,
            oa_status,
            best_oa_license,
            field,
            deal_id,
            language,
            is_retracted,
            is_paratext,
            cited_is_own
        """
    )


def downgrade() -> None:
    op.drop_index("ix_cited_reference_rollup_inst_pub", table_name="cited_reference_rollup")
    op.drop_index("ix_cited_reference_rollup_inst_year", table_name="cited_reference_rollup")
    op.drop_table("cited_reference_rollup")
