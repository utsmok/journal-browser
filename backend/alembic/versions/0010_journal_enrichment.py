"""Journal enrichment columns: DOAJ details, Wikidata gap fill, Crossref
journal record, ISO 4 abbreviations.

The DOAJ CSV sweep already downloaded the license, preservation, language,
subject, oa-start, BOAI, and review-process facts and dropped them; the
new doaj_* columns keep them. homepage_url_source and language_source
record which source filled homepage_url and language, because the new
Wikidata pass writes only empty columns. crossref_dois_by_year and
crossref_coverage carry the Crossref journal record for deal-covered and
recommended journals. short_title holds the ISO 4 abbreviation computed
from the ISSN LTWA word table.

Four limitations-registry rows document the caveats the journal page and
the search filters surface. All columns are nullable: NULL keeps meaning
"never harvested for this journal".

Revision ID: 0010_journal_enrichment
Revises: 0009_indexes_and_scimago_clean
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0010_journal_enrichment"
down_revision: str | None = "0009_indexes_and_scimago_clean"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_COLUMNS: list[tuple[str, sa.types.TypeEngine]] = [
    ("doaj_licenses", postgresql.JSONB()),
    ("doaj_persistence", postgresql.JSONB()),
    ("doaj_languages", postgresql.JSONB()),
    ("doaj_subjects", postgresql.JSONB()),
    ("doaj_oa_start", sa.Integer()),
    ("doaj_boai", sa.Boolean()),
    ("doaj_review_process", sa.Text()),
    ("short_title", sa.Text()),
    ("homepage_url_source", sa.Text()),
    ("language_source", sa.Text()),
    ("crossref_dois_by_year", postgresql.JSONB()),
    ("crossref_coverage", postgresql.JSONB()),
    ("crossref_harvested_at", sa.DateTime(timezone=True)),
]

_LIMITATIONS = sa.table(
    "limitations",
    sa.column("code", sa.Text()),
    sa.column("source", sa.Text()),
    sa.column("scope", sa.Text()),
    sa.column("hint", sa.Text()),
    sa.column("severity", sa.Text()),
    sa.column("url", sa.Text()),
)

_ROWS = [
    {
        "code": "doaj-journal-fields",
        "source": "doaj",
        "scope": "journals.license",
        "hint": (
            "DOAJ lists every license a journal publishes under, including "
            "delayed or embargoed variants. The badge shows the first entry, "
            "which is the immediate license when DOAJ orders them that way."
        ),
        "severity": "info",
        "url": "https://doaj.org",
    },
    {
        "code": "wikidata-null-fill",
        "source": "wikidata",
        "scope": "journals.homepage_url",
        "hint": (
            "Wikidata fills a journal's homepage and language only when "
            "another source has not. A value keeps its original source "
            "once set, so Wikidata can never overwrite OpenAlex or DOAJ."
        ),
        "severity": "info",
        "url": "https://www.wikidata.org/wiki/Property:P236",
    },
    {
        "code": "crossref-journal-scope",
        "source": "crossref",
        "scope": "journals.crossref",
        "hint": (
            "Crossref journal records are harvested for deal-covered and "
            "recommended journals, a bounded set refreshed over several "
            "nights. Crossref does not know every journal; DOAJ-only "
            "titles have no volume trend or coverage data."
        ),
        "severity": "info",
        "url": "https://www.crossref.org",
    },
    {
        "code": "ltwa-approximate",
        "source": "issn ltwa",
        "scope": "journals.short_title",
        "hint": (
            "ISO 4 abbreviations are computed from the ISSN LTWA word "
            "table and can be wrong for unusual titles. They are shown as "
            "secondary text only; the full title stays authoritative."
        ),
        "severity": "info",
        "url": "https://www.issn.org/2-resources/3-multi-sector/ltwa",
    },
]


def upgrade() -> None:
    for name, type_ in _COLUMNS:
        op.add_column("journals", sa.Column(name, type_, nullable=True))
    op.bulk_insert(_LIMITATIONS, _ROWS)


def downgrade() -> None:
    op.execute(
        "DELETE FROM limitations WHERE code IN ('doaj-journal-fields', "
        "'wikidata-null-fill', 'crossref-journal-scope', 'ltwa-approximate')"
    )
    for name, _type in reversed(_COLUMNS):
        op.drop_column("journals", name)
