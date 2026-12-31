"""The mapper client pool: capped, evicted clients close, a client that a
request or job still uses stays open until that ends."""

import asyncio
from typing import Any, ClassVar

import pytest

from journal_browser.services.mapper import clients
from journal_browser.services.mapper.keys import credential_id


class FakeSettings:
    def __init__(self, **kwargs) -> None:
        self.api_key = kwargs.get("api_key")
        self.mailto = kwargs.get("mailto")


class FakeClient:
    """Stands in for a bibliofabric client: no network, no cache file."""

    built: ClassVar[list["FakeClient"]] = []

    def __init__(self, settings: FakeSettings) -> None:
        self.api_key = settings.api_key
        self.mailto = settings.mailto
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


async def test_mailto_forwarded_to_all_17_real_settings_classes(monkeypatch, tmp_path):
    from journal_browser.config import reset_settings_cache

    # Undo the autouse _fake_pool monkeypatch so we inspect all 17 real
    # bibliofabric Settings classes.
    monkeypatch.undo()
    monkeypatch.setenv("JB_LANDING_DIR", str(tmp_path))
    monkeypatch.setenv("JB_CONTACT_EMAIL", "library@example.org")
    reset_settings_cache()
    monkeypatch.setattr(clients, "_cache_dir", None)

    real_map = clients._client_classes()
    assert len(real_map) == 17

    captured_settings: dict[str, Any] = {}

    class _RecordClient:
        def __init__(self, settings: object) -> None:
            self.settings = settings

        def add_response_listener(self, listener) -> None: ...

        def add_cache_hit_listener(self, listener) -> None: ...

        async def aclose(self) -> None: ...

    wrapped = {
        source: (
            lambda settings, _src=source: (
                captured_settings.setdefault(_src, settings) and _RecordClient(settings)
            )
        )
        for source in real_map
    }
    monkeypatch.setattr(
        clients,
        "_client_classes",
        lambda: {src: (wrapped[src], settings_cls) for src, (_, settings_cls) in real_map.items()},
    )
    clients.reset_pool()
    try:
        for source in real_map:
            await clients._get(source, "anonymous", None)

        assert set(captured_settings) == set(real_map)
        for source, settings_obj in captured_settings.items():
            assert getattr(settings_obj, "mailto", None) == "library@example.org", source

        assert getattr(captured_settings["crossref"], "pool", None) == "polite"
        datacite_settings = captured_settings["datacite"]
        assert "library@example.org" in datacite_settings.effective_user_agent()
        import bibliofabric.datacite.config as datacite_config

        if hasattr(datacite_config, "IDENTIFIED_MAX_REQUESTS_PER_SECOND"):
            assert getattr(datacite_settings, "max_requests_per_second", None) == 3.0
    finally:
        clients.reset_pool()
        reset_settings_cache()


async def test_contact_email_change_rebuilds_pooled_clients(monkeypatch):
    from journal_browser.config import reset_settings_cache

    monkeypatch.setenv("JB_CONTACT_EMAIL", "first@example.org")
    reset_settings_cache()
    try:
        first = await asyncio.create_task(clients._get("openalex", "anonymous", None))
        assert first.mailto == "first@example.org"

        # Editing contact_email retires idle clients and builds a fresh one.
        monkeypatch.setenv("JB_CONTACT_EMAIL", "second@example.org")
        reset_settings_cache()
        second = await asyncio.create_task(clients._get("openalex", "anonymous", None))
        assert second is not first
        assert first.closed
        assert second.mailto == "second@example.org"

        # An explicit retire_pool() (called by PUT /admin/settings) closes idle
        # clients immediately and defers closing an in-use client until its task ends.
        entered = asyncio.Event()
        release = asyncio.Event()

        async def in_flight():
            c = await clients._get("openalex", "server", "srv-key")
            entered.set()
            await release.wait()
            return c

        worker = asyncio.create_task(in_flight())
        await entered.wait()
        held = clients._pool[("openalex", "server")]

        await clients.retire_pool()
        assert clients.pool_keys() == []
        assert second.closed
        assert not held.closed

        release.set()
        assert await worker is held
        await asyncio.sleep(0.01)
        assert held.closed
    finally:
        clients.reset_pool()
        reset_settings_cache()


async def test_stale_get_after_retire_pool_rebuilds_with_new_mailto(monkeypatch):
    """A _get that started before an admin contact_email change must not
    rebuild the retired pool with the old mailto: the read happens under the
    pool lock, so it lands after the change and retire_pool's detach."""
    from journal_browser.config import reset_settings_cache

    monkeypatch.setenv("JB_CONTACT_EMAIL", "old@example.org")
    reset_settings_cache()
    try:
        first = await asyncio.create_task(clients._get("openalex", "anonymous", None))
        assert first.mailto == "old@example.org"

        # Hold the lock so retire_pool queues first and the stale reader
        # second, as if another pool operation were in flight at the save.
        async with clients._pool_lock:
            retiring = asyncio.create_task(clients.retire_pool())
            await asyncio.sleep(0)  # retire_pool queues on the held lock
            stale_reader = asyncio.create_task(clients._get("openalex", "anonymous", None))
            await asyncio.sleep(0)  # the reader queues behind retire_pool
            monkeypatch.setenv("JB_CONTACT_EMAIL", "new@example.org")
            reset_settings_cache()

        await retiring
        rebuilt = await stale_reader
        assert first.closed
        assert rebuilt.mailto == "new@example.org"
        assert clients._pool_mailto == "new@example.org"
        assert clients.pool_keys() == [("openalex", "anonymous")]
    finally:
        clients.reset_pool()
        reset_settings_cache()


async def test_unset_contact_email_leaves_bibliofabric_mailto_env_alone(monkeypatch):
    """Without contact_email the settings classes get no mailto kwarg, so a
    bibliofabric env default such as CROSSREF_MAILTO still applies."""
    from journal_browser.config import reset_settings_cache

    seen: list[dict[str, Any]] = []

    class RecordingSettings(FakeSettings):
        def __init__(self, **kwargs) -> None:
            seen.append(kwargs)
            super().__init__(**kwargs)

    monkeypatch.setattr(
        clients, "_client_classes", lambda: {"openalex": (FakeClient, RecordingSettings)}
    )
    monkeypatch.delenv("JB_CONTACT_EMAIL", raising=False)
    monkeypatch.delenv("CONTACT_EMAIL", raising=False)
    reset_settings_cache()
    try:
        await asyncio.create_task(clients._get("openalex", "anonymous", None))
        assert seen and "mailto" not in seen[0]
    finally:
        reset_settings_cache()


def test_sanitize_url_and_split_url_strip_mailto():
    url = "https://api.crossref.org/works?query=test&mailto=library@example.org&rows=5"
    path, params = clients._split_url(url)
    assert path == "/works"
    assert params == {"query": "test", "rows": "5"}
    assert "mailto" not in clients.sanitize_url(url)
    assert "library@example.org" not in clients.sanitize_url(url)
