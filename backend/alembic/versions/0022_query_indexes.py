"""Indexes for the slow request paths found in the 2026-12-02 query audit.
Each statement's shape and the plan that picked the index are in
.audit/2026-12-02-query-performance/analysis/.

- journals: expression indexes for the three list sorts (the sorted list
  statement is not cached), the publisher grouping key, a plain btree on
  publisher_name for the publisher group lookup, and the two harvest stamps
  the ops status page takes the max of (the journals heap is 709 MB).
- openalex_works: covering index for the venue-scoped gap and chapter
  counts (index-only instead of a heap fetch per work) and for the
  w_id lookups of the orgunit walk. The partial venue index from the
  baseline is dropped: it has the same key columns as the covering index
  and the planner sometimes preferred it, which brought the heap fetches
  back.
- works: covering index for the orgunit walk's work attributes.
- cited_reference_facts: six covering and partial indexes so the facet
  scans run index-only and the median queries read presorted age ranges.
- work_funders, work_pure_authors: covering indexes for the collaboration
  credits and author credits.
- deal_journals: deal_id lookup behind the admin flagged-journals card.
- scimagojr_metrics: max(year) on the ops status page.

Every build runs CONCURRENTLY because the live deploy applies this
migration while the stack is up.

Revision ID: 0022_query_indexes
Revises: 0021_journals_refresh_stamp
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op

revision: str = "0022_query_indexes"
down_revision: str | None = "0021_journals_refresh_stamp"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: CREATE INDEX CONCURRENTLY <name> <rest>; downgrade drops them in reverse.
INDEXES: list[tuple[str, str]] = [
    (
        "ix_journals_title_lower",
        "ON journals (lower(coalesce(title, ''::text)), issn_l)",
    ),
    (
        "ix_journals_publisher_lower",
        "ON journals (lower(coalesce(publisher_name, ''::text)), issn_l)",
    ),
    ("ix_journals_quartile", "ON journals (coalesce(latest_quartile, ''::varchar), issn_l)"),
    (
        "ix_journals_pub_group_key",
        "ON journals (coalesce(nullif(publisher_canonical, ''::text), publisher_name))",
    ),
    ("ix_journals_publisher_name_bt", "ON journals (publisher_name)"),
    ("ix_journals_harvested_at", "ON journals (harvested_at)"),
    ("ix_journals_doaj_harvested_at", "ON journals (doaj_harvested_at)"),
    (
        "ix_openalex_works_inst_venue_cover",
        "ON openalex_works (institution_id, venue_issn_l) "
        "INCLUDE (is_part, parent_works, source, source_type, work_type, year, doi_normalized)",
    ),
    (
        "ix_ou_works_cover",
        "ON openalex_works (institution_id, w_id) "
        "INCLUDE (year, work_type, source_type, doi_normalized, is_part, oa_status)",
    ),
    (
        "ix_ou_pure_works_cover",
        "ON works (institution_id, pure_uuid) "
        "INCLUDE (year, work_type, retired_at, doi_normalized, journal_issn_l, oa_status)",
    ),
    (
        "ix_cited_facts_inst_cited_w",
        "ON cited_reference_facts (institution_id, cited_w_id) "
        "INCLUDE (pure_uuid, cited_is_own, citing_year, is_retracted, is_paratext)",
    ),
    (
        "ix_cited_facts_inst_pub_pure",
        "ON cited_reference_facts (institution_id, top_publisher_id, pure_uuid) "
        "INCLUDE (citing_year, is_retracted, is_paratext)",
    ),
    (
        "ix_cited_facts_inst_pub_cited_w",
        "ON cited_reference_facts (institution_id, top_publisher_id, cited_w_id) "
        "INCLUDE (citing_year, is_retracted, is_paratext)",
    ),
    (
        "ix_cited_facts_inst_pub_age",
        "ON cited_reference_facts (institution_id, top_publisher_id, age_years) "
        "WHERE age_years IS NOT NULL",
    ),
    (
        "ix_cited_facts_inst_sid_pure",
        "ON cited_reference_facts (institution_id, (coalesce(source_id, 'none'::text)), pure_uuid) "
        "INCLUDE (citing_year, is_retracted, is_paratext)",
    ),
    (
        "ix_cited_facts_inst_sid_age",
        "ON cited_reference_facts (institution_id, (coalesce(source_id, 'none'::text)), age_years) "
        "WHERE age_years IS NOT NULL",
    ),
    (
        "collab_work_funders_inst",
        "ON work_funders (institution_id, pure_uuid) "
        "INCLUDE (funder_openalex_id, funder_name, award)",
    ),
    (
        "collab_wpa_inst_work",
        "ON work_pure_authors (institution_id, work_pure_uuid) "
        'INCLUDE (person_uuid, first_names, family_names, "position")',
    ),
    ("ix_deal_journals_deal_id", "ON deal_journals (deal_id)"),
    ("ix_scimagojr_metrics_year", "ON scimagojr_metrics (year)"),
]

#: The baseline's partial venue index; superseded by the covering index.
_BASELINE_VENUE_INDEX = (
    "ix_openalex_works_inst_issn",
    "ON openalex_works (institution_id, venue_issn_l) WHERE venue_issn_l IS NOT NULL",
)


def _create(name: str, rest: str) -> None:
    """CREATE INDEX CONCURRENTLY IF NOT EXISTS, after dropping an invalid
    index of that name: a build that failed on a previous attempt (a
    concurrent harvest, a cancelled deploy) leaves one behind, and IF NOT
    EXISTS would then keep it for good."""
    if not context.is_offline_mode():
        invalid = op.get_bind().scalar(
            sa.text(
                "SELECT NOT i.indisvalid FROM pg_index i"
                " JOIN pg_class c ON c.oid = i.indexrelid"
                " JOIN pg_namespace n ON n.oid = c.relnamespace"
                " WHERE c.relname = :name AND n.nspname = current_schema()"
            ),
            {"name": name},
        )
        if invalid:
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
    op.execute(f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {name} {rest}")


def upgrade() -> None:
    with op.get_context().autocommit_block():
        for name, rest in INDEXES:
            _create(name, rest)
        name, _ = _BASELINE_VENUE_INDEX
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")


def downgrade() -> None:
    with op.get_context().autocommit_block():
        name, rest = _BASELINE_VENUE_INDEX
        _create(name, rest)
        for name, _ in reversed(INDEXES):
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
