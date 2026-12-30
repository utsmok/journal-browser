"""OA Forward client, parsers and models.

Public surface: :class:`OaForwardClient` (+ :class:`AgreementPage`), the
registry and page URLs, and the parse functions (plain dicts with the
stored field vocabulary).
"""

from ..core import (
    AccessBlockedError,
    RateLimitedError,
    SourceChangedError,
    TransientFetchError,
    WebsourceError,
)
from .client import (
    BASE_URL,
    INDEX_URL,
    KIND_HTML,
    KIND_REST,
    REST_PAGES_URL,
    OaForwardClient,
    rest_url,
    slug_of,
)
from .models import AgreementPage
from .parse import parse_agreement_json, parse_agreement_page, parse_registry, parse_us_date

__all__ = [
    "BASE_URL",
    "INDEX_URL",
    "KIND_HTML",
    "KIND_REST",
    "REST_PAGES_URL",
    "AccessBlockedError",
    "AgreementPage",
    "OaForwardClient",
    "RateLimitedError",
    "SourceChangedError",
    "TransientFetchError",
    "WebsourceError",
    "parse_agreement_json",
    "parse_agreement_page",
    "parse_registry",
    "parse_us_date",
    "rest_url",
    "slug_of",
]
