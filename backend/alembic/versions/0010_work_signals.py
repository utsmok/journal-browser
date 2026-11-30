"""Per-DOI work-signal stores: OpenCitations citation counts, Crossref
retraction checks, Europe PMC full text, and the copy-citation cache.

Revision ID: 0010_work_signals
Revises: 0009_indexes_and_scimago_clean
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0010_work_signals"
down_revision: str | None = "0009_indexes_and_scimago_clean"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Limitations the works rows cite through SourceNote.
limitations = sa.table(
    "limitations",
    sa.column("code", sa.Text()),
    sa.column("source", sa.Text()),
    sa.column("scope", sa.Text()),
    sa.column("hint", sa.Text()),
    sa.column("severity", sa.Text()),
    sa.column("url", sa.Text()),
)

_LIMITATION_ROWS = [
    {
        "code": "opencitations-counts",
        "source": "opencitations",
        "scope": "journals.works",
        "hint": (
            "The count comes from OpenCitations COCI, which builds on Crossref "
            "references. Crossref records fewer references than OpenAlex, so the "
            "count runs below OpenAlex numbers for the same work. These counts "
            "are shown only for works that have no OpenAlex record."
        ),
        "severity": "warning",
        "url": "https://opencitations.net/index",
    },
    {
        "code": "crossref-retractions",
        "source": "crossref",
        "scope": "journals.works",
        "hint": (
            "The retraction notice is a Crossref update record (Crossmark or "
            "Retraction Watch). OpenAlex flags the retraction; Crossref "
            "confirms it and names the notice. The two sources can disagree: "
            "when Crossref shows no retraction, the OpenAlex flag stays but "
            "the notice link is absent."
        ),
        "severity": "info",
        "url": "https://www.crossref.org/documentation/retraction-watch/",
    },
    {
        "code": "europepmc-fulltext",
        "source": "europepmc",
        "scope": "journals.works",
        "hint": (
            "Europe PMC indexes PubMed and MEDLINE content, so the link shows "
            "only for works it holds a free copy of. Most works outside "
            "biomedicine have no Europe PMC record."
        ),
        "severity": "info",
        "url": "https://europepmc.org",
    },
    {
        "code": "citation-format",
        "source": "doi.org",
        "scope": "journals.works",
        "hint": (
            "The citation text comes from doi.org content negotiation, which "
            "serves the metadata the DOI's registration agency deposits. The "
            "APA rendering is built from those fields and can differ from the "
            "publisher's own citation."
        ),
        "severity": "info",
        "url": "https://www.doi.org",
    },
]


def upgrade() -> None:
    op.create_table(
        "work_citation_counts",
        sa.Column("doi", sa.Text(), nullable=False),
        sa.Column("citation_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("source", sa.Text(), server_default="opencitations", nullable=False),
        sa.Column(
            "checked_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("doi"),
        sa.CheckConstraint("source = 'opencitations'", name="ck_work_citation_counts_source"),
    )

    op.create_table(
        "work_retractions",
        sa.Column("doi", sa.Text(), nullable=False),
        sa.Column("openalex_is_retracted", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("crossref_is_retracted", sa.Boolean(), nullable=True),
        sa.Column("notice_doi", sa.Text(), nullable=True),
        sa.Column("agreement", sa.Text(), nullable=False),
        sa.Column(
            "checked_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("doi"),
        sa.CheckConstraint(
            "agreement IN ('confirmed', 'openalex_only', 'crossref_missing')",
            name="ck_work_retractions_agreement",
        ),
    )

    op.create_table(
        "work_fulltext_links",
        sa.Column("doi", sa.Text(), nullable=False),
        sa.Column("pmid", sa.Text(), nullable=True),
        sa.Column("pmcid", sa.Text(), nullable=True),
        sa.Column("in_epmc", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("is_open_access", sa.Boolean(), nullable=True),
        sa.Column(
            "checked_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("doi"),
    )

    op.create_table(
        "work_citation_cache",
        sa.Column("doi", sa.Text(), nullable=False),
        sa.Column("style", sa.Text(), nullable=False),
        sa.Column("citation", sa.Text(), nullable=False),
        sa.Column("csl", postgresql.JSONB(), nullable=False),
        sa.Column(
            "fetched_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("doi", "style"),
        sa.CheckConstraint("style IN ('apa', 'bibtex')", name="ck_work_citation_cache_style"),
    )

    op.bulk_insert(limitations, _LIMITATION_ROWS)


def downgrade() -> None:
    op.execute(
        "DELETE FROM limitations WHERE code IN "
        "('opencitations-counts', 'crossref-retractions', 'europepmc-fulltext', 'citation-format')"
    )
    op.drop_table("work_citation_cache")
    op.drop_table("work_fulltext_links")
    op.drop_table("work_retractions")
    op.drop_table("work_citation_counts")
