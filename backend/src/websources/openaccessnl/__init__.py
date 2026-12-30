"""openaccess.nl client, parsers and models.

Public surface: :class:`OpenAccessNlClient` (+ :class:`Snapshot`),
the frozen models :class:`Publisher`, :class:`DealListing`, :class:`Deal`,
and the parse functions (plain dicts with the stored field vocabulary).
"""

from ..core import (
    AccessBlockedError,
    RateLimitedError,
    SourceChangedError,
    TransientFetchError,
    WebsourceError,
)
from .client import BASE_URL, OVERVIEW_URL, OpenAccessNlClient, Snapshot
from .models import Deal, DealListing, Publisher
from .parse import (
    parse_deal_page,
    parse_duration,
    parse_overview,
    parse_publisher_page,
)

__all__ = [
    "BASE_URL",
    "OVERVIEW_URL",
    "AccessBlockedError",
    "Deal",
    "DealListing",
    "OpenAccessNlClient",
    "Publisher",
    "RateLimitedError",
    "Snapshot",
    "SourceChangedError",
    "TransientFetchError",
    "WebsourceError",
    "parse_deal_page",
    "parse_duration",
    "parse_overview",
    "parse_publisher_page",
]
