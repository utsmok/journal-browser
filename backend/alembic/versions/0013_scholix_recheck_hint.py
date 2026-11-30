"""limitations.scholix-links: say that each work is asked again after a year.

Revision ID: 0013_scholix_recheck_hint
Revises: 0012_wikidata_checked_at
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0013_scholix_recheck_hint"
down_revision: str | None = "0012_wikidata_checked_at"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_HINT = (
    "The link between a paper and a dataset or software record comes from "
    "Scholexplorer, which collects relationships other services report. "
    "Coverage follows those reporters: a paper can reference a dataset "
    "that Scholexplorer never saw, and the relationship wording varies "
    "between providers."
)
NEW_HINT = (
    "The link between a paper and a dataset or software record comes from "
    "Scholexplorer, which collects relationships other services report. "
    "Coverage follows those reporters: a paper can reference a dataset "
    "that Scholexplorer never saw, and the relationship wording varies "
    "between providers. Each paper is asked as the nightly wave works "
    "through the corpus, and again a year later, so a link reported in "
    "between appears with the next check, and a link that Scholexplorer "
    "later drops stays listed."
)


def _set_hint(hint: str) -> None:
    op.execute(
        sa.text("UPDATE limitations SET hint = :hint WHERE code = 'scholix-links'").bindparams(
            hint=hint
        )
    )


def upgrade() -> None:
    _set_hint(NEW_HINT)


def downgrade() -> None:
    _set_hint(OLD_HINT)
