"""The copy-citation cache drops the raw CSL column.

doi.org renders the citation itself (services.citation_format negotiates
the finished text through DoiClient.citation), so the stored CSL JSON
had no reader left. Cached rendered texts survive; the raw CSL they were
once rendered from does not. Reversible: the downgrade restores the
column empty.

Revision ID: 0040_citation_no_csl
Revises: 0039_mapper
Create Date: 2026-12-18
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision: str = "0040_citation_no_csl"
down_revision: str | None = "0039_mapper"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_column("work_citation_cache", "csl")


def downgrade() -> None:
    op.add_column(
        "work_citation_cache",
        sa.Column(
            "csl",
            pg.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )
