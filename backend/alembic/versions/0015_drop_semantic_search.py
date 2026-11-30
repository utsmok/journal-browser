"""Drop the semantic search cache table and its limitation row.

The public works search (``GET /api/v1/{code}/search/works`` and the
``/{code}/search`` page) is gone: it ran a paid OpenAlex search with the
deployment's private key on behalf of every visitor. The table it cached
pages in and the limitation row behind its SourceNote go with it.

Revision ID: 0015_drop_semantic_search
Revises: 0014_scholix_hint_creators
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0015_drop_semantic_search"
down_revision: str | None = "0014_scholix_hint_creators"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

LIMITATION = {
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
}


def upgrade() -> None:
    op.execute("DELETE FROM limitations WHERE code = 'openalex-semantic-search'")
    op.drop_table("semantic_search_cache")


def downgrade() -> None:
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
    op.bulk_insert(limitations, [LIMITATION])
