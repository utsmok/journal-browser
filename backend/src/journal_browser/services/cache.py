"""Monotonic-TTL caches shared by search facets and the publisher/unit
snapshots. A harvest bump (cache_epoch in the key) invalidates sooner
than the TTL.

Every store is a dict in least-recently-used order, one entry per key:
(stamp or epoch, value, size, seq). size estimates the RAM the value
holds and seq orders reads and writes, so the one budget the three
stores share (JB_CACHE_MAX_MB) drops the least recently used entry
wherever it sits.

The same entries are mirrored into the cache_store table once the app
calls enable_store(), and cache_fetch()/swr_fetch() read them back on a
memory miss, so a restart starts warm. The second level is off unless
enabled: unit tests and one-off scripts keep the memory-only behaviour.
Rows written by another build of the code (a deployment) are served and
rebuilt in the background; see "rows of another build" below.
"""

import asyncio
import dataclasses
import hashlib
import importlib
import itertools
import json
import logging
import pickle
import sys
import time
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from enum import Enum
from pathlib import Path
from types import BuiltinFunctionType, FunctionType, ModuleType
from typing import Any

from pydantic import BaseModel
from sqlalchemy import BigInteger, delete, func, literal, select, tuple_
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import OperationalError, ProgrammingError, SQLAlchemyError, TimeoutError
from sqlalchemy.ext.asyncio import AsyncEngine

from ..config import get_settings
from ..models import CacheStore

#: Snapshot lifetime in seconds; a harvest bump invalidates sooner.
SNAPSHOT_TTL = 86400

#: Bounded LRU-style caps so long-running processes stay flat in RAM.
SWR_MAX_ENTRIES = 512
FACET_MAX_ENTRIES = 512
SNAPSHOT_MAX_ENTRIES = 256

# Stores live here so the TTL/get/put pattern has exactly one home.
FACET_CACHE: dict[tuple, tuple] = {}
SNAPSHOT_CACHE: dict[tuple, tuple] = {}

logger = logging.getLogger(__name__)

# Stale-while-revalidate detail bundles. A harvest bump changes cache_epoch,
# which invalidates every epoch-keyed cache at once; without SWR each detail
# page pays its full cold build right after every harvest wave (60+ s under
# load). SWR serves the previous epoch's bundle immediately and rebuilds in
# the background, so visitors never wait on a rebuild they did not cause.
SWR_CACHE: dict[tuple, tuple] = {}
_rebuilding: set[tuple] = set()
_rebuild_tasks: set[asyncio.Task] = set()


#: Containers with more items than this are sized from an even sample.
_SAMPLE = 128

#: Recency stamp over reads and writes in every store.
_seq = itertools.count()


def _nbytes(value: Any) -> int:
    """RAM estimate of a cached value: sys.getsizeof summed over the object
    tree, shared objects counted once. A container with more than _SAMPLE
    items is sized from a sample, which keeps the largest snapshot (12,000
    org units) at a few milliseconds."""
    return _walk(value, set())


def _walk(value: Any, seen: set[int]) -> int:
    if id(value) in seen:
        return 0
    seen.add(id(value))
    total = sys.getsizeof(value)
    if isinstance(value, dict):
        count, items = len(value), value.items()
    elif isinstance(value, (list, tuple, set, frozenset)):
        count, items = len(value), ((None, item) for item in value)
    else:
        # Plain objects: the instance dict and the slot members (pydantic
        # keeps the set of assigned fields in a slot, not in __dict__).
        state = getattr(value, "__dict__", None)
        if state is not None:
            total += _walk(state, seen)
        slots = getattr(type(value), "__slots__", ())
        return total + sum(_walk(getattr(value, s), seen) for s in slots if hasattr(value, s))
    if not count:
        return total
    sample = list(itertools.islice(items, 0, None, max(1, count // _SAMPLE)))
    return total + sum(_walk(k, seen) + _walk(v, seen) for k, v in sample) * count // len(sample)


def _shared_stores(store: dict) -> list[dict]:
    """The stores on one byte budget with `store`: the three module stores,
    or only `store` itself when it is not one of them (tests)."""
    stores = [FACET_CACHE, SNAPSHOT_CACHE, SWR_CACHE]
    return stores if any(s is store for s in stores) else [store]


def _touch_and_evict(store: dict, key: tuple, entry: tuple, max_entries: int) -> None:
    """Insert or refresh `key` as the most recent entry, then drop least
    recently used entries until the store fits its entry cap and the
    shared stores fit JB_CACHE_MAX_MB. The entry just written always
    stays, even when it alone exceeds the byte cap."""
    store.pop(key, None)
    store[key] = (*entry, _nbytes(entry[1]), next(_seq))
    if len(store) > max_entries:
        store.pop(next(iter(store)))
    stores = _shared_stores(store)
    max_bytes = get_settings().cache_max_mb * 1024 * 1024
    used = sum(e[2] for s in stores for e in s.values())
    while sum(map(len, stores)) > 1 and used > max_bytes:
        # Every store is in its own recency order, so the oldest of their
        # first entries is the least recently used entry overall.
        oldest = min((s for s in stores if s), key=lambda s: s[next(iter(s))][3])
        used -= oldest.pop(next(iter(oldest)))[2]


def swr_get(store: dict, key: tuple, epoch: Any) -> tuple[bool, Any]:
    """(fresh, bundle): fresh=True when the cached bundle matches the
    current epoch. Otherwise the stale bundle (serve it now and rebuild
    in the background) or None (nothing cached; the caller builds
    inline)."""
    hit = store.get(key)
    if hit is None:
        return False, None
    # Refresh as most recent so eviction keeps hot pages.
    del store[key]
    store[key] = (*hit[:3], next(_seq))
    old_epoch, bundle = hit[:2]
    return old_epoch == epoch, bundle


def swr_put(
    store: dict, key: tuple, epoch: Any, bundle: Any, max_entries: int = SWR_MAX_ENTRIES
) -> None:
    if bundle is None:
        # A rebuild found the entity gone (a harvest deleted it). None is
        # never a bundle to serve, and the stale one must not outlive it:
        # the next request builds inline and answers 404.
        store.pop(key, None)
        return
    _touch_and_evict(store, key, (epoch, bundle), max_entries)
    _persist(store, key, (epoch, bundle))


def swr_schedule(store: dict, key: tuple, factory: Any) -> bool:
    """Spawn one background rebuild for key; factory is a zero-arg
    coroutine returning (epoch, bundle). False when a rebuild for this
    key is already in flight."""
    if key in _rebuilding:
        return False
    _rebuilding.add(key)

    async def _run() -> None:
        try:
            epoch, bundle = await factory()
            swr_put(store, key, epoch, bundle)
        except Exception:
            logger.exception("swr rebuild failed for %s", key)
        finally:
            _rebuilding.discard(key)

    task = asyncio.create_task(_run())
    _rebuild_tasks.add(task)
    task.add_done_callback(_rebuild_tasks.discard)
    return True


def cache_get(store: dict, key: tuple, ttl_seconds: float) -> Any | None:
    """store[key] when present and fresh, else None."""
    hit = store.get(key)
    if hit is None:
        return None
    if time.monotonic() - hit[0] < ttl_seconds:
        del store[key]
        store[key] = (*hit[:3], next(_seq))
        return hit[1]
    store.pop(key, None)
    return None


def _limit(store: dict, max_entries: int | None) -> int:
    return (
        max_entries
        if max_entries is not None
        else (SNAPSHOT_MAX_ENTRIES if store is SNAPSHOT_CACHE else FACET_MAX_ENTRIES)
    )


def cache_put(store: dict, key: tuple, value: Any, max_entries: int | None = None) -> None:
    _touch_and_evict(store, key, (time.monotonic(), value), _limit(store, max_entries))
    _stale_keys.discard(key)
    _persist(store, key, value)


def invalidate_prefix(prefix: str) -> None:
    """Drop cached entries whose tuple key starts with `prefix`."""
    for store in (SWR_CACHE, SNAPSHOT_CACHE, FACET_CACHE):
        for key in [k for k in store if k and k[0] == prefix]:
            store.pop(key, None)
    for key in [k for k in _stale_keys if k and k[0] == prefix]:
        _stale_keys.discard(key)


# --- persistent second level --------------------------------------------------
#
# enable_store() (app start) mirrors every entry the three stores accept into
# cache_store and lets a memory miss read it back, so a restart starts warm.
# Validity does not change: an entry keeps its own TTL (the row's age counts
# from when it was built) and its key still carries the cache epoch, so a
# harvest bump invalidates the table exactly as it invalidates memory. A
# row of another build is served and rebuilt; see the next section.

STORE_MAX_ENTRY_BYTES = 32 * 1024 * 1024
STORE_MAX_ROWS = 20_000
STORE_MAX_BYTES = 2 * 1024 * 1024 * 1024
STORE_RETENTION = timedelta(days=2)
#: Consecutive failed writes after which the process stays memory-only.
STORE_MAX_FAILURES = 3

_store_engine: AsyncEngine | None = None
_store_build = ""
_store_tasks: set[asyncio.Task] = set()
_store_writes = 0
_store_failures = 0


def enable_store(engine: AsyncEngine) -> None:
    """App start: persist cache entries in `engine`'s database."""
    global _store_engine
    _store_engine = engine


def current_build() -> str:
    """The digest of this deployment's code: the build column of every
    cache_store row, and the name part of a kept export
    (export_cache.py)."""
    global _store_build
    if not _store_build:
        _store_build = _build_digest()
    return _store_build


async def disable_store() -> None:
    """App stop: stop the background rebuilds, let pending writes finish
    (bounded), then off."""
    global _store_engine
    _store_engine = None
    for task in _revalidate_tasks:
        task.cancel()
    if _revalidate_tasks:
        await asyncio.wait(list(_revalidate_tasks), timeout=10)
    if _store_tasks:
        await asyncio.wait(list(_store_tasks), timeout=10)


async def truncate_store() -> None:
    """Drop every row and the memory entries that came from one: the
    state of a deployment that never cached."""
    for key in list(_stale_keys):
        FACET_CACHE.pop(key, None)
        SNAPSHOT_CACHE.pop(key, None)
    _stale_keys.clear()
    if _store_engine is not None:
        async with _store_engine.begin() as conn:
            await conn.execute(delete(CacheStore))


def _build_digest() -> str:
    """sha1 over the package's source files, stored with every row: the
    name of the code that wrote it."""
    root = Path(__file__).resolve().parent.parent
    digest = hashlib.sha1()
    for path in sorted(root.rglob("*.py")):
        digest.update(str(path.relative_to(root)).encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()[:12]


# --- rows of another build -----------------------------------------------------
#
# A deployment restarts the app with a new _build_digest(), and until every
# stored entry is built again the table holds the previous build's answers.
# They are still valid in shape (_loads() refused anything else) and almost
# always in value, so they are served and rebuilt off the request path:
#
# - swr_fetch() reports them as stale, and its callers rebuild a stale
#   bundle with their own factory, exactly as after a harvest bump.
# - cache_fetch() serves them and flags the key. The revalidation
#   middleware (main.py) then re-runs the request with the flagged entries
#   bypassed, so the new code builds them where nobody waits for it, and
#   cache_put() clears the flag.
#
# A deployment that must change answers at once empties the table first
# (truncate_store()).

#: Background re-runs in flight at once. A re-run builds with the same
#: Python the visitors' requests run on, and with four at a time the
#: requests that overlapped them were an order of magnitude slower than
#: the same requests with no re-run pending (benchmark pass after a
#: deployment), so one at a time. A request that finds the cap full keeps
#: its stale answer; the next request schedules the re-run again.
REVALIDATE_MAX_IN_FLIGHT = 1

_stale_keys: set[tuple] = set()
_stale_served: ContextVar[bool] = ContextVar("cache_stale_served", default=False)
_revalidating: ContextVar[bool] = ContextVar("cache_revalidating", default=False)
_revalidating_now: set[tuple] = set()
_revalidate_tasks: set[asyncio.Task] = set()


def stale_served() -> bool:
    """This request answered from at least one entry of another build."""
    return _stale_served.get()


def revalidating() -> bool:
    """This request is the background re-run of one that did."""
    return _revalidating.get()


def mark_stale(key: tuple) -> None:
    """Credit this request with an answer of another build for `key`: the
    revalidation middleware re-runs it, and that re-run skips the key."""
    _stale_keys.add(key)
    _stale_served.set(True)


def unmark_stale(key: tuple) -> None:
    """`key` holds this build's answer again."""
    _stale_keys.discard(key)


def start_request() -> None:
    """Credit this context with no stale answer yet."""
    _stale_served.set(False)


def mark_revalidating() -> None:
    """Make cache_fetch() in this task skip entries of another build, so
    it builds them with the current code. The boot warmer and the
    background re-runs of requests work this way."""
    _revalidating.set(True)
    _stale_served.set(False)


def schedule_revalidation(key: tuple, rerun: Callable[[], Awaitable[None]]) -> bool:
    """Run `rerun`, the request again with its flagged entries bypassed, in
    the background. False when that re-run is already in flight or the cap
    is reached."""

    async def _run() -> None:
        mark_revalidating()
        try:
            await rerun()
        except Exception:
            logger.warning("cache store: background revalidation failed", exc_info=True)
        finally:
            _revalidating_now.discard(key)

    if key in _revalidating_now or len(_revalidate_tasks) >= REVALIDATE_MAX_IN_FLIGHT:
        return False
    _revalidating_now.add(key)
    task = asyncio.create_task(_run())
    _revalidate_tasks.add(task)
    task.add_done_callback(_revalidate_tasks.discard)
    return True


def _store_name(store: dict) -> str | None:
    """The table's name for one of the three module stores; None for any
    other dict, which stays memory-only."""
    if store is FACET_CACHE:
        return "facet"
    if store is SNAPSHOT_CACHE:
        return "snapshot"
    if store is SWR_CACHE:
        return "swr"
    return None


def _jsonable(value: Any) -> Any:
    """What json.dumps sees of a key element: models and dataclasses as
    their fields, sets sorted, the rest as text."""
    if isinstance(value, BaseModel):
        return {"__model__": type(value).__qualname__, **value.model_dump(mode="json")}
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {"__dataclass__": type(value).__qualname__, **dataclasses.asdict(value)}
    if isinstance(value, (set, frozenset)):
        return sorted(str(item) for item in value)
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, (datetime, date, Decimal, bytes)):
        return str(value)
    return repr(value)


def _key_text(key: tuple) -> str:
    """One stable text for a key across processes."""
    return json.dumps(key, default=_jsonable, sort_keys=True, separators=(",", ":"))


def digest(*parts: Any) -> str:
    """One stable token for key parts that change from process to process
    (Python salts str and tuple hashes) or that cannot sit in a key as
    they are (a list, a set)."""
    return hashlib.sha1(_key_text(parts).encode()).hexdigest()[:16]


def _model(fmt: str) -> type[BaseModel] | None:
    """The class behind "json:<dotted name>", however deeply nested."""
    parts = fmt.removeprefix("json:").split(".")
    for cut in range(len(parts) - 1, 0, -1):
        try:
            obj: Any = importlib.import_module(".".join(parts[:cut]))
        except ImportError:
            continue
        for name in parts[cut:]:
            obj = getattr(obj, name, None)
            if obj is None:
                break
        if isinstance(obj, type) and issubclass(obj, BaseModel):
            return obj
    return None


def _dumps(value: Any) -> tuple[str, bytes]:
    """(format, payload). A pydantic response goes through its own JSON when
    that round-trips to the same text: validation runs on the way back, and
    it is several times faster than pickling tens of thousands of rows.
    Everything else goes through pickle, which keeps Python types exact.
    The row records the class, so a row of the previous build comes back as
    that class: cache a value of a new type under a new key."""
    if isinstance(value, BaseModel):
        cls = type(value)
        fmt = f"json:{cls.__module__}.{cls.__qualname__}"
        try:
            payload = value.model_dump_json().encode()
            if cls.model_validate_json(payload).model_dump_json().encode() == payload:
                return fmt, payload
        except Exception:
            pass
    return "pickle", pickle.dumps(value, protocol=5)


_ATOMIC = (str, bytes, int, float, bool, type(None), Decimal, datetime, date, Enum)
_ATOMIC_TYPES = frozenset(_ATOMIC)
_UNTRUSTED = (FunctionType, BuiltinFunctionType, ModuleType)
#: dataclasses.fields() per class: it builds a new tuple on every call.
_DC_FIELDS: dict[type, tuple[dataclasses.Field, ...]] = {}


def _sound(value: Any, seen: set[int]) -> bool:
    """False for anything a restarted process must not serve: an ORM
    instance, a function, or a model that lost a field to a deploy.
    Containers are walked to their leaves. The instances of one model or
    dataclass in one value come from one build, so the first is checked
    for its fields and the rest are trusted by class: the 12,000-row
    publisher snapshot is 900,000 objects, and walking all of them took
    longer than reading its row."""
    trusted: set[type] = set()
    stack = [value]
    while stack:
        item = stack.pop()
        cls = type(item)
        if cls in _ATOMIC_TYPES or id(item) in seen:
            continue
        if isinstance(item, _UNTRUSTED) or hasattr(item, "_sa_instance_state"):
            return False
        if isinstance(item, BaseModel):
            if cls in trusted:
                continue
            trusted.add(cls)
            seen.add(id(item))
            state = item.__dict__
            names = cls.model_fields
            if not state.keys() >= names.keys() and any(
                name not in state and not hasattr(item, name) for name in names
            ):
                return False
            stack.extend(state[name] for name in names if name in state)
        elif dataclasses.is_dataclass(item) and not isinstance(item, type):
            if cls in trusted:
                continue
            trusted.add(cls)
            seen.add(id(item))
            try:
                # dataclasses.fields() builds its tuple on every call.
                fields = _DC_FIELDS.get(cls) or _DC_FIELDS.setdefault(cls, dataclasses.fields(item))
                stack.extend(getattr(item, f.name) for f in fields)
            except AttributeError:
                return False
        elif isinstance(item, _ATOMIC):
            # A subclass of an atomic type: an Enum member.
            continue
        else:
            seen.add(id(item))
            if isinstance(item, dict):
                stack.extend(item.keys())
                stack.extend(item.values())
            elif isinstance(item, (list, tuple, set, frozenset)):
                stack.extend(item)
            else:
                stack.extend(getattr(item, "__dict__", {}).values())
    return True


def _loads(fmt: str, payload: bytes) -> Any:
    """The value back; None when the row cannot be trusted (its class moved
    or lost a field, an ORM object, a broken payload). A JSON row is a model
    validated from its payload, which cannot hold any of those, so it skips
    _sound(): walking a pickled 40,000-row bundle takes longer than reading
    its row."""
    try:
        if fmt.startswith("json:"):
            cls = _model(fmt)
            if cls is None:
                return None
            return cls.model_validate_json(payload)
        value = pickle.loads(payload)
    except Exception:
        return None
    return value if _sound(value, set()) else None


def _persist(store: dict, key: tuple, value: Any) -> None:
    """Mirror one accepted entry into the table from a background task, so
    the request that built it does not wait. A value that cannot be
    serialized stays memory-only, as before."""
    name = _store_name(store)
    if _store_engine is None or name is None or not isinstance(key, tuple):
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    task = loop.create_task(_write(name, key, value))
    _store_tasks.add(task)
    task.add_done_callback(_store_tasks.discard)


async def _write(name: str, key: tuple, value: Any) -> None:
    global _store_engine, _store_writes, _store_failures
    engine = _store_engine
    try:
        fmt, payload = await asyncio.to_thread(_dumps, value)
    except Exception:
        # Not serializable (a closure, an ORM row): memory-only, as before.
        logger.debug("cache store: %s %r cannot be serialized", name, key[:2])
        return
    if fmt == "pickle" and not await asyncio.to_thread(_sound, value, set()):
        # _loads() would refuse it too: nothing gained by storing the row.
        logger.debug("cache store: %s %r holds objects a restart cannot serve", name, key[:2])
        return
    if len(payload) > STORE_MAX_ENTRY_BYTES or engine is None:
        return
    key_text = _key_text(key)
    try:
        row = {
            "key_text": key_text[:4000],
            "build": _store_build,
            "fmt": fmt,
            "payload": payload,
            "nbytes": len(payload),
            "stored_at": func.now(),
        }
        async with engine.begin() as conn:
            await conn.execute(
                pg_insert(CacheStore)
                .values(store=name, key_hash=hashlib.sha1(key_text.encode()).hexdigest(), **row)
                .on_conflict_do_update(index_elements=["store", "key_hash"], set_=row)
            )
        _store_writes += 1
        _store_failures = 0
        if _store_writes % 64 == 0:
            await _prune(engine)
    except (OperationalError, TimeoutError) as exc:
        # Pool or connection trouble: transient, the entry stays in memory.
        logger.debug("cache store: write skipped (%s)", type(exc).__name__)
    except Exception:
        _store_failures += 1
        if _store_failures == STORE_MAX_FAILURES:
            _store_engine = None
            logger.exception("cache store: giving up after %d failed writes", _store_failures)
        else:
            logger.warning("cache store: write failed for %s %r", name, key[:2], exc_info=True)


async def _prune(engine: AsyncEngine) -> None:
    """Rows past the retention, then the oldest rows beyond the byte and
    row caps. Rows of another build stay until then: they are what the
    app serves while it rebuilds after a deployment."""
    order = (CacheStore.stored_at.desc(), CacheStore.store, CacheStore.key_hash)
    running = select(
        CacheStore.store,
        CacheStore.key_hash,
        func.sum(CacheStore.nbytes).over(order_by=order).label("cum"),
    ).subquery()
    async with engine.begin() as conn:
        await conn.execute(
            delete(CacheStore).where(CacheStore.stored_at < datetime.now(UTC) - STORE_RETENTION)
        )
        await conn.execute(
            delete(CacheStore).where(
                tuple_(CacheStore.store, CacheStore.key_hash).in_(
                    select(running.c.store, running.c.key_hash).where(
                        running.c.cum > literal(STORE_MAX_BYTES, BigInteger)
                    )
                )
            )
        )
        await conn.execute(
            delete(CacheStore).where(
                tuple_(CacheStore.store, CacheStore.key_hash).in_(
                    select(CacheStore.store, CacheStore.key_hash)
                    .order_by(*order)
                    .offset(STORE_MAX_ROWS)
                )
            )
        )


async def _load(store: dict, key: tuple) -> tuple[Any, float, bool] | None:
    """(value, age in seconds, written by this build) for the key's row,
    else None. The read runs on its own connection so a failure cannot
    poison the caller's transaction; it turns the store off for this
    process instead."""
    global _store_engine
    engine, name = _store_engine, _store_name(store)
    if engine is None or name is None or not isinstance(key, tuple):
        return None
    try:
        async with engine.connect() as conn:
            row = (
                await conn.execute(
                    select(
                        CacheStore.fmt, CacheStore.payload, CacheStore.stored_at, CacheStore.build
                    ).where(
                        CacheStore.store == name,
                        CacheStore.key_hash == hashlib.sha1(_key_text(key).encode()).hexdigest(),
                    )
                )
            ).one_or_none()
    except ProgrammingError:
        # No cache_store table (a deployment that skipped its migration).
        _store_engine = None
        logger.exception("cache store: table missing; staying memory-only")
        return None
    except SQLAlchemyError:
        logger.warning("cache store: read failed", exc_info=True)
        return None
    if row is None:
        return None
    value = await asyncio.to_thread(_loads, row.fmt, row.payload)
    if value is None:
        return None
    age = max(0.0, (datetime.now(UTC) - row.stored_at).total_seconds())
    return value, age, row.build == _store_build


async def cache_fetch(store: dict, key: tuple, ttl_seconds: float) -> Any | None:
    """cache_get, and on a miss the persisted entry of the same key when it
    is still within its TTL. That entry returns to memory with its original
    age, so it expires exactly as if the process had never restarted.

    A row of another build is served the same way; its key stays flagged
    until cache_put() builds it again. The background re-run of the request
    (main.py) skips the flagged entries, so it is the one that builds them."""
    if _revalidating.get() and key in _stale_keys:
        return None
    hit = cache_get(store, key, ttl_seconds)
    if hit is not None:
        if key in _stale_keys:
            _stale_served.set(True)
        return hit
    loaded = await _load(store, key)
    if loaded is None:
        return None
    value, age, same_build = loaded
    if age >= ttl_seconds or (not same_build and _revalidating.get()):
        return None
    _touch_and_evict(store, key, (time.monotonic() - age, value), _limit(store, None))
    if same_build:
        unmark_stale(key)
    else:
        mark_stale(key)
    return value


async def swr_fetch(store: dict, key: tuple, epoch: Any) -> tuple[bool, Any]:
    """swr_get, and on a miss the persisted (epoch, bundle) of the same
    key: fresh when its epoch is the current one and this build wrote it,
    else the stale bundle to serve while the caller rebuilds."""
    fresh, bundle = swr_get(store, key, epoch)
    if bundle is not None:
        return fresh, bundle
    loaded = await _load(store, key)
    if loaded is None:
        return False, None
    value, _age, same_build = loaded
    if not (isinstance(value, tuple) and len(value) == 2):
        return False, None
    _touch_and_evict(store, key, value, SWR_MAX_ENTRIES)
    return same_build and value[0] == epoch, value[1]
