"""Pure OAI-PMH transport tests: the bibliofabric-based client offline over
a mock httpx transport — OAI error mapping, resumption chains, the
badResumptionToken restart budget (through the pipeline producer), retry
attempts, Retry-After, and measured request-start pacing. No test touches
the network (the live parity run against ris.utwente.nl is one-time
evidence in the wave-3 report)."""

import asyncio

import httpx
import pytest
from bibliofabric import BaseApiClient, BaseApiSettings
from bibliofabric.exceptions import APIError, NetworkError

from journal_browser.harvest.pure import pipeline, transport
from journal_browser.harvest.pure.transport import (
    MAX_TOKEN_RESTARTS,
    Pacer,
    PureOaiError,
)
from journal_browser.harvest.pure.xmlrecords import header_fields

BASE_URL = "https://oai.test/ws/oai"
PARAMS = {"metadataPrefix": "oai_dc", "set": "publications:year2024"}


def _envelope(body: str) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/">'
        "<responseDate>2026-12-09T00:00:00Z</responseDate>"
        f'<request verb="ListRecords">{BASE_URL}</request>'
        f"{body}</OAI-PMH>"
    )


def _record(identifier: str) -> str:
    return (
        "<record><header>"
        f"<identifier>{identifier}</identifier>"
        "<datestamp>2024-01-01</datestamp>"
        "<setSpec>publications:year2024</setSpec>"
        "</header></record>"
    )


def _page(records: list[str], token: str | None = None) -> str:
    tail = (
        "<resumptionToken/>"
        if token is None
        else f'<resumptionToken cursor="0" completeListSize="250">{token}</resumptionToken>'
    )
    return _envelope(f"<ListRecords>{''.join(records)}{tail}</ListRecords>")


def _patch_client(monkeypatch, handler, max_retry_wait: float | None = None) -> list[float]:
    """Route transport._oai_client through a mock transport; returns the
    request-start timestamps the wrapper recorded."""

    started: list[float] = []

    async def recording(request: httpx.Request) -> httpx.Response:
        started.append(asyncio.get_running_loop().time())
        return await handler(request)

    http = httpx.AsyncClient(transport=httpx.MockTransport(recording))

    def factory(min_interval: float) -> BaseApiClient:
        return BaseApiClient(
            base_url="https://localhost.invalid",
            settings=BaseApiSettings(
                timeout=30.0,
                max_retries=transport.MAX_HTTP_ATTEMPTS - 1,
                max_retry_wait=(
                    max_retry_wait if max_retry_wait is not None else transport.MAX_RETRY_WAIT_S
                ),
                max_requests_per_second=1.0 / min_interval if min_interval > 0 else None,
                max_concurrency=1,
                user_agent="journal-browser-test",
            ),
            http_client=http,
        )

    monkeypatch.setattr(transport, "_oai_client", factory)
    return started


async def _collect(monkeypatch, handler, pacer: Pacer | None = None, **settings):
    started = _patch_client(monkeypatch, handler, **settings)
    pages = [
        (page, attrs)
        async for page, attrs in transport._oai_pages(
            BASE_URL, "ListRecords", PARAMS, "record", pacer or Pacer(0.0)
        )
    ]
    return pages, started


async def test_resumption_chain_yields_pages_with_progress_attrs(monkeypatch):
    """Two pages: the second request carries only verb+resumptionToken, the
    yielded records parse through the production header_fields, and the
    token progress attributes arrive as digit strings."""
    bodies = iter(
        [
            _page([_record("oai:t:1"), _record("oai:t:2")], token="tok-2"),
            _page([_record("oai:t:3")]),
        ]
    )
    requests: list[dict[str, str]] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        requests.append(dict(request.url.params))
        return httpx.Response(200, text=next(bodies))

    pages, _ = await _collect(monkeypatch, handler, Pacer(0.05))

    assert [[header_fields(record)[0] for record in page] for page, _ in pages] == [
        ["oai:t:1", "oai:t:2"],
        ["oai:t:3"],
    ]
    assert [attrs for _, attrs in pages] == [
        {"cursor": "0", "complete_list_size": "250"},
        {},
    ]
    assert requests[0] == {"verb": "ListRecords", **PARAMS}
    assert requests[1] == {"verb": "ListRecords", "resumptionToken": "tok-2"}


async def test_no_records_match_ends_the_chain_without_error(monkeypatch):
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=_envelope('<error code="noRecordsMatch"/>'))

    pages, _ = await _collect(monkeypatch, handler)
    assert pages == []


async def test_oai_error_raises_pure_oai_error_preserving_the_code(monkeypatch):
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, text=_envelope(_error_body("badResumptionToken", "token expired"))
        )

    with pytest.raises(PureOaiError) as excinfo:
        await _collect(monkeypatch, handler)
    assert excinfo.value.code == "badResumptionToken"
    assert "token expired" in str(excinfo.value)


def _error_body(code: str, message: str = "") -> str:
    return f'<error code="{code}">{message}</error>'


async def test_bad_token_restarts_at_most_twice_then_fails(monkeypatch):
    """The pipeline producer restarts the set on badResumptionToken; after
    MAX_TOKEN_RESTARTS restarts the error propagates (same budget as before
    the re-base)."""
    fresh_chains = {"n": 0}

    async def handler(request: httpx.Request) -> httpx.Response:
        if "resumptionToken" not in request.url.params:
            fresh_chains["n"] += 1
            return httpx.Response(200, text=_page([_record("oai:t:1")], token="tok-2"))
        return httpx.Response(200, text=_envelope(_error_body("badResumptionToken")))

    _patch_client(monkeypatch, handler)
    queue: asyncio.Queue = asyncio.Queue(maxsize=3)
    stats: dict = {"token_restarts": 0}

    prod = asyncio.create_task(
        pipeline._produce_oai_pages(BASE_URL, PARAMS, PARAMS["set"], Pacer(0.05), stats, queue)
    )
    with pytest.raises(PureOaiError) as excinfo:
        # Drain like the pipeline consumer does, or the bounded queue jams.
        while (await queue.get()) is not None:
            pass
        await prod

    assert excinfo.value.code == "badResumptionToken"
    assert stats["token_restarts"] == MAX_TOKEN_RESTARTS == 2
    assert fresh_chains["n"] == 3  # initial chain + one per restart


async def test_bad_token_restart_restarts_the_set_and_completes(monkeypatch):
    """A token failure inside the budget restarts from the base parameters
    and the whole set reaches the end sentinel."""
    bodies = iter(
        [
            _page([_record("oai:t:1")], token="tok-2"),  # chain 1, page 1
            _envelope(_error_body("badResumptionToken")),  # chain 1, page 2 fails
            _page([_record("oai:t:1")], token="tok-2"),  # chain 2, page 1
            _page([_record("oai:t:2")]),  # chain 2, page 2: end
        ]
    )
    requests: list[dict[str, str]] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        requests.append(dict(request.url.params))
        return httpx.Response(200, text=next(bodies))

    _patch_client(monkeypatch, handler)
    queue: asyncio.Queue = asyncio.Queue(maxsize=3)
    stats: dict = {"token_restarts": 0}

    prod = asyncio.create_task(
        pipeline._produce_oai_pages(BASE_URL, PARAMS, PARAMS["set"], Pacer(0.05), stats, queue)
    )
    items = []
    while (item := await queue.get()) is not None:
        items.append(item)
    await prod

    assert [len(page) for page, _ in items] == [1, 1, 1]
    assert stats["token_restarts"] == 1
    # The retry chain starts over from the base parameters, token-free.
    assert "resumptionToken" in requests[1]
    assert "resumptionToken" not in requests[2]


async def test_rate_limit_retry_honors_retry_after(monkeypatch):
    state = {"n": 0}

    async def handler(request: httpx.Request) -> httpx.Response:
        state["n"] += 1
        if state["n"] == 1:
            return httpx.Response(429, headers={"Retry-After": "0.2"})
        return httpx.Response(200, text=_page([_record("oai:t:1")]))

    pages, started = await _collect(monkeypatch, handler, Pacer(0.0))
    assert state["n"] == 2
    assert [len(page) for page, _ in pages] == [1]
    assert started[1] - started[0] >= 0.2, f"Retry-After ignored: {started}"


async def test_http_500s_exhaust_five_attempts_then_raise(monkeypatch):
    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(500)

    started = _patch_client(monkeypatch, handler, max_retry_wait=0.01)
    with pytest.raises(APIError) as excinfo:
        async for _page in transport._oai_pages(
            BASE_URL, "ListRecords", PARAMS, "record", Pacer(0.0)
        ):
            pass
    assert len(started) == transport.MAX_HTTP_ATTEMPTS == 5
    assert excinfo.value.response is not None
    assert excinfo.value.response.status_code == 500


async def test_network_errors_are_retried_then_raise_network_error(monkeypatch):
    async def handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom")

    started = _patch_client(monkeypatch, handler, max_retry_wait=0.01)
    with pytest.raises(NetworkError):
        async for _page in transport._oai_pages(
            BASE_URL, "ListRecords", PARAMS, "record", Pacer(0.0)
        ):
            pass
    assert len(started) == transport.MAX_HTTP_ATTEMPTS == 5


async def test_request_starts_are_paced_at_the_interval(monkeypatch):
    bodies = iter(
        [
            _page([_record("oai:t:1")], token="tok-2"),
            _page([_record("oai:t:2")]),
        ]
    )

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=next(bodies))

    _, started = await _collect(monkeypatch, handler, Pacer(0.25))
    assert len(started) == 2
    gap = started[1] - started[0]
    assert gap >= 0.24, f"unpaced starts: {started}"


async def test_repeated_resumption_token_stops_without_looping(monkeypatch):
    """A server returning the same resumptionToken twice must terminate
    cleanly instead of looping forever."""
    calls = {"n": 0}

    async def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(200, text=_page([_record(f"oai:t:{calls['n']}")], token="stuck"))

    pages, _ = await _collect(monkeypatch, handler, Pacer(0.0))
    assert calls["n"] == 2
    assert len(pages) == 2
