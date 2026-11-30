"""Semantic search cache table and its limitation rows.

The scoped OpenAlex works search (services/search/semantic.py) stores its
trimmed result pages in semantic_search_cache; one upstream search costs
10 credits, so the cache is the thing that keeps the feature affordable.
The limitation rows back the SourceNote on the /{code}/search page.

Revision ID: 0010_semantic_search
Revises: 0009_indexes_and_scimago_clean
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0010_semantic_search"
down_revision: str | None = "0009_indexes_and_scimago_clean"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "semantic_search_cache",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column(
            "institution_id",
            sa.Integer(),
            sa.ForeignKey("institutions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("query_hash", sa.Text(), nullable=False),
        sa.Column("scope", sa.Text(), nullable=False),
        sa.Column("total", sa.Integer(), nullable=True),
        sa.Column("results", postgresql.JSONB(), nullable=False),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(
            "scope IN ('semantic', 'title_and_abstract')",
            name="ck_semantic_search_cache_scope",
        ),
        sa.UniqueConstraint(
            "institution_id", "query_hash", "scope", name="uq_semantic_search_cache_query"
        ),
    )

    limitations = sa.table(
        "limitations",
        sa.column("code", sa.Text()),
        sa.column("source", sa.Text()),
        sa.column("scope", sa.Text()),
        sa.column("hint", sa.Text()),
        sa.column("severity", sa.Text()),
        sa.column("url", sa.Text()),
    )
    op.bulk_insert(
        limitations,
        [
            {
                "code": "openalex-semantic-search",
                "source": "openalex",
                "scope": "search.works",
                "hint": (
                    "OpenAlex ranks the results. The query runs as an embedding search over the "
                    "titles and abstracts of the works OpenAlex attributes to the institution, "
                    "and OpenAlex decides both the ranking and the coverage. A result joins the "
                    "browser's stored works through its OpenAlex id or its DOI; a work OpenAlex "
                    "has not indexed, or that sits outside the institution's harvest window, "
                    "never appears."
                ),
                "severity": "info",
                "url": "https://docs.openalex.org/how-to-use-the-api/get-lists-of-entities",
            },
        ],
    )


def downgrade() -> None:
    op.execute("DELETE FROM limitations WHERE code = 'openalex-semantic-search'")
    op.drop_table("semantic_search_cache")
