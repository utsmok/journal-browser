"""OA Forward client: the registry index and the agreement pages, network
work only.

The registry is a published Google Sheet (CSV). Each agreement has one
WordPress page; the site exposes the WordPress REST API, and this client
reads the page through the route by slug (web-sources plan 6.2) instead
of fetching the rendered page. When the REST route answers with an error,
an empty list or a body without ``content.rendered``, the client fetches
the HTML page instead — both payloads carry the same table and go through
the same parser, so the fallback costs one URL and keeps working when the
route is switched off.

Parsing lives in :mod:`websources.oaforward.parse`, models in
:mod:`websources.oaforward.models`. The caller injects a ``Fetcher``
(journal-browser lands every document before it is parsed, web-sources
plan 3.4; tests read fixture files), so this module never opens a
connection itself and never sees the database.

Error policy: an unusable REST answer silently falls back to the HTML
page; the HTML fallback maps a non-200 onto ``SourceChangedError`` and a
bot wall onto ``AccessBlockedError``, which fails the run.
"""

import logging
from urllib.parse import quote, urlparse

from ..core import (
    AccessBlockedError,
    Fetcher,
    RateLimitedError,
    RawPayload,
    ResourceRef,
    SourceChangedError,
    TransientFetchError,
    retry_after_from_headers,
)
from .models import AgreementPage
from .parse import parse_agreement_json

logger = logging.getLogger(__name__)

BASE_URL = "https://oaforward.org"
#: The published registry sheet (one CSV; the address is hardcoded upstream).
INDEX_URL = (
    "https://docs.google.com/spreadsheets/d/e/"
    "2PACX-1vQWVZX-8YWfPcMoOHU3WNzutKrNwMhQ3JXNHhMmkOwP7VSyosKNoinzb2shRHfWwP-FRkVEtdhGUllS"
    "/pub?output=csv"
)
#: The WordPress REST collection; agreement pages are children of page 724.
REST_PAGES_URL = f"{BASE_URL}/wp-json/wp/v2/pages"

#: Landing entity types (raw_files.entity_type): the REST JSON lands apart
#: from the HTML page, so parity runs can tell the two routes apart.
KIND_REST = "agreement-json"
KIND_HTML = "agreement"

_CHALLENGE_SNIPPET = b"Just a moment"


def slug_of(page_url: str) -> str:
    """The WordPress slug: an agreement page URL's last path segment."""
    path = urlparse(page_url.strip()).path.rstrip("/")
    return path.rsplit("/", 1)[-1]


def rest_url(slug: str) -> str:
    """The REST route that answers the page object for a slug."""
    return f"{REST_PAGES_URL}?slug={quote(slug)}"


def _require_ok(payload: RawPayload) -> None:
    """Map a non-200 answer onto the module errors (web-sources plan 4.1)."""
    if payload.status == 403 or payload.cf_mitigated or _CHALLENGE_SNIPPET in payload.body[:4096]:
        raise AccessBlockedError(f"oaforward.org blocked the fetch of {payload.ref.url}")
    if payload.status == 429:
        raise RateLimitedError(
            f"oaforward.org rate-limited the fetch of {payload.ref.url}",
            retry_after=retry_after_from_headers(payload.headers),
        )
    if 500 <= payload.status < 600:
        raise TransientFetchError(
            f"oaforward.org answered HTTP {payload.status} for {payload.ref.url}"
        )
    if payload.status != 200:
        raise SourceChangedError(
            f"oaforward.org answered HTTP {payload.status} for {payload.ref.url}"
        )


def _rest_html(payload: RawPayload) -> str | None:
    """The rendered page HTML when the REST answer carries it; None when
    the route answered with an error or a body without rendered content,
    which sends the caller to the HTML page (web-sources plan 6.2). A
    blocked route is not a missing route: it raises."""
    if payload.status == 403 or payload.cf_mitigated or _CHALLENGE_SNIPPET in payload.body[:4096]:
        raise AccessBlockedError(f"oaforward.org blocked the fetch of {payload.ref.url}")
    if payload.status != 200:
        return None
    return parse_agreement_json(payload.body)


class OaForwardClient:
    """Fetches agreement pages, REST route first, HTML page as fallback;
    one request at a time (politeness)."""

    def __init__(self, fetch: Fetcher) -> None:
        self._fetch = fetch

    async def __aenter__(self) -> "OaForwardClient":
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        return None  # the client holds no resources of its own

    async def fetch_agreement(self, esac_id: str, page_url: str) -> AgreementPage:
        """Fetch one agreement page and return the HTML both routes carry.

        The REST answer must be a page object with rendered content; a
        blocked route raises instead of falling back (a challenge is an
        access wall, not a missing route). The HTML fallback fetch raises
        on failure: the page is the last chance to read the terms."""
        rest = ResourceRef(url=rest_url(slug_of(page_url)), key=esac_id, kind=KIND_REST)
        try:
            payload = await self._fetch(rest)
            html = _rest_html(payload)
        except AccessBlockedError:
            raise
        except Exception:
            logger.warning("oaforward REST route failed for %s; falling back to HTML", rest.url)
            html = None
        if html is not None:
            return AgreementPage(esac_id=esac_id, url=page_url, kind="rest", html=html)

        page = ResourceRef(url=page_url, key=esac_id, kind=KIND_HTML)
        payload = await self._fetch(page)
        _require_ok(payload)
        return AgreementPage(
            esac_id=esac_id,
            url=page_url,
            kind="html",
            html=payload.body.decode("utf-8", errors="replace"),
        )
