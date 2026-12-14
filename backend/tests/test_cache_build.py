"""cache_build() and the stale-serve helpers around it (services/cache.py):
a cold key is built once for every caller waiting on it, and an entry that
may be answered a little old is rebuilt off the request path."""

import asyncio
import time
from typing import Any

import pytest

from journal_browser.services import cache

STORE: dict[tuple, cache.Entry] = {}
KEY = ("test_build", 1)
TTL = 60.0


@pytest.fixture
async def memory_only(monkeypatch):
    """No persisted second level: every miss is a real miss."""
    STORE.clear()
    cache._building.clear()
    cache._rebuilds.clear()
    monkeypatch.setattr(cache, "_store_engine", None)
    yield
    for task in cache._rebuilds.values():
        task.cancel()
    cache._building.clear()
    cache._rebuilds.clear()
    STORE.clear()


class _Builder:
    """A build callers can be held in, and a count of how many started."""

    def __init__(self, value: Any = "built") -> None:
        self.value = value
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.calls = 0

    async def __call__(self) -> Any:
        self.calls += 1
        self.started.set()
        await self.release.wait()
        return self.value


async def _release_when(builder: _Builder, builds: int) -> None:
    """Let the builds pass once `builds` of them have started."""
    await builder.started.wait()
    while builder.calls < builds:
        await asyncio.sleep(0)
    builder.release.set()


async def test_concurrent_callers_get_one_build(memory_only) -> None:
    builder = _Builder()
    callers = [asyncio.create_task(cache.cache_build(STORE, KEY, TTL, builder)) for _ in range(8)]
    await asyncio.wait_for(_release_when(builder, 1), timeout=5)
    answers = await asyncio.wait_for(asyncio.gather(*callers), timeout=5)

    assert answers == ["built"] * 8
    assert builder.calls == 1
    assert KEY in STORE
    assert KEY not in cache._building
    assert await cache.cache_build(STORE, KEY, TTL, builder) == "built"
    assert builder.calls == 1


async def test_build_failure_reaches_every_caller_and_is_not_cached(memory_only) -> None:
    class _Failing(_Builder):
        """Fails on its first build only."""

        async def __call__(self) -> Any:
            self.calls += 1
            if self.calls > 1:
                return self.value
            self.started.set()
            await self.release.wait()
            raise ValueError("database is gone")

    builder = _Failing()
    callers = [asyncio.create_task(cache.cache_build(STORE, KEY, TTL, builder)) for _ in range(3)]
    await asyncio.wait_for(_release_when(builder, 1), timeout=5)
    results = await asyncio.wait_for(asyncio.gather(*callers, return_exceptions=True), timeout=5)

    assert all(isinstance(r, ValueError) for r in results), results
    assert KEY not in STORE
    assert KEY not in cache._building

    # The next caller builds again and this time is served.
    builder.release.set()
    assert await asyncio.wait_for(cache.cache_build(STORE, KEY, TTL, builder), timeout=5) == (
        "built"
    )


async def test_cancelled_caller_does_not_stop_the_build(memory_only) -> None:
    builder = _Builder()
    first = asyncio.create_task(cache.cache_build(STORE, KEY, TTL, builder))
    waiter = asyncio.create_task(cache.cache_build(STORE, KEY, TTL, builder))
    await asyncio.wait_for(builder.started.wait(), timeout=5)
    await asyncio.sleep(0)
    assert KEY in cache._building

    waiter.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiter
    builder.release.set()

    assert await asyncio.wait_for(first, timeout=5) == "built"
    assert KEY in STORE
    assert builder.calls == 1


async def test_cancelled_builder_hands_the_build_to_a_waiter(memory_only) -> None:
    builder = _Builder()
    leader = asyncio.create_task(cache.cache_build(STORE, KEY, TTL, builder))
    waiter = asyncio.create_task(cache.cache_build(STORE, KEY, TTL, builder))
    await asyncio.wait_for(builder.started.wait(), timeout=5)
    await asyncio.sleep(0)

    leader.cancel()
    with pytest.raises(asyncio.CancelledError):
        await leader
    builder.release.set()

    assert await asyncio.wait_for(waiter, timeout=5) == "built"
    assert builder.calls == 2
    assert KEY in STORE


async def test_none_is_not_cached(memory_only) -> None:
    async def _build() -> None:
        return None

    assert await cache.cache_build(STORE, KEY, TTL, _build) is None
    assert KEY not in STORE


async def test_fetch_stale_serves_an_expired_entry_within_its_max_age(memory_only) -> None:
    now = time.monotonic()
    fresh, expiring, dead = ("fresh", 1), ("expiring", 2), ("dead", 3)

    cache.cache_put(STORE, fresh, "value")
    cache.cache_put(STORE, expiring, "old")
    cache.cache_put(STORE, dead, "older")
    STORE[expiring] = STORE[expiring]._replace(stamp=now - 10.0)
    STORE[dead] = STORE[dead]._replace(stamp=now - 100.0)

    assert await cache.cache_fetch_stale(STORE, fresh, 5.0, 60.0) == ("value", True)
    assert await cache.cache_fetch_stale(STORE, expiring, 5.0, 60.0) == ("old", False)
    assert expiring in STORE, "a stale answer stays cached until its rebuild lands"
    assert await cache.cache_fetch_stale(STORE, dead, 5.0, 60.0) == (None, False)
    assert dead not in STORE
    assert await cache.cache_fetch(STORE, expiring, 5.0) is None
    assert expiring not in STORE, "cache_fetch still drops an expired entry"


async def test_build_stale_answers_now_and_rebuilds_once(memory_only) -> None:
    cache.cache_put(STORE, KEY, "old")
    STORE[KEY] = STORE[KEY]._replace(stamp=time.monotonic() - 10.0)
    builder = _Builder(value="new")

    assert await cache.cache_build_stale(STORE, KEY, 5.0, 60.0, builder) == "old"
    assert await cache.cache_build_stale(STORE, KEY, 5.0, 60.0, builder) == "old"
    assert len(cache._rebuilds) == 1, "one rebuild per key"

    builder.release.set()
    await asyncio.wait_for(asyncio.gather(*list(cache._rebuilds.values())), timeout=5)
    assert builder.calls == 1
    assert not cache._rebuilds
    assert await cache.cache_build_stale(STORE, KEY, 5.0, 60.0, builder) == "new"


async def test_build_stale_keeps_answering_while_the_rebuild_runs(memory_only) -> None:
    cache.cache_put(STORE, KEY, "old")
    STORE[KEY] = STORE[KEY]._replace(stamp=time.monotonic() - 10.0)
    builder = _Builder(value="new")

    assert await cache.cache_build_stale(STORE, KEY, 5.0, 60.0, builder) == "old"
    await asyncio.wait_for(builder.started.wait(), timeout=5)

    assert await cache.cache_build_stale(STORE, KEY, 5.0, 60.0, builder) == "old"
    assert KEY in STORE, "the stale answer stays until the rebuilt one replaces it"

    builder.release.set()
    await asyncio.wait_for(asyncio.gather(*list(cache._rebuilds.values())), timeout=5)
    assert await cache.cache_build_stale(STORE, KEY, 5.0, 60.0, builder) == "new"


async def test_build_stale_builds_inline_when_nothing_is_cached(memory_only) -> None:
    builder = _Builder(value="new")
    task = asyncio.create_task(cache.cache_build_stale(STORE, KEY, 5.0, 60.0, builder))
    await asyncio.wait_for(builder.started.wait(), timeout=5)
    builder.release.set()

    assert await asyncio.wait_for(task, timeout=5) == "new"
    assert KEY in STORE
    assert not cache._rebuilds


async def test_a_failed_rebuild_is_logged_and_the_key_can_be_scheduled_again(
    memory_only, caplog
) -> None:
    async def _fail() -> Any:
        raise RuntimeError("rebuild failed")

    async def _work() -> Any:
        return "new"

    cache.cache_put(STORE, KEY, "old")
    assert cache.schedule_rebuild(STORE, KEY, _fail) is True
    assert not cache.schedule_rebuild(STORE, KEY, _work), "one rebuild per key"
    await asyncio.wait_for(asyncio.gather(*list(cache._rebuilds.values())), timeout=5)
    assert "rebuild failed" in caplog.text
    assert STORE[KEY][1] == "old", "a failed rebuild leaves the stale answer"

    assert cache.schedule_rebuild(STORE, KEY, _work) is True
    await asyncio.wait_for(asyncio.gather(*list(cache._rebuilds.values())), timeout=5)
    assert STORE[KEY][1] == "new"


async def test_schedule_rebuild_does_not_clobber_active_build(memory_only) -> None:
    builder = _Builder(value="built")
    task = asyncio.create_task(cache.cache_build(STORE, KEY, TTL, builder))
    await asyncio.wait_for(builder.started.wait(), timeout=5)
    assert KEY in cache._building
    assert cache.schedule_rebuild(STORE, KEY, _Builder(value="other")) is False
    builder.release.set()
    assert await asyncio.wait_for(task, timeout=5) == "built"


async def test_stale_served_propagates_across_asyncio_gather(memory_only) -> None:
    cache.start_request()

    async def _child() -> None:
        cache.mark_stale(KEY)

    await asyncio.gather(_child())
    assert cache.stale_served() is True
    cache._stale_keys.discard(KEY)


async def test_schedule_rebuild_skips_when_foreground_build_starts_first(
    memory_only, monkeypatch
) -> None:
    """If a foreground cache_build starts while schedule_rebuild is queued behind
    the rebuild semaphore, schedule_rebuild must not overwrite _building[key]."""
    sem = asyncio.Semaphore(1)
    await sem.acquire()
    monkeypatch.setattr(cache, "_get_rebuild_sem", lambda: sem)

    bg_calls = 0

    async def _bg() -> Any:
        nonlocal bg_calls
        bg_calls += 1
        return "bg"

    assert cache.schedule_rebuild(STORE, KEY, _bg) is True
    await asyncio.sleep(0)

    fg = _Builder(value="fg")
    fg_task = asyncio.create_task(cache.cache_build(STORE, KEY, TTL, fg))
    await asyncio.wait_for(fg.started.wait(), timeout=5)

    sem.release()
    await asyncio.sleep(0)
    fg.release.set()

    assert await asyncio.wait_for(fg_task, timeout=5) == "fg"
    await asyncio.wait_for(asyncio.gather(*list(cache._rebuilds.values())), timeout=5)
    assert bg_calls == 0
    assert STORE[KEY].value == "fg"
