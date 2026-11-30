"""ORCID author evidence: sync records, work matches, employments,
discovery candidates, and OpenAIRE person payloads; author_identities
gains source 'orcid' for the discovery candidates the review queue shows.

Revision ID: 0010_author_orcid_evidence
Revises: 0009_indexes_and_scimago_clean
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0010_author_orcid_evidence"
down_revision: str | None = "0009_indexes_and_scimago_clean"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_SOURCE_CHECK = "source IN ('openalex', 'openaire', 'people')"
_NEW_SOURCE_CHECK = "source IN ('openalex', 'openaire', 'people', 'orcid')"


def upgrade() -> None:
    op.create_table(
        "author_orcid_records",
        sa.Column("institution_id", sa.Integer(), nullable=False),
        sa.Column("author_pure_uuid", sa.Text(), nullable=False),
        sa.Column("orcid", sa.Text(), nullable=False),
        sa.Column("works_total", sa.Integer(), server_default="0", nullable=False),
        sa.Column("works_matched", sa.Integer(), server_default="0", nullable=False),
        sa.Column("status", sa.Text(), server_default="ok", nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column(
            "fetched_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["institution_id"], ["institutions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["institution_id", "author_pure_uuid"],
            ["authors.institution_id", "authors.pure_uuid"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("institution_id", "author_pure_uuid"),
        sa.CheckConstraint(
            "status IN ('ok', 'empty', 'error')", name="ck_author_orcid_records_status"
        ),
    )

    op.create_table(
        "author_orcid_works",
        sa.Column("institution_id", sa.Integer(), nullable=False),
        sa.Column("author_pure_uuid", sa.Text(), nullable=False),
        sa.Column("work_pure_uuid", sa.Text(), nullable=False),
        sa.Column("doi_normalized", sa.Text(), nullable=False),
        sa.Column("orcid_put_code", sa.Integer(), nullable=True),
        sa.Column("orcid_title", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["institution_id"], ["institutions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["institution_id", "author_pure_uuid"],
            ["authors.institution_id", "authors.pure_uuid"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["institution_id", "work_pure_uuid"],
            ["works.institution_id", "works.pure_uuid"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("institution_id", "author_pure_uuid", "work_pure_uuid"),
    )
    op.create_index(
        "ix_author_orcid_works_work",
        "author_orcid_works",
        ["institution_id", "work_pure_uuid"],
    )

    op.create_table(
        "author_orcid_employments",
        sa.Column("institution_id", sa.Integer(), nullable=False),
        sa.Column("author_pure_uuid", sa.Text(), nullable=False),
        sa.Column("entry_index", sa.Integer(), nullable=False),
        sa.Column("put_code", sa.Integer(), nullable=True),
        sa.Column("org_name", sa.Text(), nullable=False),
        sa.Column("org_ror", sa.Text(), nullable=True),
        sa.Column("department_name", sa.Text(), nullable=True),
        sa.Column("role_title", sa.Text(), nullable=True),
        sa.Column("start_date", sa.Text(), nullable=True),
        sa.Column("end_date", sa.Text(), nullable=True),
        sa.Column(
            "payload", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
        ),
        sa.ForeignKeyConstraint(["institution_id"], ["institutions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["institution_id", "author_pure_uuid"],
            ["authors.institution_id", "authors.pure_uuid"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("institution_id", "author_pure_uuid", "entry_index"),
    )

    op.create_table(
        "author_orcid_candidates",
        sa.Column("institution_id", sa.Integer(), nullable=False),
        sa.Column("author_pure_uuid", sa.Text(), nullable=False),
        sa.Column("orcid", sa.Text(), nullable=False),
        sa.Column("given_names", sa.Text(), nullable=True),
        sa.Column("family_names", sa.Text(), nullable=True),
        sa.Column("ror_verified", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "institution_names",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column("search_query", sa.Text(), nullable=True),
        sa.Column("result_rank", sa.Integer(), server_default="0", nullable=False),
        sa.Column("status", sa.Text(), server_default="candidate", nullable=False),
        sa.Column(
            "updated_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["institution_id"], ["institutions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["institution_id", "author_pure_uuid"],
            ["authors.institution_id", "authors.pure_uuid"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("institution_id", "author_pure_uuid", "orcid"),
        sa.CheckConstraint(
            "status = 'candidate'", name="ck_author_orcid_candidates_candidate_only"
        ),
    )

    op.create_table(
        "openaire_persons",
        sa.Column("institution_id", sa.Integer(), nullable=False),
        sa.Column("orcid", sa.Text(), nullable=False),
        sa.Column("author_pure_uuid", sa.Text(), nullable=False),
        sa.Column("openaire_person_id", sa.Text(), nullable=True),
        sa.Column("display_name", sa.Text(), nullable=True),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "fetched_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["institution_id"], ["institutions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["institution_id", "author_pure_uuid"],
            ["authors.institution_id", "authors.pure_uuid"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("institution_id", "orcid"),
    )

    # Discovery candidates reach the existing review queue as new rows.
    op.execute(
        "ALTER TABLE author_identities DROP CONSTRAINT ck_author_identities_source"
    )
    op.execute(
        f"ALTER TABLE author_identities ADD CONSTRAINT ck_author_identities_source "
        f"CHECK ({_NEW_SOURCE_CHECK})"
    )

    # Caveats the SourceNote popups on the author page cite.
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
                "code": "orcid-self-declared",
                "source": "orcid",
                "scope": "authors.profile",
                "hint": "ORCID works and employments are entered by the "
                "researcher, not by the institution. Researchers who keep "
                "their ORCID record incomplete show fewer entries here than "
                "they have published.",
                "severity": "warning",
                "url": "https://orcid.org/content/about-orcid",
            },
            {
                "code": "orcid-candidates",
                "source": "orcid",
                "scope": "admin.identities",
                "hint": "Name-based ORCID suggestions are candidates only; "
                "the site never confirms an identity on a name match alone. "
                "An admin decides each one.",
                "severity": "info",
                "url": None,
            },
            {
                "code": "openaire-person-coverage",
                "source": "openaire",
                "scope": "authors.profile",
                "hint": "OpenAIRE keeps person records for only part of the "
                "researchers in its index. A missing person record says "
                "nothing about the author.",
                "severity": "info",
                "url": "https://graph.openaire.eu/docs/api/entities/person",
            },
        ],
    )


def downgrade() -> None:
    op.execute(
        "DELETE FROM limitations WHERE code IN "
        "('orcid-self-declared', 'orcid-candidates', 'openaire-person-coverage')"
    )
    op.execute(
        "DELETE FROM author_identities WHERE source = 'orcid'"
    )
    op.execute(
        "ALTER TABLE author_identities DROP CONSTRAINT ck_author_identities_source"
    )
    op.execute(
        f"ALTER TABLE author_identities ADD CONSTRAINT ck_author_identities_source "
        f"CHECK ({_OLD_SOURCE_CHECK})"
    )
    op.drop_table("openaire_persons")
    op.drop_table("author_orcid_candidates")
    op.drop_table("author_orcid_employments")
    op.drop_index("ix_author_orcid_works_work", table_name="author_orcid_works")
    op.drop_table("author_orcid_works")
    op.drop_table("author_orcid_records")
