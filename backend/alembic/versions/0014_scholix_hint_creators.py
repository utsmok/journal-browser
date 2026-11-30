"""limitations.scholix-links: say which linked records reach an author's page.

Revision ID: 0014_scholix_hint_creators
Revises: 0013_scholix_recheck_hint
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0014_scholix_hint_creators"
down_revision: str | None = "0013_scholix_recheck_hint"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_HINT = (
    "The link between a paper and a dataset or software record comes from "
    "Scholexplorer, which collects relationships other services report. "
    "Coverage follows those reporters: a paper can reference a dataset "
    "that Scholexplorer never saw, and the relationship wording varies "
    "between providers. Each paper is asked as the nightly wave works "
    "through the corpus, and again a year later, so a link reported in "
    "between appears with the next check, and a link that Scholexplorer "
    "later drops stays listed."
)
NEW_HINT = (
    "The link between a paper and a dataset or software record comes from "
    "Scholexplorer, which collects relationships other services report. "
    "Coverage follows those reporters: a paper can reference a dataset "
    "that Scholexplorer never saw, and the relationship wording varies "
    "between providers. Each paper is asked as the nightly wave works "
    "through the corpus, and again a year later, so a link reported in "
    "between appears with the next check, and a link that Scholexplorer "
    "later drops stays listed. A linked record appears on an author's page "
    "only when one of its creators carries an ORCID the record itself "
    "confirms; identifiers that OpenAIRE inferred from co-authorship do "
    "not count."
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
