"""OpenAlex pacing moved onto the bibliofabric client Limiter: the
JB_OPENALEX_MIN_INTERVAL_S knob maps to a client rate, and a real client
paces measured request starts, offline against a mock transport."""

import asyncio
import itertools
import os

import httpx
import pytest
from bibliofabric.openalex import OpenAlexClient, OpenAlexSettings

from journal_browser.config import get_settings, reset_settings_cache
from journal_browser.harvest.common import paced_single_gets
from journal_browser.harvest.enrich import fetch_works_by_doi


@pytest.fixture(autouse=True)
def _restore_env():
    """The config bridge writes the mapped rate into the process env; tests
    remove it again so other suites keep bibliofabric's defaults."""
    yield
    os.environ.pop("OPENALEX_MAX_REQUESTS_PER_SECOND", None)
    reset_settings_cache()


def test_min_interval_env_maps_to_a_client_rate(monkeypatch):
    monkeypatch.setenv("JB_OPENALEX_MIN_INTERVAL_S", "0.5")
    reset_settings_cache()
    get_settings()

    assert os.environ["OPENALEX_MAX_REQUESTS_PER_SECOND"] == "2.000000"
    assert OpenAlexSettings().max_requests_per_second == pytest.approx(2.0)


def test_explicit_rate_env_wins_over_the_interval(monkeypatch):
    monkeypatch.setenv("JB_OPENALEX_MIN_INTERVAL_S", "0.5")
    monkeypatch.setenv("OPENALEX_MAX_REQUESTS_PER_SECOND", "7.5")
    reset_settings_cache()
    get_settings()

    assert os.environ["OPENALEX_MAX_REQUESTS_PER_SECOND"] == "7.5"
    assert OpenAlexSettings().max_requests_per_second == 7.5


@pytest.mark.parametrize("interval", ["0", "-0.2"])
def test_non_positive_interval_means_unpaced(monkeypatch, interval):
    """A zero or negative interval means no floor: the bridge writes no
    rate, so the client keeps bibliofabric's default instead of crashing."""
    monkeypatch.setenv("JB_OPENALEX_MIN_INTERVAL_S", interval)
    reset_settings_cache()
    get_settings()

    assert "OPENALEX_MAX_REQUESTS_PER_SECOND" not in os.environ
    assert (
        OpenAlexSettings().max_requests_per_second == 10.0
    )  # bibliofabric default stays in charge


def _mock_openalex_client(handler):
    transport = httpx.MockTransport(handler)
    return OpenAlexClient(http_client=httpx.AsyncClient(transport=transport))


async def test_client_limiter_spaces_request_starts(monkeypatch):
    """Pacing evidence, offline: with the interval mapped to 4 requests per
    second, the measured gaps between real request starts stay at the
    mapped interval."""
    monkeypatch.setenv("JB_OPENALEX_MIN_INTERVAL_S", "0.25")
    reset_settings_cache()
    get_settings()

    loop = asyncio.get_running_loop()
    started: list[float] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        started.append(loop.time())
        return httpx.Response(200, json={"id": "W1"})

    async with _mock_openalex_client(handler) as client:

        async def get(_iid: str):
            return await client.request("GET", "works/W1")

        out, failed = await paced_single_gets(get, ["a", "b", "c", "d"])

    assert failed == {} and len(out) == 4
    assert len(started) == 4
    gaps = [later - earlier for earlier, later in itertools.pairwise(started)]
    assert gaps and min(gaps) >= 0.24, f"unpaced starts: {gaps}"


async def test_singleton_cost_drift_is_counted_and_404_is_a_miss():
    started = {"n": 0}

    async def handler(request: httpx.Request) -> httpx.Response:
        started["n"] += 1
        if "gone" in str(request.url):
            return httpx.Response(404, json={"error": "not found"})
        return httpx.Response(
            200,
            json={"id": "https://openalex.org/W1", "open_access": {"oa_status": "gold"}},
            headers={"x-ratelimit-cost-usd": "0.0001"},
        )

    stats: dict[str, int] = {}
    async with _mock_openalex_client(handler) as client:
        found, errored, first_error = await fetch_works_by_doi(
            client, ["10.1/gone", "10.1/ok", "10.1/ok"], stats
        )

    assert started["n"] == 3
    assert found["10.1/gone"] is None and "10.1/gone" not in errored
    assert errored == set() and first_error is None
    assert stats["unexpected_singleton_cost"] == 2
