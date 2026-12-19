"""openaire_enriched: allow NULL source_pk for unmatched-DOI miss sentinels.

Unmatched DOIs had no row written, so every run re-queried them. Allowing
NULL source_pk lets openaire_enrich record a miss sentinel that rests for
ttl_days and is overwritten if OpenAIRE later indexes the DOI.

Revision ID: 0047_openaire_enriched_null_pk
Revises: 0046_openaire_links_fetched
Create Date: 2026-12-19
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0047_openaire_enriched_null_pk"
down_revision: str | None = "0046_openaire_links_fetched"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column("openaire_enriched", "source_pk", nullable=True)


def downgrade() -> None:
    op.execute("DELETE FROM openaire_enriched WHERE source_pk IS NULL")
    op.alter_column("openaire_enriched", "source_pk", nullable=False)
