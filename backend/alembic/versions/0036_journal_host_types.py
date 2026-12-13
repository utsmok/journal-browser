"""Host-organisation publisher typing on journals.

Journals the publisher registry cannot label (publisher_id NULL, no
mapped Jisc relationship — mostly book series and proceedings from
Springer, IEEE and Elsevier) gain three columns that
harvest/journal_host_types.py fills: the OpenAlex source payload's
host_organization resolved through the OpenAlex publisher/institution
entity to a ROR record id and its types, plus a Wikidata P31-derived
class that overrides a wrong ROR reading for society publishers.
services/bibliodiversity reads them between Jisc and the publisher row
(publisher_types.py owns the precedence).

Revision ID: 0036_journal_host_types
Revises: 0035_journal_scope_tags
Create Date: 2026-12-13
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0036_journal_host_types"
down_revision: str | None = "0035_journal_scope_tags"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: The classes harvest/journal_host_types.py can store; anything else is
#: a bug (Text + check, no pg enum: the list follows the Wikidata label
#: map and grows with it).
HOST_WIKIDATA_CLASSES = (
    "learned_society",
    "scholarly_society",
    "professional_association",
    "university_press",
    "publisher",
)


def upgrade() -> None:
    op.add_column("journals", sa.Column("host_ror_id", sa.Text(), nullable=True))
    op.add_column(
        "journals",
        sa.Column("host_ror_types", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column("journals", sa.Column("host_wikidata_class", sa.Text(), nullable=True))
    allowed = ", ".join(f"'{c}'" for c in HOST_WIKIDATA_CLASSES)
    op.create_check_constraint(
        "ck_journals_host_wikidata_class",
        "journals",
        sa.text(f"host_wikidata_class IN ({allowed})"),
    )


def downgrade() -> None:
    op.drop_constraint("ck_journals_host_wikidata_class", "journals", type_="check")
    op.drop_column("journals", "host_wikidata_class")
    op.drop_column("journals", "host_ror_types")
    op.drop_column("journals", "host_ror_id")
