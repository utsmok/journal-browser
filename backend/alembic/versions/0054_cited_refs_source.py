"""Name the source of a citing work's reference list.

OpenAlex's referenced_works is one source; the article's own JATS
reference list in Europe PMC is the second. `citing_work_refs.refs_source`
says which gave a non-empty list, `jats_refs_count` holds the entries of
the article's own list, and `jats_refs_reason` says why no list could be
read (no open full text, withheld, no body, or not a JATS article). Until
now a null refs_count covered both "never asked" and "asked, the article
lists no references". Every `work_references` edge records its origin
too; the lists stored so far all came from OpenAlex.

Revision ID: 0054_cited_refs_source
Revises: 0053_limitation_hints
Create Date: 2026-12-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0054_cited_refs_source"
down_revision: str | None = "0053_limitation_hints"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SOURCES = "('openalex', 'jats', 'both')"
_REASONS = "('no_full_text', 'withheld', 'no_body', 'bad_document')"


def upgrade() -> None:
    op.add_column("citing_work_refs", sa.Column("refs_source", sa.Text(), nullable=True))
    op.add_column("citing_work_refs", sa.Column("jats_refs_count", sa.Integer(), nullable=True))
    op.add_column("citing_work_refs", sa.Column("jats_refs_reason", sa.Text(), nullable=True))
    op.create_check_constraint(
        "ck_citing_work_refs_refs_source",
        "citing_work_refs",
        sa.text(f"refs_source IN {_SOURCES}"),
    )
    op.create_check_constraint(
        "ck_citing_work_refs_jats_refs_reason",
        "citing_work_refs",
        sa.text(f"jats_refs_reason IN {_REASONS}"),
    )
    op.create_check_constraint(
        "ck_citing_work_refs_jats_state",
        "citing_work_refs",
        sa.text("NOT (jats_refs_count IS NOT NULL AND jats_refs_reason IS NOT NULL)"),
    )
    op.execute("UPDATE citing_work_refs SET refs_source = 'openalex' WHERE refs_count > 0")

    op.add_column(
        "work_references",
        sa.Column("refs_source", sa.Text(), nullable=False, server_default="openalex"),
    )
    op.create_check_constraint(
        "ck_work_references_refs_source",
        "work_references",
        sa.text(f"refs_source IN {_SOURCES}"),
    )


def downgrade() -> None:
    op.drop_constraint("ck_work_references_refs_source", "work_references", type_="check")
    op.drop_column("work_references", "refs_source")
    op.drop_constraint("ck_citing_work_refs_jats_state", "citing_work_refs", type_="check")
    op.drop_constraint("ck_citing_work_refs_jats_refs_reason", "citing_work_refs", type_="check")
    op.drop_constraint("ck_citing_work_refs_refs_source", "citing_work_refs", type_="check")
    op.drop_column("citing_work_refs", "jats_refs_reason")
    op.drop_column("citing_work_refs", "jats_refs_count")
    op.drop_column("citing_work_refs", "refs_source")
