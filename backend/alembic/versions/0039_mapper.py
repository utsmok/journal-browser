"""Literature mapper: projects, works, requests, papers, events, topic
links, jobs, artifacts, citation edges, expansions.

One migration for the whole mapper feature; later mapper slices add no
migrations of their own. Reversible: downgrade drops the tables in
reverse dependency order.

Revision ID: 0039_mapper
Revises: 0038_reconcile_schema_drift
Create Date: 2026-12-15
"""

from collections.abc import Sequence

import pgvector
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision: str = "0039_mapper"
down_revision: str | None = "0038_reconcile_schema_drift"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _jsonb() -> sa.types.TypeEngine:
    return pg.JSONB()


def upgrade() -> None:
    op.create_table(
        "mapper_projects",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("brief", sa.Text(), nullable=False),
        sa.Column("institution_code", sa.Text(), nullable=True),
        sa.Column("settings", _jsonb(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("vocabulary", _jsonb(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("query_tree", _jsonb(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("map_spec", _jsonb(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    )
    op.create_table(
        "mapper_works",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("canonical_id", sa.Text(), nullable=False),
        sa.Column("doi", sa.Text(), nullable=True),
        sa.Column("openalex_id", sa.Text(), nullable=True),
        sa.Column("pmid", sa.Text(), nullable=True),
        sa.Column("pmcid", sa.Text(), nullable=True),
        sa.Column("arxiv_id", sa.Text(), nullable=True),
        sa.Column("s2_id", sa.Text(), nullable=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("year", sa.Integer(), nullable=True),
        sa.Column("type", sa.Text(), nullable=True),
        sa.Column("venue", sa.Text(), nullable=True),
        sa.Column("abstract", sa.Text(), nullable=True),
        sa.Column("language", sa.Text(), nullable=True),
        sa.Column("is_retracted", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("cited_by", _jsonb(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("topics", _jsonb(), nullable=False),
        sa.Column("authors", _jsonb(), nullable=False),
        sa.Column("referenced_openalex_ids", pg.ARRAY(sa.Text()), nullable=False),
        sa.Column("related_openalex_ids", pg.ARRAY(sa.Text()), nullable=False),
        sa.Column("per_source", _jsonb(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("sources", pg.ARRAY(sa.Text()), nullable=False),
        sa.Column("tier", sa.Text(), nullable=False),
        sa.Column("embedding", pgvector.sqlalchemy.vector.VECTOR(dim=384), nullable=True),
        sa.Column("embedding_text_hash", sa.Text(), nullable=True),
        sa.Column("fetched_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("fused_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("tier IN ('light', 'full')", name="ck_mapper_works_tier"),
    )
    op.create_index(
        "uq_mapper_works_doi",
        "mapper_works",
        ["doi"],
        unique=True,
        postgresql_where=sa.text("doi IS NOT NULL"),
    )
    op.create_index(
        "uq_mapper_works_openalex_id",
        "mapper_works",
        ["openalex_id"],
        unique=True,
        postgresql_where=sa.text("openalex_id IS NOT NULL"),
    )
    op.create_index(
        "uq_mapper_works_pmid",
        "mapper_works",
        ["pmid"],
        unique=True,
        postgresql_where=sa.text("pmid IS NOT NULL"),
    )
    op.create_table(
        "mapper_citation_edges",
        sa.Column(
            "citing_id",
            sa.BigInteger(),
            sa.ForeignKey("mapper_works.id", ondelete="CASCADE", name="fk_mapper_citation_edges_citing"),
            primary_key=True,
        ),
        sa.Column(
            "cited_id",
            sa.BigInteger(),
            sa.ForeignKey("mapper_works.id", ondelete="CASCADE", name="fk_mapper_citation_edges_cited"),
            primary_key=True,
        ),
        sa.Column("source", sa.Text(), primary_key=True),
        sa.Column("from_reference_list", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("observed_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    )
    op.create_index("ix_mapper_citation_edges_cited_id", "mapper_citation_edges", ["cited_id"])
    op.create_table(
        "mapper_expansions",
        sa.Column(
            "work_id",
            sa.BigInteger(),
            sa.ForeignKey("mapper_works.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("direction", sa.Text(), primary_key=True),
        sa.Column("source", sa.Text(), primary_key=True),
        sa.Column("expanded_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("n_results", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "direction IN ('references', 'citing', 'related', 'recommendations')",
            name="ck_mapper_expansions_direction",
        ),
    )
    op.create_table(
        "mapper_requests",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("project_id", sa.Text(), nullable=True),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("method", sa.Text(), nullable=False),
        sa.Column("endpoint", sa.Text(), nullable=False),
        sa.Column("params", _jsonb(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("status", sa.Integer(), nullable=True),
        sa.Column("call_class", sa.Text(), nullable=False),
        sa.Column("cost_usd", sa.Numeric(10, 6), nullable=False, server_default=sa.text("0")),
        sa.Column("cache_hit", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("credential", sa.Text(), nullable=False),
        sa.Column("body", _jsonb(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "call_class IN ('search', 'filter', 'group_by', 'single', 'semantic',"
            " 'autocomplete', 'text', 'content', 'other')",
            name="ck_mapper_requests_call_class",
        ),
        sa.CheckConstraint(
            "credential IN ('server', 'user', 'anonymous', 'registered')",
            name="ck_mapper_requests_credential",
        ),
    )
    op.create_index(
        "ix_mapper_requests_project_created", "mapper_requests", ["project_id", "created_at"]
    )
    op.create_index("ix_mapper_requests_source_created", "mapper_requests", ["source", "created_at"])
    op.create_table(
        "mapper_project_papers",
        sa.Column(
            "project_id",
            sa.Text(),
            sa.ForeignKey("mapper_projects.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "work_id",
            sa.BigInteger(),
            sa.ForeignKey("mapper_works.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("provenance", _jsonb(), nullable=False),
        sa.Column("round", sa.Integer(), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("screening_label", sa.Text(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "state IN ('core', 'included', 'candidate', 'excluded')",
            name="ck_mapper_project_papers_state",
        ),
        sa.CheckConstraint(
            "screening_label IS NULL OR screening_label IN ('relevant', 'irrelevant')",
            name="ck_mapper_project_papers_screening_label",
        ),
    )
    op.create_table(
        "mapper_project_events",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "project_id",
            sa.Text(),
            sa.ForeignKey("mapper_projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("payload", _jsonb(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    )
    op.create_table(
        "mapper_topic_links",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "project_id",
            sa.Text(),
            sa.ForeignKey("mapper_projects.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("scheme_a", sa.Text(), nullable=False),
        sa.Column("term_a", sa.Text(), nullable=False),
        sa.Column("scheme_b", sa.Text(), nullable=False),
        sa.Column("term_b", sa.Text(), nullable=False),
        sa.Column("p_b_given_a", sa.Float(), nullable=False),
        sa.Column("pmi", sa.Float(), nullable=False),
        sa.Column("jaccard", sa.Float(), nullable=True),
        sa.Column("support", sa.Integer(), nullable=True),
        sa.Column("method", sa.Text(), nullable=False),
        sa.Column("source", sa.Text(), nullable=True),
        sa.Column("computed_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "method IN ('co-assignment', 'published', 'embedding', 'exact')",
            name="ck_mapper_topic_links_method",
        ),
        sa.UniqueConstraint(
            "project_id",
            "scheme_a",
            "term_a",
            "scheme_b",
            "term_b",
            "method",
            name="uq_mapper_topic_links_pair",
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_table(
        "mapper_jobs",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column(
            "project_id",
            sa.Text(),
            sa.ForeignKey("mapper_projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("progress", _jsonb(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("result", _jsonb(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'done', 'failed', 'interrupted', 'cancelled')",
            name="ck_mapper_jobs_status",
        ),
    )
    op.create_table(
        "mapper_artifacts",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "project_id",
            sa.Text(),
            sa.ForeignKey("mapper_projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("data", _jsonb(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.UniqueConstraint("project_id", "kind", "key", name="uq_mapper_artifacts_key"),
    )


def downgrade() -> None:
    op.drop_table("mapper_artifacts")
    op.drop_table("mapper_jobs")
    op.drop_table("mapper_topic_links")
    op.drop_table("mapper_project_events")
    op.drop_table("mapper_project_papers")
    op.drop_index("ix_mapper_requests_source_created", table_name="mapper_requests")
    op.drop_index("ix_mapper_requests_project_created", table_name="mapper_requests")
    op.drop_table("mapper_requests")
    op.drop_table("mapper_expansions")
    op.drop_index("ix_mapper_citation_edges_cited_id", table_name="mapper_citation_edges")
    op.drop_table("mapper_citation_edges")
    op.drop_index("uq_mapper_works_pmid", table_name="mapper_works")
    op.drop_index("uq_mapper_works_openalex_id", table_name="mapper_works")
    op.drop_index("uq_mapper_works_doi", table_name="mapper_works")
    op.drop_table("mapper_works")
    op.drop_table("mapper_projects")
