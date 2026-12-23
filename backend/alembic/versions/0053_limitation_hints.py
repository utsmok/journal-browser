"""Correct five hints on the About page.

Two hints named UT on every institution's page, the deal register is
harvested instead of kept by hand, the Crossref journal records refresh
weekly, and SCImago allows only non-commercial use (the hint said CC-BY).
A hint that was edited in place is left alone.

Revision ID: 0053_limitation_hints
Revises: 0052_homepage_checks
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0053_limitation_hints"
down_revision: str | None = "0052_homepage_checks"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# (code, old hint, new hint)
HINTS = [
    (
        "crossref-enrichment",
        "Crossref resolves DOIs that OpenAlex does not return, so more UT works can be "
        "matched to a journal. It contributes metadata for matching only, not extra "
        "counts.",
        "Crossref resolves DOIs that OpenAlex does not return, so more of the institution's "
        "works can be matched to a journal. It contributes metadata for matching only, not "
        "extra counts.",
    ),
    (
        "openaire-enrichment",
        "OpenAIRE supplies alternative records and open access links for individual UT "
        "works during enrichment. It does not change journal-level counts.",
        "OpenAIRE supplies alternative records and open access links for individual works "
        "during enrichment. It does not change journal-level counts.",
    ),
    (
        "jct-coverage",
        "The deal register is maintained by hand by the library. Journal lists were "
        "built from the owner-reviewed openaccess.nl snapshot and from the cOAlition S "
        "Journal Checker Tool dump, which only covers reviewed Plan S agreements. A "
        "deal can exist without a machine-readable journal list.",
        "Deals are collected every week from openaccess.nl, the cOAlition S Journal Checker "
        "Tool, and the OA Forward registry, and library staff correct them where a source is "
        "wrong. The Journal Checker Tool only covers reviewed Plan S agreements, so a deal "
        "can exist without a machine-readable journal list.",
    ),
    (
        "crossref-journal-scope",
        "Crossref journal records are harvested for deal-covered and recommended journals, "
        "a bounded set refreshed over several nights. Crossref does not know every journal; "
        "DOAJ-only titles have no volume trend or coverage data.",
        "Crossref journal records are harvested every week for deal-covered and recommended "
        "journals only. Crossref does not know every journal; DOAJ-only titles have no "
        "volume trend or coverage data.",
    ),
    (
        "scimagojr-lag",
        "SJR and quartile come from scimagojr.com (Scopus-based, CC-BY). The latest "
        "available year typically lags one to two years behind.",
        "SJR and quartile come from SCImago Journal & Country Rank (scimagojr.com, based on "
        "Scopus) and are used here under CC BY-NC 4.0: non-commercial use only, with "
        "SCImago named as the source. The latest available year typically lags one to two "
        "years behind.",
    ),
]


def _replace(old_index: int, new_index: int) -> None:
    for row in HINTS:
        op.execute(
            sa.text(
                "UPDATE limitations SET hint = :new WHERE code = :code AND hint = :old"
            ).bindparams(code=row[0], old=row[old_index], new=row[new_index])
        )


def upgrade() -> None:
    _replace(1, 2)


def downgrade() -> None:
    _replace(2, 1)
