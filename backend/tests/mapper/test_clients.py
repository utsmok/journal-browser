"""The mapper client pool: capped, evicted clients close, a client that a
request or job still uses stays open until that ends."""

import asyncio
from typing import ClassVar

import pytest

from journal_browser.services.mapper import clients
from journal_browser.services.mapper.keys import credential_id


class FakeSettings:
    def __init__(self, **kwargs) -> None:
        self.api_key = kwargs.get("api_key")


class FakeClient:
    """Stands in for a bibliofabric client: no network, no cache file."""

    built: ClassVar[list["FakeClient"]] = []

    def __init__(self, settings: FakeSettings) -> None:
        self.api_key = settings.api_key
        self.closed = False
        FakeClient.built.append(self)

    def add_response_listener(self, listener) -> None: ...

    def add_cache_hit_listener(self, listener) -> None: ...

    async def aclose(self) -> None:
        self.closed = True


@pytest.fixture(autouse=True)
async def _fake_pool(monkeypatch):
    FakeClient.built = []
    monkeypatch.setattr(
        clients, "_client_classes", lambda: {"openalex": (FakeClient, FakeSettings)}
    )
    clients.reset_pool()
    yield
    clients.reset_pool()


async def _take(key: str) -> FakeClient:
    """Fetch the client for one browser key the way a request does."""
    return await clients._get("openalex", credential_id(key), key)


async def test_pool_is_capped_and_a_client_in_use_stays_open():
    server = await clients._get("openalex", "server", "server-key")
    entered = asyncio.Event()
    release = asyncio.Event()

    async def request():
        client = await _take("k-0")
        entered.set()
        await release.wait()
        return client

    user = asyncio.create_task(request())
    await entered.wait()
    held = clients._pool[("openalex", credential_id("k-0"))]

    # Every key in a task of its own, like one request per key.
    for n in range(1, 301):
        await asyncio.create_task(_take(f"k-{n}"))
    await asyncio.sleep(0.01)  # the closes run as their own tasks
    assert len(clients._pool) == clients.POOL_CAP
    assert ("openalex", "server") in clients._pool
    # The server's client, k-0 and 300 more keys.
    assert len(FakeClient.built) == 302
    closed = [client for client in FakeClient.built if client.closed]
    # Every client outside the pool closed, except the one in use.
    assert len(closed) == 302 - clients.POOL_CAP - 1
    assert server not in closed and held not in closed
    # The used client left the pool and closes once its request ends.
    assert ("openalex", credential_id("k-0")) not in clients._pool
    release.set()
    assert await user is held
    await asyncio.sleep(0.01)
    assert held.closed
    assert not server.closed
