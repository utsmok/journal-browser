"""openaire_persons: drop the authors FK that nightly rebuilds cascade on.

The nightly author ingest full-replaces the authors table
(harvest/authors.py delete(Author)), and the composite FK with
ON DELETE CASCADE deleted every openaire_persons row with it — the
table stayed empty while its harvest completed and stored payloads.
The column keeps its data role (provenance into the roster); the
author page reads by (institution, orcid), so no reader needs the
constraint.

Revision ID: 0041_openaire_persons_author_fk
Revises: 0040_citation_no_csl
Create Date: 2026-12-19
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0041_openaire_persons_author_fk"
down_revision: str | None = "0040_citation_no_csl"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

fk_name = "openaire_persons_institution_id_author_pure_uuid_fkey"


def upgrade() -> None:
    op.drop_constraint(fk_name, "openaire_persons", type_="foreignkey")


def downgrade() -> None:
    # The FK cannot come back while rows point at authors that have since
    # left the roster; those rows are stale evidence, dropped here.
    op.execute(
        "DELETE FROM openaire_persons p WHERE NOT EXISTS ("
        " SELECT 1 FROM authors a WHERE a.institution_id = p.institution_id"
        " AND a.pure_uuid = p.author_pure_uuid)"
    )
    op.create_foreign_key(
        fk_name,
        "openaire_persons",
        "authors",
        ["institution_id", "author_pure_uuid"],
        ["institution_id", "pure_uuid"],
        ondelete="CASCADE",
    )
