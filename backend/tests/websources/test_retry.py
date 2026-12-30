"""Unit tests for websources.core Retry-After parsing and websources.retry helpers.

All tests are offline and inject a recording sleep callable (zero real delays).
"""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

import httpx
import pytest

from websources.core import (
    RateLimitedError,
    SourceChangedError,
    TransientFetchError,
    WebsourceError,
    parse_retry_after,
    retry_after_from_headers,
)
from websources.retry import is_retryable_status, request_with_retry, stream_with_retry


def _make_sleeper() -> tuple[list[float], Callable[[float], Awaitable[None]]]:
    sleeps: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    return sleeps, fake_sleep


def test_error_hierarchy():
    err = RateLimitedError("too many requests", retry_after=3.5)
    assert isinstance(err, WebsourceError)
    assert not isinstance(err, SourceChangedError)
    assert err.retry_after == 3.5

    default_err = RateLimitedError("too many requests")
    assert default_err.retry_after is None

    transient = TransientFetchError("upstream 503")
    assert isinstance(transient, WebsourceError)
    assert not isinstance(transient, SourceChangedError)


def test_parse_retry_after_variants():
    now = datetime(2026, 12, 30, 12, 0, 0, tzinfo=UTC)
    assert parse_retry_after(None, now=now) is None
    assert parse_retry_after("", now=now) is None
    assert parse_retry_after("   ", now=now) is None
    assert parse_retry_after("5", now=now) == 5.0
    assert parse_retry_after("1.5", now=now) == 1.5
    assert parse_retry_after("0", now=now) == 0.0
    assert parse_retry_after("-3", now=now) == 0.0
    assert parse_retry_after("nan", now=now) is None
    assert parse_retry_after("inf", now=now) is None
    assert parse_retry_after("not-a-date", now=now) is None
    assert parse_retry_after("Wed, 30 Dec 2026 12:00:45 GMT", now=now) == 45.0
    assert parse_retry_after("Wed, 30 Dec 2026 11:59:00 GMT", now=now) == 0.0


def test_retry_after_from_headers_case_insensitive():
    assert retry_after_from_headers(None) is None
    assert retry_after_from_headers({}) is None
    assert retry_after_from_headers({"Retry-After": "4"}) == 4.0
    assert retry_after_from_headers({"retry-after": "2.5"}) == 2.5


def test_is_retryable_status():
    assert is_retryable_status(429) is True
    assert is_retryable_status(500) is True
    assert is_retryable_status(502) is True
    assert is_retryable_status(503) is True
    assert is_retryable_status(599) is True
    assert is_retryable_status(200) is False
    assert is_retryable_status(403) is False
    assert is_retryable_status(404) is False


async def test_request_with_retry_non_retryable_does_not_sleep():
    sleeps, fake_sleep = _make_sleeper()
    calls = 0

    async def send() -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(403, text="forbidden")

    resp = await request_with_retry(send, sleep=fake_sleep)
    assert resp.status_code == 403
    assert calls == 1
    assert sleeps == []


async def test_request_with_retry_honors_retry_after_and_caps_delay():
    sleeps, fake_sleep = _make_sleeper()
    responses = [
        httpx.Response(429, headers={"Retry-After": "2"}),
        httpx.Response(429, headers={"Retry-After": "999"}),
        httpx.Response(200, text="ok"),
    ]

    async def send() -> httpx.Response:
        return responses.pop(0)

    resp = await request_with_retry(
        send,
        max_attempts=3,
        max_delay=5.0,
        max_total_wait=20.0,
        sleep=fake_sleep,
    )
    assert resp.status_code == 200
    assert sleeps == [2.0, 5.0]


async def test_request_with_retry_exhaustion_on_5xx_returns_final_response():
    sleeps, fake_sleep = _make_sleeper()
    calls = 0

    async def send() -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(503, text="unavailable")

    resp = await request_with_retry(
        send,
        max_attempts=3,
        base_delay=0.5,
        max_delay=10.0,
        max_total_wait=15.0,
        sleep=fake_sleep,
    )
    assert resp.status_code == 503
    assert calls == 3
    assert sleeps == [0.5, 1.0]


async def test_request_with_retry_recovers_and_exhausts_on_timeout():
    sleeps, fake_sleep = _make_sleeper()
    calls = 0

    async def flaky() -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls < 2:
            raise httpx.ReadTimeout("timed out")
        return httpx.Response(200, text="ok")

    resp = await request_with_retry(flaky, max_attempts=3, base_delay=0.25, sleep=fake_sleep)
    assert resp.status_code == 200
    assert calls == 2
    assert sleeps == [0.25]

    sleeps.clear()
    always_calls = 0

    async def always_timeout() -> httpx.Response:
        nonlocal always_calls
        always_calls += 1
        raise httpx.ReadTimeout("still timing out")

    with pytest.raises(httpx.ReadTimeout):
        await request_with_retry(always_timeout, max_attempts=3, base_delay=0.25, sleep=fake_sleep)
    assert always_calls == 3
    assert sleeps == [0.25, 0.5]


async def test_request_with_retry_respects_max_total_wait():
    sleeps, fake_sleep = _make_sleeper()
    calls = 0

    async def send() -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(429, headers={"Retry-After": "4"})

    resp = await request_with_retry(
        send,
        max_attempts=5,
        max_delay=10.0,
        max_total_wait=6.0,
        sleep=fake_sleep,
    )
    assert resp.status_code == 429
    # Wait 1: 4.0s (total 4.0s), Wait 2: capped to remaining 2.0s (total 6.0s), then stops.
    assert sleeps == [4.0, 2.0]
    assert calls == 3


async def test_stream_with_retry_retries_429_and_exhausts_cleanly():
    sleeps, fake_sleep = _make_sleeper()
    responses = [
        httpx.Response(429, headers={"Retry-After": "1"}),
        httpx.Response(200, content=b"hello"),
    ]

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: responses.pop(0))
    ) as client:
        resp, body = await stream_with_retry(
            lambda: client.stream("GET", "https://example.test/file"),
            lambda r: r.aread(),
            sleep=fake_sleep,
        )
    assert resp.status_code == 200
    assert body == b"hello"
    assert sleeps == [1.0]

    sleeps.clear()
    consumed = False

    async def consume(r: httpx.Response) -> bytes:
        nonlocal consumed
        consumed = True
        return await r.aread()

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(429, headers={"Retry-After": "2"})
        )
    ) as client:
        resp, body = await stream_with_retry(
            lambda: client.stream("GET", "https://example.test/file"),
            consume,
            max_attempts=2,
            sleep=fake_sleep,
        )
    assert resp.status_code == 429
    assert body is None
    assert consumed is False
    assert sleeps == [2.0]
