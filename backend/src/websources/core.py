"""The websources module contract: document refs, fetched payloads, the
fetcher protocol and the two module errors (web-sources plan 3.3).

Storing ETag and Last-Modified needs new ``raw_files`` columns; the fields
are carried here now, and the migration is not part of the first phase.
"""

from dataclasses import dataclass
from datetime import datetime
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


class TransientFetchError(WebsourceError):
    """A temporary upstream outage (HTTP 5xx)."""
