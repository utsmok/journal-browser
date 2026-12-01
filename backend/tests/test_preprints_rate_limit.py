"""Unit tests for the bounded RateLimitError retry in harvest/preprints.py."""

import asyncio

import pytest
from bibliofabric.exceptions import RateLimitError

from journal_browser.harvest import preprints
from journal_browser.harvest.preprints import _retry_rate_limited


def _limited(retry_after: float | None = None) -> RateLimitError:
    return RateLimitError("API request failed with status 429", retry_after=retry_after)


@pytest.fixture
def sleeps(monkeypatch) -> list[float]:
    """Record asyncio.sleep calls in preprints and return the waits."""
    waits: list[float] = []
    real_sleep = asyncio.sleep

    async def record(seconds: float) -> None:
        waits.append(seconds)
        await real_sleep(0)

    monkeypatch.setattr(preprints.asyncio, "sleep", record)
    return waits


async def test_two_rate_limits_then_success(sleeps) -> None:
    stats: dict = {}
    attempts = {"n": 0}

    async def call():
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise _limited()
        return "entry"

    result = await _retry_rate_limited(call, stats=stats, what="arxiv:test")
    assert result == "entry"
    # No Retry-After carried: a minute per failed attempt.
    assert sleeps == [60.0, 120.0]
    assert stats["rate_limit_waits"] == 2


async def test_retry_after_value_and_cap(sleeps) -> None:
    stats: dict = {}
    attempts = {"n": 0}

    async def call():
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise _limited(retry_after=5)
        if attempts["n"] == 2:
            raise _limited(retry_after=999)
        return "ok"

    result = await _retry_rate_limited(call, stats=stats, what="rxiv:10.1101/x")
    assert result == "ok"
    # Retry-After wins on the first wait; the cap applies to a huge one.
    assert sleeps == [5.0, 300.0]
    assert stats["rate_limit_waits"] == 2


async def test_three_failures_propagate(sleeps) -> None:
    stats: dict = {}
    attempts = {"n": 0}

    async def call():
        attempts["n"] += 1
        raise _limited(retry_after=10)

    with pytest.raises(RateLimitError):
        await _retry_rate_limited(call, stats=stats, what="arxiv:test")
    # Three attempts, two waits, then the error re-raises.
    assert attempts["n"] == 3
    assert sleeps == [10.0, 10.0]
    assert stats["rate_limit_waits"] == 2


async def test_success_never_sleeps(sleeps) -> None:
    stats: dict = {"rate_limit_waits": 0}

    async def call():
        return "value"

    assert await _retry_rate_limited(call, stats=stats, what="x") == "value"
    assert sleeps == []
    assert stats["rate_limit_waits"] == 0
