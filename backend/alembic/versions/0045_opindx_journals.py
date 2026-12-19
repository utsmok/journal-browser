"""opindx_journals: the Opindx OJF citation-impact dataset, per year.

Zenodo concept 23599869 (CC-BY-4.0) publishes ojf5_scores_<year>.csv,
one row per canonical journal identity and citation year. The harvest
keeps the identity and score columns the discrepancy pass and journal
pages read; the per-field citation counters stay in the landing CSV.

Revision ID: 0045_opindx_journals
Revises: 0044_openaire_enriched
Create Date: 2026-12-19
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0045_opindx_journals"
down_revision: str | None = "0044_openaire_enriched"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "opindx_journals",
        sa.Column("score_year", sa.Integer(), nullable=False),
        sa.Column("canonical_journal_key", sa.Text(), nullable=False),
        sa.Column("openalex_id", sa.Text(), nullable=True),
        sa.Column("issn_l", sa.Text(), nullable=True),
        sa.Column("issns", sa.Text(), nullable=True),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("publisher", sa.Text(), nullable=True),
        sa.Column("is_open_access", sa.Boolean(), nullable=True),
        sa.Column("in_n", sa.Boolean(), nullable=True),
        sa.Column("norwegian_level", sa.Text(), nullable=True),
        sa.Column("ojf_raw", sa.Float(), nullable=True),
        sa.Column("ojf_filtered", sa.Float(), nullable=True),
        sa.Column("ojf_status_filtered", sa.Text(), nullable=True),
        sa.Column("maturity_status", sa.Text(), nullable=True),
        sa.Column("dataset_run", sa.Text(), nullable=True),
        sa.Column("openalex_snapshot", sa.Text(), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("score_year", "canonical_journal_key"),
    )
    op.create_index("ix_opindx_journals_openalex_id", "opindx_journals", ["openalex_id"])
    op.create_index("ix_opindx_journals_issn_l", "opindx_journals", ["issn_l"])
    op.create_index("ix_opindx_journals_year_issnl", "opindx_journals", ["score_year", "issn_l"])


def downgrade() -> None:
    op.drop_index("ix_opindx_journals_year_issnl", table_name="opindx_journals")
    op.drop_index("ix_opindx_journals_issn_l", table_name="opindx_journals")
    op.drop_index("ix_opindx_journals_openalex_id", table_name="opindx_journals")
    op.drop_table("opindx_journals")
