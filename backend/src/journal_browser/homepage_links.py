"""Link states of journal homepages, read from the stored link checks.

harvest/homepage_links.py checks the homepages; fusion (harvest) and the
public discrepancy page (services) read the states this module derives.
"""

from collections.abc import Iterable
from enum import StrEnum

from bibliocanon.record import SourceRecord
from bibliocanon.rules import site_key, url_key
from sqlalchemy import select
from sqlalchemy.engine import Connection

from .models import HomepageCheck

DEAD_STATUSES = frozenset({404, 410})
CONNECT_ERROR = "connect"


class LinkState(StrEnum):
    DEAD = "dead"
    MOVED = "moved"


def site_of(url: str) -> str:
    """The site a URL is on: ``https://link.springer.com/x`` -> ``springer.com``."""
    return site_key(url_key(url).split("/", 1)[0].split(":", 1)[0])


def _brand(url: str) -> str:
    return site_of(url).split(".", 1)[0]


def link_state(
    url: str, status: int | None, final_url: str | None, error: str | None
) -> LinkState | None:
    """What one stored check says about ``url``; None when it cannot tell."""
    if error == CONNECT_ERROR or status in DEAD_STATUSES:
        return LinkState.DEAD
    if final_url is not None and _brand(final_url) != _brand(url):
        return LinkState.MOVED
    return None


def _homepages(records: Iterable[SourceRecord | None]) -> set[str]:
    return {
        homepage
        for record in records
        if record is not None and (homepage := getattr(record.facts, "homepage", None))
    }


def link_states(conn: Connection, records: Iterable[SourceRecord | None]) -> dict[str, LinkState]:
    """The dead and moved homepages among ``records``, keyed on the URL."""
    urls = _homepages(records)
    if not urls:
        return {}
    # Columns, not the entity: on a Core Connection, scalars() yields only the url.
    rows = conn.execute(
        select(
            HomepageCheck.url, HomepageCheck.status, HomepageCheck.final_url, HomepageCheck.error
        ).where(HomepageCheck.url.in_(urls))
    )
    return {
        row.url: state
        for row in rows
        if (state := link_state(row.url, row.status, row.final_url, row.error)) is not None
    }
