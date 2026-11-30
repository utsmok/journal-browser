"""Datasets and software: research outputs canon, author and work links,
per-work Scholexplorer check stamps, and the limitations the author page
cites through SourceNote.

Revision ID: 0010_research_outputs
Revises: 0009_indexes_and_scimago_clean
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0010_research_outputs"
down_revision: str | None = "0009_indexes_and_scimago_clean"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "research_outputs",
        sa.Column("doi", sa.Text(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("item_type", sa.Text(), nullable=False, server_default="other"),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("publisher", sa.Text(), nullable=True),
        sa.Column("publication_year", sa.SmallInteger(), nullable=True),
        sa.Column("landing_url", sa.Text(), nullable=True),
        sa.Column(
            "creators", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")
        ),
        sa.Column(
            "harvested_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("doi"),
        sa.CheckConstraint(
            "source IN ('datacite', 'zenodo', 'scholix')",
            name="ck_research_outputs_source",
        ),
        sa.CheckConstraint(
            "item_type IN ('dataset', 'software', 'other')",
            name="ck_research_outputs_item_type",
        ),
    )
    op.create_table(
        "research_output_authors",
        sa.Column("institution_id", sa.Integer(), nullable=False),
        sa.Column("output_doi", sa.Text(), nullable=False),
        sa.Column("author_pure_uuid", sa.Text(), nullable=False),
        sa.Column("orcid", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["institution_id"],
            ["institutions.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["output_doi"],
            ["research_outputs.doi"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["institution_id", "author_pure_uuid"],
            ["authors.institution_id", "authors.pure_uuid"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("institution_id", "output_doi", "author_pure_uuid"),
    )
    op.create_index(
        "ix_research_output_authors_author",
        "research_output_authors",
        ["institution_id", "author_pure_uuid"],
    )
    op.create_table(
        "work_research_links",
        sa.Column("institution_id", sa.Integer(), nullable=False),
        sa.Column("work_pure_uuid", sa.Text(), nullable=False),
        sa.Column("output_doi", sa.Text(), nullable=False),
        sa.Column("relation", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["institution_id"],
            ["institutions.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["institution_id", "work_pure_uuid"],
            ["works.institution_id", "works.pure_uuid"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["output_doi"],
            ["research_outputs.doi"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("institution_id", "work_pure_uuid", "output_doi", "relation"),
    )
    op.create_index("ix_work_research_links_output", "work_research_links", ["output_doi"])
    op.add_column(
        "works",
        sa.Column("scholix_checked_at", sa.DateTime(timezone=True), nullable=True),
    )

    # Limitations the author page cites through SourceNote.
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
                "code": "datacite-outputs",
                "source": "datacite",
                "scope": "author.research_outputs",
                "hint": (
                    "A dataset or software record appears here when one of its creators "
                    "carries the ORCID of an author at this institution. DataCite only "
                    "knows records a repository registered with it, and creators list "
                    "ORCIDs themselves, so outputs from authors without an ORCID or from "
                    "repositories outside DataCite are missing."
                ),
                "severity": "info",
                "url": "https://datacite.org",
            },
            {
                "code": "zenodo-outputs",
                "source": "zenodo",
                "scope": "author.research_outputs",
                "hint": (
                    "Zenodo records join this list through the same creator-ORCID rule as "
                    "DataCite records. Zenodo hosts records for many institutions, so the "
                    "search only keeps records whose creators carry a matching ORCID; "
                    "records whose creators list no ORCID are missing."
                ),
                "severity": "info",
                "url": "https://zenodo.org",
            },
            {
                "code": "scholix-links",
                "source": "scholexplorer",
                "scope": "author.research_outputs",
                "hint": (
                    "The link between a paper and a dataset or software record comes from "
                    "Scholexplorer, which collects relationships other services report. "
                    "Coverage follows those reporters: a paper can reference a dataset "
                    "that Scholexplorer never saw, and the relationship wording varies "
                    "between providers."
                ),
                "severity": "info",
                "url": "https://scholexplorer.openaire.eu",
            },
        ],
    )


def downgrade() -> None:
    op.execute(
        "DELETE FROM limitations WHERE code IN "
        "('datacite-outputs', 'zenodo-outputs', 'scholix-links')"
    )
    op.drop_column("works", "scholix_checked_at")
    op.drop_index("ix_work_research_links_output", table_name="work_research_links")
    op.drop_table("work_research_links")
    op.drop_index("ix_research_output_authors_author", table_name="research_output_authors")
    op.drop_table("research_output_authors")
    op.drop_table("research_outputs")
