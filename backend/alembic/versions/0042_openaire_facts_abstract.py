"""openaire_work_facts: store the OpenAIRE abstract.

OpenAIRE carries an abstract for far more of the institution's works than
OpenAlex (issue #39's 60-DOI trial: 58 against 47). The longest usable
description of the stored payload lands in the facts row so the work view
can show OpenAIRE's copy where OJB has no OpenAlex record.

Revision ID: 0042_openaire_facts_abstract
Revises: 0041_openaire_persons_author_fk
Create Date: 2026-12-19
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0042_openaire_facts_abstract"
down_revision: str | None = "0041_openaire_persons_author_fk"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("openaire_work_facts", sa.Column("abstract", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("openaire_work_facts", "abstract")
