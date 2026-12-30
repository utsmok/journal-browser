"""openaccess.nl client: the URLs and the crawl order, network work only.

Parsing lives in :mod:`websources.openaccessnl.parse`, models in
:mod:`websources.openaccessnl.models`. The caller injects a ``Fetcher``
(journal-browser lands every page before it is parsed, web-sources plan
3.4; tests read fixture files), so this module never opens a connection
itself and never sees the database.

Crawl and error policy:

- overview first; a fetch or parse failure there fails the run (the site
  renamed its views fields once; a silent empty crawl must not look like
  "no deals today").
- one fetch/parse failure on a publisher page fails the run too
  (web-sources plan 4.1: drift fails the step before rows are written).
  The page is already in the landing store at that point, so the repair
  loop has it.
- one deal page failing is isolated: the failure is recorded in the
  snapshot and the other deals continue (the old per-deal tolerance). A
  bot wall is the exception: it fails the run immediately instead of
  hammering the remaining pages.
"""

import logging
from dataclasses import dataclass, field
from urllib.parse import urljoin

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
from .models import Deal, DealListing, Publisher
from .parse import parse_deal_page, parse_overview, parse_publisher_page

logger = logging.getLogger(__name__)

BASE_URL = "https://www.openaccess.nl"
OVERVIEW_URL = f"{BASE_URL}/en/publishing/publisher-deals"

_CHALLENGE_SNIPPET = b"Just a moment"


@dataclass
class Snapshot:
    """One crawl: publishers whose pages parsed, their deals, and the
    per-deal failures the harvest should record."""

    publishers: list[Publisher] = field(default_factory=list)
    deals: list[Deal] = field(default_factory=list)
    failures: list[dict[str, str]] = field(default_factory=list)


def _decode(payload: RawPayload) -> str:
    return payload.body.decode("utf-8", errors="replace")


def _require_ok(payload: RawPayload) -> None:
    """Map a non-200 answer onto the module errors (web-sources plan 4.1)."""
    if payload.status == 403 or payload.cf_mitigated or _CHALLENGE_SNIPPET in payload.body[:4096]:
        raise AccessBlockedError(f"openaccess.nl blocked the fetch of {payload.ref.url}")
    if payload.status == 429:
        raise RateLimitedError(
            f"openaccess.nl rate-limited the fetch of {payload.ref.url}",
            retry_after=retry_after_from_headers(payload.headers),
        )
    if 500 <= payload.status < 600:
        raise TransientFetchError(
            f"openaccess.nl answered HTTP {payload.status} for {payload.ref.url}"
        )
    if payload.status != 200:
        raise SourceChangedError(
            f"openaccess.nl answered HTTP {payload.status} for {payload.ref.url}"
        )


class OpenAccessNlClient:
    """Crawls overview -> publisher pages -> deal pages, strictly
    sequentially (one request at a time; politeness)."""

    def __init__(self, fetch: Fetcher) -> None:
        self._fetch = fetch

    async def __aenter__(self) -> "OpenAccessNlClient":
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        return None  # the client holds no resources of its own

    def _ref(self, url: str, key: str, kind: str) -> ResourceRef:
        return ResourceRef(url=url, key=key, kind=kind)

    async def collect(self, limit: int | None = None) -> Snapshot:
        """Crawl the site and return every publisher and deal it states.

        ``limit`` caps the number of publisher pages (and so the deals);
        a limited crawl is for manual sampling, never for the nightly."""
        overview = await self._fetch(self._ref(OVERVIEW_URL, "overview", "overview"))
        _require_ok(overview)
        rows = parse_overview(_decode(overview))
        # Current pane first, then archive-only publishers (cheap: same
        # crawl). Slugs can appear in both panes — keep the first (current)
        # entry.
        pubs: dict[str, Publisher] = {}
        for row in rows:
            pubs.setdefault(row["slug"], Publisher(**row))
        selected = list(pubs.values())
        if limit is not None:
            selected = selected[:limit]

        snapshot = Snapshot()
        for pub in selected:
            publisher_url = f"{BASE_URL}/en/publisher/{pub.slug}"
            payload = await self._fetch(self._ref(publisher_url, pub.slug, "publisher"))
            _require_ok(payload)
            listings = parse_publisher_page(_decode(payload))
            snapshot.publishers.append(pub)
            for item in listings:
                listing = DealListing(publisher_slug=pub.slug, **item)
                deal_url = urljoin(BASE_URL, listing.deal_path)
                deal_pk = listing.deal_path.rstrip("/").rsplit("/", 1)[-1]
                try:
                    deal_payload = await self._fetch(self._ref(deal_url, deal_pk, "deal"))
                    _require_ok(deal_payload)
                    page = parse_deal_page(_decode(deal_payload), deal_url)
                except AccessBlockedError:
                    raise
                except Exception as exc:
                    snapshot.failures.append({"source_pk": deal_pk, "reason": f"deal page: {exc}"})
                    continue
                snapshot.deals.append(
                    Deal(
                        publisher_slug=pub.slug,
                        source_pk=deal_pk,
                        duration_text=listing.duration_text,
                        start_year=listing.start_year,
                        end_year=listing.end_year,
                        per_year_oa_counts=listing.per_year_oa_counts,
                        status=listing.status,
                        url=page["url"],
                        openaccess_nl_url=page["openaccess_nl_url"],
                        summary=page["summary"],
                        conditions_text=page["conditions_text"],
                        workflow_text=page["workflow_text"],
                        article_types_text=page["article_types_text"],
                        cap_text=page["cap_text"],
                        cap_numbers=page["cap_numbers"],
                        contract_url=page["contract_url"],
                        curation_reasons=page["curation_reasons"],
                    )
                )
        return snapshot
