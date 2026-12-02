"""Cited-works harvest tables: reference links, the fetch queue, and the
serving projection (docs/plans/cited-works.md).

citing_work_refs + work_references hold which Pure work cites which
OpenAlex W-id; cited_works is one row per distinct cited work (queue and
payload projection); cited_reference_facts is rebuilt wholesale by the
harvest, so the migration only creates the empty tables.

Revision ID: 0019_cited_works
Revises: 0018_limitations_seed
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0019_cited_works"
down_revision: str | None = "0018_limitations_seed"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "citing_work_refs",
        sa.Column("institution_id", sa.Integer(), nullable=False),
        sa.Column("w_id", sa.Text(), nullable=False),
        sa.Column("pure_uuid", sa.Text(), nullable=False),
        sa.Column("citing_year", sa.SmallInteger(), nullable=False),
        sa.Column("citing_work_type", sa.Text(), nullable=True),
        sa.Column("refs_count", sa.Integer(), nullable=True),
        sa.Column("status", sa.Text(), server_default="pending", nullable=False),
        sa.Column("fetched_at", postgresql.TIMESTAMP(timezone=True), nullable=True),
        sa.Column(
            "updated_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["institution_id"], ["institutions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["institution_id", "pure_uuid"],
            ["works.institution_id", "works.pure_uuid"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("institution_id", "w_id", "pure_uuid"),
        sa.CheckConstraint(
            "status IN ('pending', 'ok', 'not_found', 'failed')",
            name="ck_citing_work_refs_status",
        ),
    )

    op.create_table(
        "work_references",
        sa.Column("institution_id", sa.Integer(), nullable=False),
        sa.Column("pure_uuid", sa.Text(), nullable=False),
        sa.Column("cited_w_id", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["institution_id"], ["institutions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["institution_id", "pure_uuid"],
            ["works.institution_id", "works.pure_uuid"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("institution_id", "pure_uuid", "cited_w_id"),
    )
    op.create_index("ix_work_references_cited_w_id", "work_references", ["cited_w_id"])

    op.create_table(
        "cited_works",
        sa.Column("w_id", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), server_default="pending", nullable=False),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("fetched_at", postgresql.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("resolved_w_id", sa.Text(), nullable=True),
        sa.Column("doi_normalized", sa.Text(), nullable=True),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("work_type", sa.Text(), nullable=True),
        sa.Column("language", sa.Text(), nullable=True),
        sa.Column("is_retracted", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("is_paratext", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("publication_year", sa.Integer(), nullable=True),
        sa.Column("publication_date", sa.Text(), nullable=True),
        sa.Column("source_id", sa.Text(), nullable=True),
        sa.Column("source_name", sa.Text(), nullable=True),
        sa.Column("source_type", sa.Text(), nullable=True),
        sa.Column("source_issn_l", sa.Text(), nullable=True),
        sa.Column("journal_issn_l", sa.Text(), nullable=True),
        sa.Column("source_is_oa", sa.Boolean(), nullable=True),
        sa.Column("source_in_doaj", sa.Boolean(), nullable=True),
        sa.Column("host_org_id", sa.Text(), nullable=True),
        sa.Column("host_org_name", sa.Text(), nullable=True),
        sa.Column("publisher_lineage", postgresql.ARRAY(sa.Text()), nullable=True),
        sa.Column("publisher_lineage_names", postgresql.ARRAY(sa.Text()), nullable=True),
        sa.Column("top_publisher_id", sa.Text(), nullable=True),
        sa.Column("top_publisher_name", sa.Text(), nullable=True),
        sa.Column("is_oa", sa.Boolean(), nullable=True),
        sa.Column("oa_status", sa.Text(), nullable=True),
        sa.Column("oa_url", sa.Text(), nullable=True),
        sa.Column("any_repository_has_fulltext", sa.Boolean(), nullable=True),
        sa.Column("best_oa_host", sa.Text(), nullable=True),
        sa.Column("best_oa_version", sa.Text(), nullable=True),
        sa.Column("best_oa_license", sa.Text(), nullable=True),
        sa.Column("primary_license", sa.Text(), nullable=True),
        sa.Column("licenses", postgresql.ARRAY(sa.Text()), nullable=True),
        sa.Column("apc_list_usd", sa.Numeric(12, 2), nullable=True),
        sa.Column("cited_by_count", sa.Integer(), nullable=True),
        sa.Column("primary_topic_id", sa.Text(), nullable=True),
        sa.Column("subfield", sa.Text(), nullable=True),
        sa.Column("field", sa.Text(), nullable=True),
        sa.Column("domain", sa.Text(), nullable=True),
        sa.Column("parent_w_id", sa.Text(), nullable=True),
        sa.Column(
            "updated_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("w_id"),
        sa.CheckConstraint(
            "status IN ('pending', 'ok', 'not_found', 'failed')",
            name="ck_cited_works_status",
        ),
        sa.CheckConstraint(
            "oa_status IN ('gold', 'hybrid', 'green', 'bronze', 'diamond', 'closed')",
            name="ck_cited_works_oa_status",
        ),
        sa.CheckConstraint(
            "best_oa_host IN ('publisher', 'repository')",
            name="ck_cited_works_best_oa_host",
        ),
    )
    op.create_index(
        "ix_cited_works_status_todo",
        "cited_works",
        ["status"],
        postgresql_where=sa.text("status <> 'ok'"),
    )
    op.create_index("ix_cited_works_top_publisher", "cited_works", ["top_publisher_id"])

    op.create_table(
        "cited_reference_facts",
        sa.Column("institution_id", sa.Integer(), nullable=False),
        sa.Column("pure_uuid", sa.Text(), nullable=False),
        sa.Column("cited_w_id", sa.Text(), nullable=False),
        sa.Column("citing_year", sa.SmallInteger(), nullable=False),
        sa.Column("citing_work_type", sa.Text(), nullable=True),
        sa.Column("age_years", sa.SmallInteger(), nullable=True),
        sa.Column("cited_is_own", sa.Boolean(), nullable=False),
        sa.Column("deal_id", sa.Integer(), nullable=True),
        sa.Column("publication_year", sa.Integer(), nullable=True),
        sa.Column("work_type", sa.Text(), nullable=True),
        sa.Column("language", sa.Text(), nullable=True),
        sa.Column("source_id", sa.Text(), nullable=True),
        sa.Column("source_type", sa.Text(), nullable=True),
        sa.Column("journal_issn_l", sa.Text(), nullable=True),
        sa.Column("host_org_id", sa.Text(), nullable=True),
        sa.Column("host_org_name", sa.Text(), nullable=True),
        sa.Column("top_publisher_id", sa.Text(), nullable=True),
        sa.Column("top_publisher_name", sa.Text(), nullable=True),
        sa.Column("is_oa", sa.Boolean(), nullable=True),
        sa.Column("oa_status", sa.Text(), nullable=True),
        sa.Column("best_oa_host", sa.Text(), nullable=True),
        sa.Column("best_oa_license", sa.Text(), nullable=True),
        sa.Column("primary_topic_id", sa.Text(), nullable=True),
        sa.Column("subfield", sa.Text(), nullable=True),
        sa.Column("field", sa.Text(), nullable=True),
        sa.Column("domain", sa.Text(), nullable=True),
        sa.Column("is_retracted", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("is_paratext", sa.Boolean(), server_default="false", nullable=False),
        sa.ForeignKeyConstraint(["institution_id"], ["institutions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["cited_w_id"], ["cited_works.w_id"]),
        sa.ForeignKeyConstraint(["deal_id"], ["deals.id"]),
        sa.ForeignKeyConstraint(
            ["institution_id", "pure_uuid"],
            ["works.institution_id", "works.pure_uuid"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("institution_id", "pure_uuid", "cited_w_id"),
    )
    op.create_index(
        "ix_cited_reference_facts_inst_year",
        "cited_reference_facts",
        ["institution_id", "citing_year"],
    )
    op.create_index(
        "ix_cited_reference_facts_inst_publisher",
        "cited_reference_facts",
        ["institution_id", "top_publisher_id"],
    )
    op.create_index(
        "ix_cited_reference_facts_inst_journal",
        "cited_reference_facts",
        ["institution_id", "journal_issn_l"],
    )


def downgrade() -> None:
    op.drop_table("cited_reference_facts")
    op.drop_index("ix_cited_works_top_publisher", table_name="cited_works")
    op.drop_index("ix_cited_works_status_todo", table_name="cited_works")
    op.drop_table("cited_works")
    op.drop_index("ix_work_references_cited_w_id", table_name="work_references")
    op.drop_table("work_references")
    op.drop_table("citing_work_refs")
