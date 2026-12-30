"""people.utwente.nl client: the JSON-RPC search and the profile and
photo fetches, network work only.

Parsing lives in :mod:`websources.peopleutwente.parse`. The caller
injects the ``httpx.AsyncClient`` (the harvest builds one with the
shared timeout and runs ``CONCURRENCY`` author pipelines through it;
tests inject ``httpx.MockTransport``), so this module never opens a
connection itself and never sees the database or the settings.

Error policy (web-sources plan 4.1):

- transport failures and plain non-200 answers stay per-document soft —
  logged, ``[]``/``None``. One flaky request must not fail an author
  that the next run's ``--retry-missed`` would still match; a search
  failure lands as a 'missed' row.
- a bot-wall answer (403, or a challenge body however the status code
  reads) raises :class:`AccessBlockedError` instead of looking like a
  directory miss.
- a response whose shape no longer matches (a non-JSON body, or no
  ``result.resultshtml`` field) raises :class:`SourceChangedError`:
  drift must not look like a directory miss. A profile page that lost
  its ``h1`` raises from the parser for the same reason.
"""

import logging
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlparse

import httpx

from ..core import (
    AccessBlockedError,
    RateLimitedError,
    SourceChangedError,
    retry_after_from_headers,
)
from ..retry import request_with_retry, stream_with_retry
from .models import PersonProfile, PersonTile
from .parse import PEOPLE_BASE_URL, parse_profile, parse_tiles, sniff_image

logger = logging.getLogger(__name__)

# The URL constants are defined in parse.py next to their only parser
# consumers (importing them here from parse keeps one definition); they
# belong to this module's public surface.
RPC_URL = PEOPLE_BASE_URL + "wh_services/utwente_ppp/rpc/"

_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"

#: Portrait cap (avatar budget).
MAX_AVATAR_BYTES = 1_000_000

_CHALLENGE_SNIPPET = b"Just a moment"


def _is_blocked(resp: httpx.Response) -> bool:
    return (
        resp.status_code == 403
        or resp.headers.get("cf-mitigated", "").lower() == "challenge"
        or _CHALLENGE_SNIPPET in resp.content[:4096]
    )


def _allowed_photo_url(url: str) -> bool:
    parsed = urlparse(url)
    host = parsed.hostname or ""
    return parsed.scheme == "https" and host.endswith(".utwente.nl")


async def rpc_search(client: httpx.AsyncClient, query: str) -> list[PersonTile]:
    """One SearchPersons RPC call -> parsed :class:`PersonTile` list; ``[]``
    on a transport failure or a plain non-200 answer (a soft miss the next
    run retries), the typed errors on a wall, rate limit, or shape change."""
    try:
        resp = await request_with_retry(
            lambda: client.post(
                RPC_URL,
                headers={"accept": "application/json", "user-agent": _UA},
                json={
                    "id": 1,
                    "method": "SearchPersons",
                    "params": [{"query": query, "page": 0, "resultsperpage": 10, "langcode": "en"}],
                },
            )
        )
    except httpx.HTTPError as exc:
        logger.warning("people-utwente: search failed for %r: %s", query, exc)
        return []
    if _is_blocked(resp):
        raise AccessBlockedError(f"people.utwente.nl blocked the search for {query!r}")
    if resp.status_code == 429:
        raise RateLimitedError(
            f"people.utwente.nl rate-limited the search for {query!r}",
            retry_after=retry_after_from_headers(resp.headers),
        )
    if resp.status_code != 200:
        logger.warning("people-utwente: search HTTP %s for %r", resp.status_code, query)
        return []
    try:
        payload = resp.json()
    except ValueError as exc:
        raise SourceChangedError(
            f"SearchPersons answered a non-JSON body for {query!r} ({exc})"
        ) from exc
    result = payload.get("result") if isinstance(payload, dict) else None
    if not isinstance(result, dict) or result.get("resultshtml") is None:
        top_keys = sorted(payload) if isinstance(payload, dict) else type(payload).__name__
        raise SourceChangedError(
            f"SearchPersons response shape changed (top-level keys {top_keys})"
        )
    return parse_tiles(str(result["resultshtml"]))


async def fetch_profile(
    client: httpx.AsyncClient, tile: PersonTile | Mapping[str, Any]
) -> PersonProfile | None:
    """Scrape one candidate's profile page; ``None`` on a transport
    failure or a plain non-200 answer (the next candidate is tried). A
    wall raises :class:`AccessBlockedError`; exhausted HTTP 429 raises
    :class:`RateLimitedError`; parse drift raises :class:`SourceChangedError`."""
    tile_url = tile.url if isinstance(tile, PersonTile) else str(tile["url"])
    try:
        resp = await request_with_retry(
            lambda: client.get(
                tile_url, headers={"accept": "text/html", "user-agent": _UA}, follow_redirects=True
            )
        )
    except httpx.HTTPError as exc:
        logger.warning("people-utwente: profile fetch failed for %s: %s", tile_url, exc)
        return None
    if _is_blocked(resp):
        raise AccessBlockedError(f"people.utwente.nl blocked the profile fetch of {tile_url}")
    if resp.status_code == 429:
        raise RateLimitedError(
            f"people.utwente.nl rate-limited the profile fetch of {tile_url}",
            retry_after=retry_after_from_headers(resp.headers),
        )
    if resp.status_code != 200:
        logger.warning("people-utwente: profile HTTP %s for %s", resp.status_code, tile_url)
        return None
    return parse_profile(resp.text, tile)


async def fetch_photo(client: httpx.AsyncClient, photo_url: str) -> tuple[bytes, str] | None:
    """Download + validate a portrait: *.utwente.nl over https only (checked
    before and after redirects), ≤1 MB streamed, magic-sniffed PNG/JPEG/AVIF
    (the directory serves AVIF). Exhausted HTTP 429 raises
    :class:`RateLimitedError`; other rejections are soft ``None``."""
    if not _allowed_photo_url(photo_url):
        logger.warning("people-utwente: photo url rejected (%s)", photo_url)
        return None

    async def _read_photo(resp: httpx.Response) -> bytes | None:
        if not _allowed_photo_url(str(resp.url)):
            logger.warning("people-utwente: photo redirect rejected (%s)", resp.url)
            return None
        if resp.status_code != 200:
            return None
        buf = bytearray()
        async for chunk in resp.aiter_bytes():
            buf.extend(chunk)
            if len(buf) > MAX_AVATAR_BYTES:
                logger.warning(
                    "people-utwente: photo exceeds %d bytes (%s)", MAX_AVATAR_BYTES, photo_url
                )
                return None
        return bytes(buf)

    try:
        resp, content = await stream_with_retry(
            lambda: client.stream(
                "GET", photo_url, headers={"user-agent": _UA}, follow_redirects=True
            ),
            _read_photo,
        )
    except httpx.HTTPError as exc:
        logger.warning("people-utwente: photo fetch failed for %s: %s", photo_url, exc)
        return None
    if resp.status_code == 429:
        raise RateLimitedError(
            f"people.utwente.nl rate-limited the photo fetch of {photo_url}",
            retry_after=retry_after_from_headers(resp.headers),
        )
    if content is None:
        return None
    media_type = sniff_image(content)
    if media_type is None:
        logger.warning("people-utwente: photo is not PNG/JPEG/AVIF (%s)", photo_url)
        return None
    return content, media_type
