"""Offline tests for websources.retry. Sleeps are recorded, never awaited."""

import httpx
import pytest

from websources import retry as retry_module
from websources.retry import request_with_retry


@pytest.fixture
def sleeps(monkeypatch) -> list[float]:
    recorded: list[float] = []

    async def fake_sleep(delay: float) -> None:
        recorded.append(delay)

    monkeypatch.setattr(retry_module.asyncio, "sleep", fake_sleep)
    return recorded


def _sender(*answers: httpx.Response | Exception):
    queue = list(answers)

    async def send() -> httpx.Response:
        answer = queue.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    return send


async def test_retries_then_returns_the_good_answer(sleeps):
    send = _sender(
        httpx.Response(429, headers={"Retry-After": "2"}),
        httpx.ReadTimeout("slow"),
        httpx.Response(200),
    )
    assert (await request_with_retry(send)).status_code == 200
    assert sleeps == [2.0, 1.0]


async def test_exhaustion_returns_the_last_response_or_raises(sleeps):
    send = _sender(*[httpx.Response(503) for _ in range(3)])
    assert (await request_with_retry(send)).status_code == 503
    with pytest.raises(httpx.ConnectError):
        await request_with_retry(_sender(*[httpx.ConnectError("down") for _ in range(3)]))
    assert sleeps == [0.5, 1.0, 0.5, 1.0]


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(403),
        httpx.Response(503, headers={"cf-mitigated": "challenge"}),
        httpx.Response(429, headers={"Retry-After": "3600"}),
    ],
)
async def test_answers_that_are_not_retried(sleeps, response):
    assert await request_with_retry(_sender(response)) is response
    assert sleeps == []


async def test_retry_after_http_date_in_the_past_waits_nothing(sleeps):
    send = _sender(
        httpx.Response(429, headers={"Retry-After": "Wed, 30 Dec 2020 11:59:00 GMT"}),
        httpx.Response(200),
    )
    await request_with_retry(send)
    assert sleeps == [0.0]
