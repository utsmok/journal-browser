"""Seed the 20 limitation codes the migration squash dropped.

The squash in ebd210e replaced the incremental history (0002_limitations_seed,
0009_limitations_refresh, 0030_doaj_limitations, 0047_jisc_limitations, ...)
with the 0001 baseline, so fresh installs carried only the baseline's 22
limitations rows while databases harvested on the full history have 42. The
missing rows drive the per-source hints on the public About page and in
routers/journals.py, so a fresh install showed an incomplete picture.

The insert is idempotent: ON CONFLICT (code) DO NOTHING keeps the rows a
filled database already has (including any locally edited hints) instead of
clashing with the primary key. Downgrade deletes exactly these 20 codes, so
it is reversible on a test database; on a filled database it also removes
rows the upgrade did not insert. The severity CHECK comes from the 0001
baseline (ck_limitations_severity), so no constraint changes here.

Revision ID: 0018_limitations_seed
Revises: 0017_journal_ingest_seq
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0018_limitations_seed"
down_revision: str | None = "0017_journal_ingest_seq"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

limitations = sa.table(
    "limitations",
    sa.column("code", sa.Text()),
    sa.column("source", sa.Text()),
    sa.column("scope", sa.Text()),
    sa.column("hint", sa.Text()),
    sa.column("severity", sa.Text()),
    sa.column("url", sa.Text()),
)

# Verbatim from the dropped seeds, including the {window_start} placeholders
# that routers substitute at request time (never formatted here).
MISSING_LIMITATIONS = [
    {
        "code": "corpus-cutoff",
        "source": "project",
        "scope": "search.corpus",
        "hint": (
            "The search lists journals with more than 3 publications since {window_start} "
            "(this institution's statistics window). OpenAlex tracks more journals than "
            "the browser shows; quiet journals stay in the database but out of search and "
            "statistics."
        ),
        "severity": "info",
        "url": "https://openalex.org",
    },
    {
        "code": "crossref-enrichment",
        "source": "crossref",
        "scope": "works.enrichment",
        "hint": (
            "Crossref resolves DOIs that OpenAlex does not return, so more UT works can be "
            "matched to a journal. It contributes metadata for matching only, not extra "
            "counts."
        ),
        "severity": "info",
        "url": "https://www.crossref.org",
    },
    {
        "code": "doaj-apc-declared",
        "source": "doaj",
        "scope": "apc.evidence",
        "hint": (
            "DOAJ APC amounts are publisher-declared list prices in the journal's own "
            "currency, not observed costs; they can differ from OpenAPC payments and "
            "OpenAlex list prices."
        ),
        "severity": "warning",
        "url": "https://doaj.org",
    },
    {
        "code": "doaj-canon",
        "source": "doaj",
        "scope": "journals.oa_model",
        "hint": (
            "The Directory of Open Access Journals is the authoritative registry for gold "
            "and diamond open access: journals listed with a declared article processing "
            "charge count as gold, listed without one as diamond. The DOAJ harvest "
            "overrides OpenAlex's own OA status."
        ),
        "severity": "info",
        "url": "https://doaj.org",
    },
    {
        "code": "institution-affiliation",
        "source": "openalex",
        "scope": "stats.institution",
        "hint": (
            "Institution publication counts rely on OpenAlex authorship affiliations; "
            "works whose affiliation is missing or malformed in OpenAlex are missed."
        ),
        "severity": "info",
        "url": "https://docs.openalex.org/about-the-data/authors",
    },
    {
        "code": "issn-mapping",
        "source": "project",
        "scope": "deals.journals",
        "hint": (
            "Journals are keyed by ISSN-L. Deal-list ISSNs that could not be resolved to a "
            "linking ISSN are flagged for curation instead of being dropped."
        ),
        "severity": "info",
        "url": "https://portal.issn.org/",
    },
    {
        "code": "jct-coverage",
        "source": "jct",
        "scope": "deals.journals",
        "hint": (
            "The deal register is maintained by hand by the library. Journal lists were "
            "built from the owner-reviewed openaccess.nl snapshot and from the cOAlition S "
            "Journal Checker Tool dump, which only covers reviewed Plan S agreements. A "
            "deal can exist without a machine-readable journal list."
        ),
        "severity": "warning",
        "url": "https://journalcheckertool.org/transformative-agreements/",
    },
    {
        "code": "jisc-cc-by-nc-nd",
        "source": "jisc-opf",
        "scope": "journals.green_oa",
        "hint": (
            "Policy text is Jisc content under CC BY-NC-ND 4.0: shown verbatim, never paraphrased."
        ),
        "severity": "info",
        "url": "https://creativecommons.org/licenses/by-nc-nd/4.0/",
    },
    {
        "code": "jisc-policy-currency",
        "source": "jisc-opf",
        "scope": "journals.green_oa",
        "hint": (
            "Publisher self-archiving policies are curated by Jisc Open Policy Finder and "
            "reviewed periodically; always confirm with the publisher before relying on "
            "them."
        ),
        "severity": "info",
        "url": "https://openpolicyfinder.jisc.ac.uk",
    },
    {
        "code": "openaccess-nl-prose",
        "source": "openaccess.nl",
        "scope": "deals.narrative",
        "hint": (
            "Caps, workflow steps, article types and conditions are parsed from "
            "openaccess.nl prose, which changes without notice. The linked deal page is "
            "authoritative."
        ),
        "severity": "warning",
        "url": "https://www.openaccess.nl/en/publishing/publisher-deals",
    },
    {
        "code": "openaire-enrichment",
        "source": "openaire",
        "scope": "works.enrichment",
        "hint": (
            "OpenAIRE supplies alternative records and open access links for individual UT "
            "works during enrichment. It does not change journal-level counts."
        ),
        "severity": "info",
        "url": "https://openaire.eu",
    },
    {
        "code": "openalex-corresponding",
        "source": "openalex",
        "scope": "stats.corresponding",
        "hint": (
            "The corresponding-author split uses OpenAlex authorships.is_corresponding, an "
            "approximation based on author position and affiliation data."
        ),
        "severity": "warning",
        "url": "https://docs.openalex.org/about-the-data/authors",
    },
    {
        "code": "openalex-coverage",
        "source": "openalex",
        "scope": "works.counts",
        "hint": (
            "OpenAlex coverage of publications is near-complete but not exact: very recent "
            "months and small venues may undercount."
        ),
        "severity": "info",
        "url": "https://docs.openalex.org/",
    },
    {
        "code": "openalex-metrics",
        "source": "openalex",
        "scope": "journals.summary_stats",
        "hint": (
            "2yr mean citedness, h-index and i10-index are OpenAlex's native, openly "
            "computed journal metrics. They are not the JCR Impact Factor, CiteScore or "
            "SJR and must not be compared to them directly."
        ),
        "severity": "warning",
        "url": "https://help.openalex.org/hc/en-us/articles/26611033839895",
    },
    {
        "code": "openalex-oa-status",
        "source": "openalex",
        "scope": "works.oa_status",
        "hint": (
            "Gold/hybrid/green/bronze/diamond/closed is OpenAlex's classification. Bronze "
            "means free to read on the publisher site without a detected license; diamond "
            "means a non-APC fully open access venue."
        ),
        "severity": "info",
        "url": "https://help.openalex.org/hc/en-us/articles/24347207191767",
    },
    {
        "code": "openapc-coverage",
        "source": "openapc",
        "scope": "apc.evidence",
        "hint": (
            "OpenAPC records article-level costs as reported by participating "
            "institutions. Absence of rows does not mean zero cost, and amounts reflect "
            "what reporting institutions actually paid."
        ),
        "severity": "warning",
        "url": "https://github.com/OpenAPC/openapc-de",
    },
    {
        "code": "openapc-fallback",
        "source": "openapc",
        "scope": "apc.fallback",
        "hint": (
            "Where a deal states no explicit price, the journal-level figures shown are "
            "aggregates of OpenAPC rows across all reporting institutions, not an "
            "official price list."
        ),
        "severity": "info",
        "url": "https://github.com/OpenAPC/openapc-de",
    },
    {
        "code": "pure-canon-primary",
        "source": "pure",
        "scope": "stats.works",
        "hint": (
            "Publication counts per journal come from Pure, the university's research "
            "information system, and are the primary figure. The OpenAlex institution "
            "filter count is shown as a cross-check and can differ, because OpenAlex "
            "relies on affiliation matching."
        ),
        "severity": "info",
        "url": "https://research.utwente.nl",
    },
    {
        "code": "scimagojr-lag",
        "source": "scimagojr",
        "scope": "journals.sjr",
        "hint": (
            "SJR and quartile come from scimagojr.com (Scopus-based, CC-BY). The latest "
            "available year typically lags one to two years behind."
        ),
        "severity": "info",
        "url": "https://www.scimagojr.com",
    },
    {
        "code": "stats-window",
        "source": "project",
        "scope": "global",
        "hint": (
            "Journal-level statistics and search coverage use publication years "
            "{window_start} and later (this institution's statistics window). The works "
            "corpus itself can include earlier imported publications."
        ),
        "severity": "info",
        "url": "https://openalex.org",
    },
]


def upgrade() -> None:
    op.execute(
        postgresql.insert(limitations)
        .values(MISSING_LIMITATIONS)
        .on_conflict_do_nothing(index_elements=["code"])
    )


def downgrade() -> None:
    codes = [row["code"] for row in MISSING_LIMITATIONS]
    op.execute(limitations.delete().where(limitations.c.code.in_(codes)))
