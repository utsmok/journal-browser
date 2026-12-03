"""The persistent second level of the service caches (services/cache.py):
an entry survives a restart with its TTL and its build, and anything a
restarted process cannot trust reads as a miss."""

import asyncio
import hashlib
import pickle
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import BaseModel
from sqlalchemy import func, insert, select, update
from sqlalchemy.exc import OperationalError, ProgrammingError

from conftest import requires_db
from journal_browser.models import CacheStore
from journal_browser.services import cache


class _Row(BaseModel):
    name: str
    n: int


class _Page(BaseModel):
    total: int
    rows: list[_Row]


@dataclass(slots=True, frozen=True)
class _Scope:
    unit: str


@pytest.fixture
async def store(db_engine):
    cache.enable_store(db_engine)
    yield db_engine
    await cache.disable_store()


async def _settled() -> None:
    """Wait for the background writes of the entries put so far."""
    if cache._store_tasks:
        await asyncio.gather(*list(cache._store_tasks))


async def _rows(engine) -> int:
    async with engine.connect() as conn:
        return await conn.scalar(select(func.count()).select_from(CacheStore))


def _insert(text_key: str, payload: bytes, fmt: str = "pickle", build: str | None = None) -> Any:
    return insert(CacheStore).values(
        store="snapshot",
        key_hash=hashlib.sha1(text_key.encode()).hexdigest(),
        key_text=text_key,
        build=build if build is not None else cache._store_build,
        fmt=fmt,
        payload=payload,
        nbytes=len(payload),
    )


async def test_off_until_the_app_enables_it(db_engine):
    assert cache._store_engine is None
    key = ("counts", 1)
    cache.cache_put(cache.FACET_CACHE, key, {"n": 1})
    assert await cache.cache_fetch(cache.FACET_CACHE, key, 3600) == {"n": 1}  # memory
    cache.FACET_CACHE.clear()
    assert await cache.cache_fetch(cache.FACET_CACHE, key, 3600) is None  # nothing was kept
    assert await _rows(db_engine) == 0


@requires_db
async def test_entries_survive_a_restart_with_their_types(store):
    key = ("unit_snapshot", 1, ("a", "b"), frozenset({"x", "y"}))
    value = {"counts": {"a": 3}, "labels": frozenset({"X", "Y"}), "rows": [_Row(name="r", n=1)]}
    page_key = ("cited_journals", 1, _Scope(unit="authors"))
    page = _Page(total=2, rows=[_Row(name="a", n=1), _Row(name="b", n=2)])
    detail = ("publisher_detail", 1, "Elsevier BV")
    cache.cache_put(cache.SNAPSHOT_CACHE, key, value)
    cache.cache_put(cache.FACET_CACHE, page_key, page)
    cache.swr_put(cache.SWR_CACHE, detail, "epoch-1", {"n": 1})
    await _settled()

    for memory in (cache.FACET_CACHE, cache.SNAPSHOT_CACHE, cache.SWR_CACHE):
        memory.clear()  # the restart

    loaded = await cache.cache_fetch(cache.SNAPSHOT_CACHE, key, 3600)
    assert loaded == value
    assert type(loaded["labels"]) is frozenset  # pickle keeps Python types
    assert await cache.cache_fetch(cache.FACET_CACHE, page_key, 3600) == page
    fresh, bundle = await cache.swr_fetch(cache.SWR_CACHE, detail, "epoch-1")
    assert fresh and bundle == {"n": 1}
    fresh, stale = await cache.swr_fetch(cache.SWR_CACHE, detail, "epoch-2")
    assert not fresh and stale == {"n": 1}  # served while the caller rebuilds
    # Back in memory: the next read is the memory entry.
    assert await cache.cache_fetch(cache.SNAPSHOT_CACHE, key, 3600) is cache.SNAPSHOT_CACHE[key][1]


@requires_db
async def test_row_age_counts_toward_the_ttl(store):
    key = ("funder_counts", 1)
    cache.cache_put(cache.FACET_CACHE, key, {"n": 1})
    await _settled()
    async with store.begin() as conn:
        await conn.execute(
            update(CacheStore).values(stored_at=datetime.now(UTC) - timedelta(hours=2))
        )

    cache.FACET_CACHE.clear()  # the restart
    assert await cache.cache_fetch(cache.FACET_CACHE, key, 3600) is None  # expired in the table
    assert await cache.cache_fetch(cache.FACET_CACHE, key, 3 * 3600) == {"n": 1}
    # It keeps its age in memory: two hours old, so one hour is left of a
    # three-hour TTL and a two-hour TTL has already run out.
    assert cache.cache_get(cache.FACET_CACHE, key, 3 * 3600) == {"n": 1}
    assert cache.cache_get(cache.FACET_CACHE, key, 2 * 3600) is None


@requires_db
async def test_payload_the_process_cannot_trust_is_a_miss(store):
    missing_field = _Row(name="x", n=1)
    missing_field.__dict__.clear()
    broken = [
        {"f": len},
        SimpleNamespace(_sa_instance_state=object()),
        missing_field,
    ]
    async with store.begin() as conn:
        for i, value in enumerate(broken):
            await conn.execute(_insert(cache._key_text(("snapshot", i)), pickle.dumps(value)))
        await conn.execute(
            _insert(cache._key_text(("snapshot", 9)), b"{}", fmt="json:test_cache_store.Gone")
        )
    for i in (*range(len(broken)), 9):
        assert await cache.cache_fetch(cache.SNAPSHOT_CACHE, ("snapshot", i), 3600) is None


@requires_db
async def test_a_class_that_lost_a_field_is_a_miss_in_every_row(store):
    """A deployment that adds a field to a row class invalidates a list of
    thousands of those rows, not only the first one the check walks."""
    rows = [_Row(name=f"r{i}", n=i) for i in range(500)]
    for row in rows:
        del row.__dict__["n"]
    async with store.begin() as conn:
        await conn.execute(_insert(cache._key_text(("snapshot", "deep")), pickle.dumps(rows)))
    assert await cache.cache_fetch(cache.SNAPSHOT_CACHE, ("snapshot", "deep"), 3600) is None


@requires_db
async def test_value_that_cannot_be_serialized_stays_memory_only(store, caplog):
    key = ("snapshot", 1)
    value = {"make": lambda: 1}
    cache.cache_put(cache.SNAPSHOT_CACHE, key, value)
    await _settled()
    assert cache.cache_get(cache.SNAPSHOT_CACHE, key, 3600) == value
    assert await _rows(store) == 0
    assert cache._store_engine is not None  # not a failure of the store
    assert not [r for r in caplog.records if r.levelname >= "WARNING"]


@requires_db
async def test_missing_table_turns_the_store_off_for_the_process(store, caplog):
    class NoTable:
        def connect(self):
            return self

        async def __aenter__(self):
            raise ProgrammingError("SELECT 1", {}, Exception("no table"))

        async def __aexit__(self, *exc):
            return False

    cache._store_engine = NoTable()  # ty: ignore[invalid-assignment]
    assert await cache.cache_fetch(cache.FACET_CACHE, ("k", 1), 3600) is None
    assert cache._store_engine is None
    assert [r for r in caplog.records if r.levelname == "ERROR"]


@requires_db
async def test_connection_trouble_is_a_miss_that_keeps_the_store_on(store):
    class Down:
        def connect(self):
            return self

        async def __aenter__(self):
            raise OperationalError("SELECT 1", {}, Exception("down"))

        async def __aexit__(self, *exc):
            return False

    cache._store_engine = Down()  # ty: ignore[invalid-assignment]
    assert await cache.cache_fetch(cache.FACET_CACHE, ("k", 1), 3600) is None
    assert cache._store_engine is not None


@requires_db
async def test_prune_drops_rows_past_retention_and_the_oldest_beyond_the_cap(store, monkeypatch):
    """A row of another build is kept like any other: after a deployment
    it is what the app serves until the entry is built again."""
    monkeypatch.setattr(cache, "STORE_MAX_ROWS", 3)
    now = datetime.now(UTC)
    async with store.begin() as conn:
        for i in range(1, 6):
            await conn.execute(
                _insert(cache._key_text(("k", i)), pickle.dumps({"n": i})).values(
                    stored_at=now - timedelta(minutes=i)
                )
            )
        # The previous build's row is the newest: it was written last.
        await conn.execute(_insert(cache._key_text(("old", 1)), b"n.", build="0" * 12))
        await conn.execute(
            _insert(cache._key_text(("stale", 1)), b"n.").values(
                stored_at=now - cache.STORE_RETENTION - timedelta(minutes=1)
            )
        )
    assert await _rows(store) == 7
    await cache._prune(store)
    assert await _rows(store) == 3
    async with store.connect() as conn:
        kept = await conn.scalars(select(CacheStore.key_text).order_by(CacheStore.key_text))
    assert list(kept) == [cache._key_text(k) for k in (("k", 1), ("k", 2), ("old", 1))]


@requires_db
async def test_truncate_empties_the_table(store):
    cache.cache_put(cache.FACET_CACHE, ("k", 1), {"n": 1})
    await _settled()
    assert await _rows(store) == 1
    await cache.truncate_store()
    assert await _rows(store) == 0


@requires_db
async def test_orm_object_stays_memory_only(store):
    """The publisher detail used to hold its Deal rows in the cached
    bundle: the row was written and every load refused it."""
    key = ("publisher_detail", 1, "Alpha Publishers", None, (), False)
    bundle = {"deals": [(SimpleNamespace(_sa_instance_state=object()), "Alpha", 1)]}
    cache.swr_put(cache.SWR_CACHE, key, "epoch", bundle)
    await _settled()
    assert await _rows(store) == 0
    assert cache.swr_get(cache.SWR_CACHE, key, "epoch") is not None


async def _relabel_rows_as_another_build(store) -> None:
    """What a deployment leaves behind: every row carries another build."""
    async with store.begin() as conn:
        await conn.execute(update(CacheStore).values(build="0" * 12))


@requires_db
async def test_row_of_another_build_is_served_until_rebuilt(store):
    """A deployment does not empty the table. The previous build's row is
    served and flagged; the background re-run of the request skips it and
    builds the entry with the new code."""
    key = ("facets", 1, "sig", 7)
    cache.cache_put(cache.FACET_CACHE, key, {"n": 1})
    await _settled()
    await _relabel_rows_as_another_build(store)
    cache.FACET_CACHE.clear()
    assert await cache.cache_fetch(cache.FACET_CACHE, key, 60) == {"n": 1}
    assert key in cache._stale_keys
    assert cache.stale_served()
    cache.mark_revalidating()
    assert await cache.cache_fetch(cache.FACET_CACHE, key, 60) is None
    cache.cache_put(cache.FACET_CACHE, key, {"n": 2})
    assert await cache.cache_fetch(cache.FACET_CACHE, key, 60) == {"n": 2}
    assert key not in cache._stale_keys
    await _settled()
    async with store.connect() as conn:
        builds = (await conn.execute(select(CacheStore.build))).scalars().all()
    assert builds == [cache._store_build]


@requires_db
async def test_swr_row_of_another_build_is_stale(store):
    """swr_fetch reports it like a bundle from before a harvest bump: the
    caller serves it and rebuilds it with its own factory."""
    key = ("journal_detail", 1, "X", None, None, True, "d", None)
    cache.swr_put(cache.SWR_CACHE, key, "epoch", {"a": 1})
    await _settled()
    await _relabel_rows_as_another_build(store)
    cache.SWR_CACHE.clear()
    assert await cache.swr_fetch(cache.SWR_CACHE, key, "epoch") == (False, {"a": 1})


@requires_db
async def test_get_from_another_build_is_rerun_in_the_background(
    client, db, db_engine, institution_factory
):
    """The middleware: the visitor gets the previous build's answer at
    once, and the same GET runs again with those entries bypassed, so the
    table ends up holding this build's rows."""
    await institution_factory(code="ut")
    await db.commit()
    cache.enable_store(db_engine)
    try:
        url = "/api/v1/ut/journals?limit=5"
        assert (await client.get(url)).status_code == 200
        await _settled()
        await _relabel_rows_as_another_build(db_engine)
        cache.FACET_CACHE.clear()
        cache.SNAPSHOT_CACHE.clear()
        cache._stale_keys.clear()
        assert (await client.get(url)).status_code == 200
        assert cache._stale_keys, "the request was answered from the previous build"
        if cache._revalidate_tasks:
            await asyncio.wait(list(cache._revalidate_tasks), timeout=60)
        await _settled()
        assert not cache._stale_keys
        async with db_engine.connect() as conn:
            builds = (
                (await conn.execute(select(CacheStore.build).where(CacheStore.store != "swr")))
                .scalars()
                .all()
            )
        assert builds and set(builds) == {cache._store_build}
    finally:
        for task in cache._revalidate_tasks:
            task.cancel()
        cache.FACET_CACHE.clear()
        cache.SNAPSHOT_CACHE.clear()
        cache._stale_keys.clear()
        await cache.disable_store()
