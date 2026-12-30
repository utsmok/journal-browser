"""The websources module contract: document refs, fetched payloads, the
fetcher protocol and the two module errors (web-sources plan 3.3).

Storing ETag and Last-Modified needs new ``raw_files`` columns; the fields
are carried here now, and the migration is not part of the first phase.
"""

import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Protocol


@dataclass(frozen=True)
class ResourceRef:
    """One document to fetch. ``key`` is its stable id (lands in
    raw_files.source_pk); ``kind`` is the document type (lands in
    raw_files.entity_type)."""

    url: str
    key: str
    kind: str


@dataclass(frozen=True)
class RawPayload:
    """The fetched bytes plus what the transport knew about them."""

    ref: ResourceRef
    body: bytes
    status: int
    content_type: str | None
    etag: str | None
    last_modified: str | None
    fetched_at: datetime
    # Response headers the parser may need beyond etag/last-modified
    # (aipolicy reads the tdm-reservation / tdm-policy pair); None when
    # the transport did not keep them.
    headers: dict[str, str] | None = None
    cf_mitigated: bool = False


class Fetcher(Protocol):
    """Anything async-callable with a ResourceRef that returns a RawPayload.

    journal-browser injects a fetcher that saves every document to the
    landing store before it is parsed; tests inject one that reads fixture
    files, so no test needs the network.
    """

    async def __call__(self, ref: ResourceRef) -> RawPayload: ...


class WebsourceError(Exception):
    """Base class for web-source failures."""


class SourceChangedError(WebsourceError):
    """A required page element is gone: the site changed format."""


class AccessBlockedError(WebsourceError):
    """A bot wall answered: a challenge page, a captcha, or a 403 with
    ``cf-mitigated: challenge``."""


class RateLimitedError(WebsourceError):
    """The remote host answered HTTP 429 Too Many Requests."""

    def __init__(self, message: str = "", *, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class TransientFetchError(WebsourceError):
    """A temporary upstream outage or transport failure (HTTP 5xx, timeout)."""


def parse_retry_after(value: str | None, *, now: datetime | None = None) -> float | None:
    """Parse an HTTP ``Retry-After`` header (delta-seconds or HTTP-date) into seconds.

    Returns ``None`` when ``value`` is missing or unparseable; negative values
    or past dates are clamped to ``0.0``.
    """
    if not value:
        return None
    stripped = value.strip()
    if not stripped:
        return None
    try:
        seconds = float(stripped)
    except ValueError:
        pass
    else:
        if not math.isfinite(seconds):
            return None
        return max(0.0, seconds)
    try:
        dt = parsedate_to_datetime(stripped)
    except (TypeError, ValueError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    ref_now = now if now is not None else datetime.now(UTC)
    return max(0.0, (dt - ref_now).total_seconds())


def retry_after_from_headers(
    headers: Mapping[str, str] | None, *, now: datetime | None = None
) -> float | None:
    """Extract and parse ``Retry-After`` from a header mapping (case-insensitive)."""
    if not headers:
        return None
    for key, val in headers.items():
        if key.lower() == "retry-after":
            return parse_retry_after(val, now=now)
    return None
