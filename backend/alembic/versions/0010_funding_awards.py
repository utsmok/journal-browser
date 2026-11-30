"""Funder awards: one grant row per distinct work_funders award line,
matched against the OpenAlex awards endpoint, plus the limitation the
funder pages cite for missing amounts.

Revision ID: 0010_funding_awards
Revises: 0009_indexes_and_scimago_clean
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0010_funding_awards"
down_revision: str | None = "0009_indexes_and_scimago_clean"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "funder_awards",
        sa.Column("funder_openalex_id", sa.Text(), nullable=False),
        sa.Column("award", sa.Text(), nullable=False),
        sa.Column("openalex_award_id", sa.Text(), nullable=True),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("funder_scheme", sa.Text(), nullable=True),
        sa.Column("funding_type", sa.Text(), nullable=True),
        sa.Column("amount", sa.Numeric(precision=18, scale=2), nullable=True),
        sa.Column("amount_usd", sa.Numeric(precision=18, scale=2), nullable=True),
        sa.Column("currency", sa.Text(), nullable=True),
        sa.Column("start_date", sa.Text(), nullable=True),
        sa.Column("end_date", sa.Text(), nullable=True),
        sa.Column("lead_investigator_name", sa.Text(), nullable=True),
        sa.Column("lead_investigator_orcid", sa.Text(), nullable=True),
        sa.Column("funded_works_count", sa.Integer(), nullable=True),
        sa.Column(
            "harvested_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("funder_openalex_id", "award"),
        sa.CheckConstraint(
            "end_date IS NULL OR start_date IS NULL OR end_date >= start_date",
            name="ck_funder_awards_period",
        ),
        sa.CheckConstraint(
            "currency IS NULL OR char_length(currency) <= 8",
            name="ck_funder_awards_currency",
        ),
    )
    op.create_index("ix_funder_awards_openalex_award_id", "funder_awards", ["openalex_award_id"])

    # Caveat the funder pages show in the grants section's SourceNote.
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
                "code": "openalex-award-amounts",
                "source": "openalex",
                "scope": "funders.awards",
                "hint": (
                    "Grant lines come from OpenAlex awards, matched on the award numbers the "
                    "works carry. OpenAlex has award records for only some funders, and amounts "
                    "are missing for many of the records it does have, so an absent amount means "
                    "OpenAlex does not know it, not that the grant was free. Amounts are never "
                    "added up across currencies."
                ),
                "severity": "warning",
                "url": "https://docs.openalex.org/endpoints",
            },
        ],
    )


def downgrade() -> None:
    op.execute("DELETE FROM limitations WHERE code = 'openalex-award-amounts'")
    op.drop_index("ix_funder_awards_openalex_award_id", table_name="funder_awards")
    op.drop_table("funder_awards")
