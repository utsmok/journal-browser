"""funder_compliance_answers: local 4-route JCT-mirror compliance table (JB-15).

Stores per-(institution, issn_l, funder_id) compliance verdicts
('compliant' | 'non-compliant' | 'cannot tell'), per-route audit trails
(fully_oa, ta, self_archiving, tj), and informational fallbacks (Taverne, RRS).

Revision ID: 0048_funder_compliance_answers
Revises: 0047_openaire_enriched_null_pk
Create Date: 2026-12-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0048_funder_compliance_answers"
down_revision: str | None = "0047_openaire_enriched_null_pk"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "funder_compliance_answers",
        sa.Column("institution_id", sa.Integer(), nullable=False),
        sa.Column("issn_l", sa.String(length=9), nullable=False),
        sa.Column("funder_id", sa.Integer(), nullable=False),
        sa.Column("overall_status", sa.Text(), nullable=False),
        sa.Column("primary_route", sa.Text(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column(
            "routes",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "fallbacks",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "computed_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "overall_status IN ('compliant', 'non-compliant', 'cannot tell')",
            name="ck_fca_overall_status",
        ),
        sa.ForeignKeyConstraint(["institution_id"], ["institutions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["issn_l"], ["journals.issn_l"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["funder_id"], ["jisc_funders.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("institution_id", "issn_l", "funder_id"),
    )
    op.create_index(
        "ix_fca_inst_funder_status",
        "funder_compliance_answers",
        ["institution_id", "funder_id", "overall_status"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_fca_inst_funder_status", table_name="funder_compliance_answers")
    op.drop_table("funder_compliance_answers")
