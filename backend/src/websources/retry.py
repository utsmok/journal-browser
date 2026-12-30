"""Shared bounded async retry helpers for HTTP fetches in websources and harvest.

Retries transient HTTP 429 (Too Many Requests), 5xx server errors, and
``httpx`` transport/timeout errors with exponential backoff, honoring
``Retry-After`` headers up to a configured per-attempt and total-wait cap.
"""

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from typing import Any

import httpx

from .core import retry_after_from_headers

DEFAULT_MAX_ATTEMPTS = 3
DEFAULT_BASE_DELAY = 0.5
DEFAULT_MAX_DELAY = 10.0
DEFAULT_MAX_TOTAL_WAIT = 15.0


def is_retryable_status(status_code: int) -> bool:
    """Return True for HTTP statuses that warrant a bounded retry (429 or 5xx)."""
    return status_code == 429 or 500 <= status_code < 600


def _compute_delay(
    attempt: int,
    *,
    base_delay: float,
    max_delay: float,
    retry_after: float | None = None,
) -> float:
    if retry_after is not None:
        return min(max(0.0, retry_after), max_delay)
    return min(base_delay * (2 ** (attempt - 1)), max_delay)


def _budgeted_delay(
    delay: float,
    *,
    total_waited: float,
    max_total_wait: float,
) -> float | None:
    """Clamp ``delay`` to the remaining wait budget, or return None if exhausted."""
    if delay <= 0:
        return 0.0
    remaining = max_total_wait - total_waited
    if remaining <= 0:
        return None
    return min(delay, remaining)


async def request_with_retry(
    send: Callable[[], Awaitable[httpx.Response]],
    *,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    base_delay: float = DEFAULT_BASE_DELAY,
    max_delay: float = DEFAULT_MAX_DELAY,
    max_total_wait: float = DEFAULT_MAX_TOTAL_WAIT,
    sleep: Callable[[float], Awaitable[Any]] | None = None,
) -> httpx.Response:
    """Execute ``send()`` with bounded retries on HTTP 429, 5xx, and transport errors.

    Returns the final ``httpx.Response`` when non-retryable or when retry
    attempts/wait budget are exhausted on HTTP 429/5xx. Re-raises the final
    ``httpx.TransportError`` (including ``httpx.TimeoutException``) if retries
    exhaust on transport failures.
    """
    if max_attempts < 1:
        raise ValueError("max_attempts must be >= 1")

    sleep_fn = sleep if sleep is not None else asyncio.sleep
    total_waited = 0.0
    for attempt in range(1, max_attempts + 1):
        try:
            response = await send()
        except httpx.TransportError:
            if attempt >= max_attempts:
                raise
            delay = _budgeted_delay(
                _compute_delay(attempt, base_delay=base_delay, max_delay=max_delay),
                total_waited=total_waited,
                max_total_wait=max_total_wait,
            )
            if delay is None:
                raise
            await sleep_fn(delay)
            total_waited += delay
            continue

        if not is_retryable_status(response.status_code) or attempt >= max_attempts:
            return response

        retry_after = retry_after_from_headers(response.headers)
        delay = _budgeted_delay(
            _compute_delay(
                attempt,
                base_delay=base_delay,
                max_delay=max_delay,
                retry_after=retry_after,
            ),
            total_waited=total_waited,
            max_total_wait=max_total_wait,
        )
        if delay is None:
            return response
        await sleep_fn(delay)
        total_waited += delay

    raise AssertionError("unreachable")  # pragma: no cover


async def stream_with_retry[T](
    open_stream: Callable[[], AbstractAsyncContextManager[httpx.Response]],
    consume: Callable[[httpx.Response], Awaitable[T]],
    *,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    base_delay: float = DEFAULT_BASE_DELAY,
    max_delay: float = DEFAULT_MAX_DELAY,
    max_total_wait: float = DEFAULT_MAX_TOTAL_WAIT,
    sleep: Callable[[float], Awaitable[Any]] | None = None,
) -> tuple[httpx.Response, T | None]:
    """Execute a streaming HTTP request with bounded retries on 429, 5xx, and transport errors.

    When a response has a non-retryable status, ``consume(response)`` is awaited
    inside the stream context and ``(response, result)`` is returned. When
    retries exhaust on a retryable status (429/5xx), ``(response, None)`` is
    returned without consuming the body. Re-raises the final
    ``httpx.TransportError`` when retries exhaust on transport/timeout errors.
    """
    if max_attempts < 1:
        raise ValueError("max_attempts must be >= 1")

    sleep_fn = sleep if sleep is not None else asyncio.sleep
    total_waited = 0.0
    for attempt in range(1, max_attempts + 1):
        retry_delay: float | None = None
        try:
            async with open_stream() as response:
                if not is_retryable_status(response.status_code):
                    return response, await consume(response)
                if attempt >= max_attempts:
                    return response, None
                retry_after = retry_after_from_headers(response.headers)
                retry_delay = _budgeted_delay(
                    _compute_delay(
                        attempt,
                        base_delay=base_delay,
                        max_delay=max_delay,
                        retry_after=retry_after,
                    ),
                    total_waited=total_waited,
                    max_total_wait=max_total_wait,
                )
                if retry_delay is None:
                    return response, None
        except httpx.TransportError:
            if attempt >= max_attempts:
                raise
            retry_delay = _budgeted_delay(
                _compute_delay(attempt, base_delay=base_delay, max_delay=max_delay),
                total_waited=total_waited,
                max_total_wait=max_total_wait,
            )
            if retry_delay is None:
                raise

        await sleep_fn(retry_delay)
        total_waited += retry_delay

    raise AssertionError("unreachable")  # pragma: no cover
