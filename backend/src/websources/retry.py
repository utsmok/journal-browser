"""Bounded retry for the fetches that go straight through ``httpx``.

The landing-store fetchers retry inside bibliofabric and do not use this.
"""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

import httpx

MAX_ATTEMPTS = 3
#: A host that asks for a longer wait is not retried in this run.
MAX_DELAY = 30.0
BASE_DELAY = 0.5


def _retry_after(value: str | None) -> float | None:
    """``Retry-After`` (delta-seconds or HTTP-date) as seconds, or None."""
    if not value:
        return None
    if value.strip().isdigit():
        return float(value)
    try:
        when = parsedate_to_datetime(value)
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return max(0.0, (when - datetime.now(UTC)).total_seconds())


async def request_with_retry(send: Callable[[], Awaitable[httpx.Response]]) -> httpx.Response:
    """Call ``send`` again on HTTP 429, 5xx and ``httpx.TransportError``.

    Returns the last response, or raises the last transport error. A
    Cloudflare challenge is returned at once. Only pass requests that are
    safe to repeat.
    """
    for attempt in range(MAX_ATTEMPTS - 1):
        delay = BASE_DELAY * 2**attempt
        try:
            response = await send()
        except httpx.TransportError:
            pass
        else:
            status = response.status_code
            if (status != 429 and status < 500) or "cf-mitigated" in response.headers:
                return response
            asked = _retry_after(response.headers.get("retry-after"))
            if asked is not None:
                if asked > MAX_DELAY:
                    return response
                delay = asked
        await asyncio.sleep(delay)
    return await send()
