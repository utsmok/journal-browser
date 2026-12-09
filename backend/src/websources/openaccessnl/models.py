"""The facts openaccess.nl publishes, typed (web-sources plan 3.2).

Field names follow the harvest's stored vocabulary so the move changes no
stored value. ``Deal`` carries a deal page's payload merged with the
listing facts its publisher page states, because one crawled deal becomes
one deals row.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Publisher:
    """One overview row: a publisher and the deal duration its row shows.

    ``status`` is the pane the row sits in ("current" or "archive"); a
    slug can appear in both panes with different durations."""

    slug: str
    name: str
    duration_text: str | None
    status: str


@dataclass(frozen=True)
class DealListing:
    """One licence-data-item block: a historical deal of one publisher,
    as the publisher page lists it."""

    publisher_slug: str
    duration_text: str
    start_year: int | None
    end_year: int | None
    per_year_oa_counts: dict[str, int] | None
    status: str
    deal_path: str


@dataclass(frozen=True)
class Deal:
    """One deal page, merged with its listing facts. ``source_pk`` is the
    page slug (the raw_files/source_records key); ``url`` and
    ``openaccess_nl_url`` are the same address today. Gaps the page leaves
    are not fabricated: they are ``None`` plus an entry in
    ``curation_reasons``."""

    publisher_slug: str
    source_pk: str
    duration_text: str | None
    start_year: int | None
    end_year: int | None
    per_year_oa_counts: dict[str, int] | None
    status: str | None
    url: str
    openaccess_nl_url: str
    summary: str | None
    conditions_text: str | None
    workflow_text: str | None
    article_types_text: str | None
    cap_text: str | None
    cap_numbers: dict[str, int] | None
    contract_url: str | None
    curation_reasons: list[str]
