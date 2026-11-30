"""Merge the seven 0010 migrations that add the bibliofabric 0.10 sources.

Each 0010 migration branched from 0009 so that the slices could be built in
parallel. This revision joins them into one head and changes no schema.

Revision ID: 0011_merge_bibliofabric_sources
Revises: 0010_author_orcid_evidence, 0010_funding_awards, 0010_journal_enrichment,
    0010_registry_ids, 0010_research_outputs, 0010_semantic_search, 0010_work_signals
"""

from collections.abc import Sequence

revision: str = "0011_merge_bibliofabric_sources"
down_revision: str | Sequence[str] | None = (
    "0010_author_orcid_evidence",
    "0010_funding_awards",
    "0010_journal_enrichment",
    "0010_registry_ids",
    "0010_research_outputs",
    "0010_semantic_search",
    "0010_work_signals",
)
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
