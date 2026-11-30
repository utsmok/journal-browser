"""Registry ids: ISSN Portal deal-ISSN resolution and publisher ROR ids.

Two additions, both keyed on the same idea: link rows to their registry
record and say how the link was made.

- publishers gains ROR columns (ror_id plus the match method, the match
  time, and the country/type facts copied from the ROR record at match
  time, so the page needs no live ROR call).
- The limitations registry gains the two caveats the new SourceNote
  popups cite: "issn-portal" for deal journal links the ISSN Portal
  resolved, and "ror-match" for publisher ROR links.

Revision ID: 0010_registry_ids
Revises: 0009_indexes_and_scimago_clean
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0010_registry_ids"
down_revision: str | None = "0009_indexes_and_scimago_clean"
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

NEW_LIMITATIONS = [
    {
        "code": "issn-portal",
        "source": "issn_portal",
        "scope": "deals.coverage",
        "hint": (
            "Some deal journal lists publish ISSNs that OpenAlex does not know. For those, "
            "the ISSN Portal resolves the list ISSN to its ISSN-L, and the journal link is "
            "built from that. The Portal also resolves cancelled ISSNs, the old identifiers "
            "of a renamed journal, to the journal it became. A list ISSN that the Portal "
            "also does not know stays flagged for curation."
        ),
        "severity": "info",
        "url": "https://portal.issn.org",
    },
    {
        "code": "ror-match",
        "source": "ror",
        "scope": "publishers.detail",
        "hint": (
            "The publisher's ROR link is resolved from the registry ids (ROR, Wikidata, "
            "GRID) that the OpenAlex publisher record carries, and the record is looked up "
            "in ROR to confirm it. A publisher whose OpenAlex record carries no registry id "
            "gets no link: name-only matches are kept out until a person reviews them, "
            "because publisher names are not unique."
        ),
        "severity": "info",
        "url": "https://ror.org",
    },
]


def upgrade() -> None:
    op.add_column("publishers", sa.Column("ror_id", sa.Text(), nullable=True))
    op.add_column("publishers", sa.Column("ror_match_method", sa.Text(), nullable=True))
    op.create_check_constraint(
        "ck_publishers_ror_match_method",
        "publishers",
        "ror_match_method IN ('external_id', 'reviewed_name')",
    )
    op.add_column("publishers", sa.Column("ror_matched_at", sa.DateTime(timezone=True)))
    op.add_column("publishers", sa.Column("ror_country_code", sa.Text(), nullable=True))
    op.add_column("publishers", sa.Column("ror_country_name", sa.Text(), nullable=True))
    op.add_column("publishers", sa.Column("ror_types", postgresql.JSONB(), nullable=True))
    op.bulk_insert(limitations, NEW_LIMITATIONS)


def downgrade() -> None:
    op.execute("DELETE FROM limitations WHERE code IN ('issn-portal', 'ror-match')")
    op.drop_column("publishers", "ror_types")
    op.drop_column("publishers", "ror_country_name")
    op.drop_column("publishers", "ror_country_code")
    op.drop_column("publishers", "ror_matched_at")
    op.drop_constraint("ck_publishers_ror_match_method", "publishers", type_="check")
    op.drop_column("publishers", "ror_match_method")
    op.drop_column("publishers", "ror_id")
