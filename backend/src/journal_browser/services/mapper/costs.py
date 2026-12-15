"""OpenAlex call classification and pricing for the mapper request log.

Static defaults below were read from OpenAlex's rate_limit() endpoint
(``endpoint_costs_usd``) on 2026-12-15. ``update_prices`` refreshes them
from a fresh rate_limit() answer; call it at most once per day (the
usage endpoint does, when it already fetched rate_limit()).

Every other source costs nothing through this classifier (DataCite,
Crossref, Europe PMC, ... are free metadata APIs; the OpenAIRE registered
client is free).
"""

import re
from collections.abc import Mapping
from datetime import UTC, datetime
from urllib.parse import parse_qsl, urlsplit

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...models import MapperRequest

#: call_class -> USD, from OpenAlex rate_limit().endpoint_costs_usd.
PRICES: dict[str, float] = {
    "single": 0.0,
    "autocomplete": 0.0,
    "filter": 0.0001,  # filter-only list pages ("list")
    "group_by": 0.0001,
    "search": 0.001,
    "semantic": 0.001,
    "text": 0.01,
    "content": 0.01,
    "other": 0.0,
}
#: Added to search when the rerank flag rides along ("rerank_extra").
RERANK_EXTRA_USD = 0.001

REQUEST_CLASSES = tuple(PRICES)


def update_prices(endpoint_costs: Mapping[str, float]) -> None:
    """Adopt prices from rate_limit().endpoint_costs_usd
    ({singleton, list, search, search_rerank, rerank_extra, content,
    semantic, text, ...}). Unknown keys are ignored so a renamed entry
    cannot zero out classification."""
    mapping = {
        "singleton": "single",
        "list": "filter",
        "search": "search",
        "semantic": "semantic",
        "content": "content",
        "text": "text",
    }
    for old, new in mapping.items():
        if old in endpoint_costs:
            PRICES[new] = float(endpoint_costs[old])
    if "rerank_extra" in endpoint_costs:
        global RERANK_EXTRA_USD
        RERANK_EXTRA_USD = float(endpoint_costs["rerank_extra"])


def price(calls: Mapping[str, int]) -> float:
    """The USD cost of a planned call mix, e.g. price({"search": 3})."""
    return round(sum(PRICES.get(cls, 0.0) * n for cls, n in calls.items()), 6)


def classify(source: str, method: str, url: str) -> tuple[str, float]:
    """(call_class, cost_usd) for one logged request URL. OpenAlex is
    priced by shape: a singleton GET (path ends in an entity id) is free,
    search costs the most, filter-only lists and group_by are cheap,
    autocomplete is free. Non-OpenAlex sources classify as "other" at 0."""
    if source != "openalex":
        return ("other", 0.0)
    parts = urlsplit(url)
    path = parts.path.rstrip("/")
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    # The id segment follows the entity collection name; a DOI id itself
    # contains slashes, so rsplit on "/" would cut it apart.
    segment = _id_segment(path)

    cost = 0.0
    if path.endswith("/autocomplete"):
        call_class = "autocomplete"
    elif path.endswith("/text"):
        call_class = "text"
        cost = PRICES["text"]
    elif "/content" in path:
        call_class = "content"
        cost = PRICES["content"]
    elif segment is not None and _looks_like_id(segment):
        call_class = "single"
    elif "search.semantic" in query:
        call_class = "semantic"
        cost = PRICES["semantic"]
    elif (
        "search" in query
        or any(name.startswith("search.") for name in query)
        or ".search" in query.get("filter", "")
    ):
        # A search filter (title_and_abstract.search:x) is billed as a
        # search: checked against rate_limit() on 2026-12-15.
        call_class = "search"
        cost = PRICES["search"]
    elif any(name == "group_by" or name.startswith("group_by.") for name in query):
        call_class = "group_by"
        cost = PRICES["group_by"]
    elif any(name == "filter" or name.startswith("filter.") for name in query):
        call_class = "filter"
        cost = PRICES["filter"]
    else:
        call_class = "other"
    if query.get("rerank", "").lower() in {"true", "1", "yes"} and call_class == "search":
        cost += RERANK_EXTRA_USD
    return (call_class, round(cost, 6))


_ID_SEGMENT_RE = re.compile(
    r"/(?:works|authors|institutions|sources|topics|publishers|funders|licenses|keywords)/(.+)$"
)


def _id_segment(path: str) -> str | None:
    """Everything after the entity collection name, or None for bare
    resource paths (/works, /works?filter=...)."""
    match = _ID_SEGMENT_RE.search(path)
    return match.group(1) if match else None


def _looks_like_id(last: str) -> bool:
    """/works/W123..., /works/doi:10.1234/x, /authors/A5... and raw
    https-encoded ids are singleton fetches; bare resource names
    (/works, /authors) are not."""
    if not last or "=" in last or "@" in last:
        return False
    decoded = last.replace("%3A", ":").replace("%3a", ":").replace("%2F", "/").replace("%2f", "/")
    if "://" in decoded or decoded.startswith("doi:") or decoded.startswith("mag:"):
        return True
    return (
        len(decoded) >= 2
        and decoded[0].isalpha()
        and decoded[0].isupper()
        and decoded[1:].isdigit()
    )


async def spent_today(session: AsyncSession, project_id: str) -> float:
    """USD the project's server-side calls drew since 00:00 UTC today.
    User-key calls ('user') never count: they draw the user's own budget."""
    start = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    total = await session.scalar(
        select(func.sum(MapperRequest.cost_usd)).where(
            MapperRequest.project_id == project_id,
            MapperRequest.created_at >= start,
            MapperRequest.credential != "user",
        )
    )
    return float(total or 0.0)
