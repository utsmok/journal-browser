"""Monotonic-TTL caches shared by search facets and the publisher/unit
snapshots, and cache_build(), which builds a cold key once for all the
callers waiting on it. A harvest bump (cache_epoch in the key) invalidates
sooner than the TTL.

Every store is a dict in least-recently-used order, one entry per key;
see Entry for its fields. The one budget the three stores share
(JB_CACHE_MAX_MB) drops the least recently used entry wherever it sits.

The same entries are mirrored into the cache_store table once the app
calls enable_store(), and cache_fetch()/swr_fetch() read them back on a
memory miss, so a restart starts warm. The second level is off unless
enabled: unit tests and one-off scripts keep the memory-only behaviour.
A miss on an entry that has no row rebuilds it, which costs seconds for
the big cited aggregates, so the byte budget drops entries that have a
row before any that exist only in memory.
Rows written by another build of the code (a deployment) are served and
rebuilt in the background; see "rows of another build" below.
"""

import asyncio
import base64
import dataclasses
import hashlib
import importlib
import itertools
import json
import logging
import math
import sys
import time
from collections import defaultdict
from collections.abc import Awaitable, Callable, Coroutine
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from enum import Enum
from pathlib import Path
from typing import Any, NamedTuple

from pydantic import BaseModel
from sqlalchemy import BigInteger, delete, func, literal, or_, select, tuple_
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Row
from sqlalchemy.engine.result import SimpleResultMetaData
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


class Entry(NamedTuple):
    """One cached value. `stamp` is the monotonic time the value was
    built, or the cache epoch of a stale-while-revalidate bundle. `seq`
    orders reads and writes. `mirrored` is true while the table holds
    this value: from the write that stored it, or from the read that
    loaded it back."""

    stamp: Any
    value: Any
    size: int
    seq: int
    mirrored: bool = False


# Stores live here so the TTL/get/put pattern has exactly one home.
FACET_CACHE: dict[tuple, Entry] = {}
SNAPSHOT_CACHE: dict[tuple, Entry] = {}
SWR_CACHE: dict[tuple, Entry] = {}


logger = logging.getLogger(__name__)

# Stale-while-revalidate detail bundles. A harvest bump changes cache_epoch,
# which invalidates every epoch-keyed cache at once; without SWR each detail
# page pays its full cold build right after every harvest wave (60+ s under
# load). SWR serves the previous epoch's bundle immediately and rebuilds in
# the background, so visitors never wait on a rebuild they did not cause.
_rebuilding: set[tuple] = set()
_rebuild_tasks: set[asyncio.Task] = set()


#: Containers with more items than this are sized from an even sample.
_SAMPLE = 512

#: Concurrent background SWR / stale-cache rebuilds allowed at once.
REBUILD_MAX_IN_FLIGHT = 2
_rebuild_sem: tuple[asyncio.AbstractEventLoop, asyncio.Semaphore] | None = None


def _get_rebuild_sem() -> asyncio.Semaphore:
    global _rebuild_sem
    loop = asyncio.get_running_loop()
    if _rebuild_sem is None or _rebuild_sem[0] is not loop:
        _rebuild_sem = (loop, asyncio.Semaphore(REBUILD_MAX_IN_FLIGHT))
    return _rebuild_sem[1]


#: Recency stamp over reads and writes in every store.
_seq = itertools.count()

#: Entries written into the memory stores since the process started:
#: (count, estimated bytes).
_inserted = [0, 0]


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
    elif isinstance(value, Row):
        values = tuple(value)
        count, items = len(values), ((None, item) for item in values)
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
    step = max(1, count // _SAMPLE)
    start = step // 2 if count > _SAMPLE else 0
    sample = list(itertools.islice(items, start, None, step))
    return total + sum(_walk(k, seen) + _walk(v, seen) for k, v in sample) * count // len(sample)


def _shared_stores(store: dict) -> list[dict]:
    """The stores on one byte budget with `store`: the three module stores,
    or only `store` itself when it is not one of them (tests)."""
    stores = [FACET_CACHE, SNAPSHOT_CACHE, SWR_CACHE]
    return stores if any(s is store for s in stores) else [store]


def _lru_entry(stores: list[dict], mirrored: bool, keep: tuple) -> tuple[dict, tuple, int] | None:
    """The least recently used entry of the `stores` that has a row in
    the table (`mirrored`) or that has none, `keep` aside: (store, key,
    size). Every store lists its entries from least to most recent."""
    oldest: tuple[int, dict, tuple, int] | None = None
    for store in stores:
        for key, entry in store.items():
            if key != keep and entry.mirrored == mirrored:
                if oldest is None or entry.seq < oldest[0]:
                    oldest = (entry.seq, store, key, entry.size)
                break
    if oldest is None:
        return None
    _, store, key, size = oldest
    return store, key, size


def _touch_and_evict(
    store: dict,
    key: tuple,
    entry: tuple,
    max_entries: int,
    mirrored: bool = False,
    *,
    count_build: bool = True,
) -> None:
    """Insert or refresh `key` as the most recent entry, then drop least
    recently used entries until the store fits its entry cap and the
    shared stores fit JB_CACHE_MAX_MB. The entry just written always
    stays, even when it alone exceeds the byte cap.

    `mirrored` says the table holds this value, as a read back knows.
    The byte budget drops such entries first: the next request for one
    reads it back. An entry without a row exists only here and a miss
    rebuilds it, so those go once nothing else is left. Until its write
    lands every entry is one of those, which keeps a warm pass from
    dropping what it has just built."""
    store.pop(key, None)
    size = _nbytes(entry[1])
    store[key] = Entry(*entry, size, next(_seq), mirrored)
    if count_build:
        _inserted[0] += 1
        _inserted[1] += size
    if len(store) > max_entries:
        store.pop(next(iter(store)))
    stores = _shared_stores(store)
    max_bytes = get_settings().cache_max_mb * 1024 * 1024
    used = sum(e.size for s in stores for e in s.values())
    while used > max_bytes and sum(map(len, stores)) > 1:
        # Every store is in its own recency order, so the oldest of their
        # first entries is the least recently used entry overall.
        victim = _lru_entry(stores, True, key) or _lru_entry(stores, False, key)
        if victim is None:
            break
        victim[0].pop(victim[1])
        used -= victim[2]


def inserted() -> tuple[int, int]:
    """(count, estimated bytes) of the entries written into the memory
    stores since the process started."""
    return _inserted[0], _inserted[1]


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
    store[key] = hit._replace(seq=next(_seq))
    old_epoch, bundle = hit[:2]
    return old_epoch == epoch and key not in _stale_keys, bundle


def swr_put(
    store: dict, key: tuple, epoch: Any, bundle: Any, max_entries: int = SWR_MAX_ENTRIES
) -> None:
    if bundle is None:
        # A rebuild found the entity gone (a harvest deleted it). None is
        # never a bundle to serve, and the stale one must not outlive it:
        # the next request builds inline and answers 404.
        store.pop(key, None)
        _stale_keys.discard(key)
        _delete_persisted(store, key)
        return
    _touch_and_evict(store, key, (epoch, bundle), max_entries)
    _stale_keys.discard(key)
    _persist(store, key, (epoch, bundle), bundle)


def swr_schedule(store: dict, key: tuple, factory: Any) -> bool:
    """Spawn one background rebuild for key; factory is a zero-arg
    coroutine returning (epoch, bundle). False when a rebuild for this
    key is already in flight."""
    if key in _rebuilding:
        return False
    _rebuilding.add(key)

    async def _run() -> None:
        try:
            async with _get_rebuild_sem():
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
        store[key] = hit._replace(seq=next(_seq))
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
    _persist(store, key, value, value)


def invalidate_prefix(prefix: str) -> None:
    """Drop cached entries whose tuple key starts with `prefix`, both in
    memory and in the persistent cache_store table."""
    for store in (SWR_CACHE, SNAPSHOT_CACHE, FACET_CACHE):
        for key in [k for k in store if k and k[0] == prefix]:
            store.pop(key, None)
    for key in [k for k in _stale_keys if k and k[0] == prefix]:
        _stale_keys.discard(key)
    _delete_persisted_prefix(prefix)


# --- persistent second level --------------------------------------------------
#
# enable_store() (app start) mirrors every entry the three stores accept into
# cache_store and lets a memory miss read it back, so a restart starts warm.
# Validity does not change: an entry keeps its own TTL (the row's age counts
# from when it was built) and its key still carries the cache epoch, so a
# harvest bump invalidates the table exactly as it invalidates memory. A
# row of another build is served and rebuilt; see the next section.

#: The largest entry a default page builds is the publisher snapshot of an
#: institution (35 MB for ut). Reading a row of that size back takes about
#: a second, where building the entry again takes seconds to a minute.
STORE_MAX_ENTRY_BYTES = 64 * 1024 * 1024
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
_prune_lock = asyncio.Lock()


def enable_store(engine: AsyncEngine) -> None:
    """App start: persist cache entries in `engine`'s database."""
    global _store_engine
    _store_engine = engine
    current_build()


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
    tasks = [*_revalidate_tasks, *_rebuild_tasks, *_rebuilds.values()]
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.wait(tasks, timeout=10)
    if _store_tasks:
        await asyncio.wait(list(_store_tasks), timeout=10)


async def truncate_store() -> None:
    """Drop every row and the memory entries that came from one: the
    state of a deployment that never cached. An entry that stays in
    memory is from then on the only copy of its value."""
    for key in list(_stale_keys):
        FACET_CACHE.pop(key, None)
        SNAPSHOT_CACHE.pop(key, None)
        SWR_CACHE.pop(key, None)
    _stale_keys.clear()
    for store in (FACET_CACHE, SNAPSHOT_CACHE, SWR_CACHE):
        for key, entry in store.items():
            if entry.mirrored:
                store[key] = entry._replace(mirrored=False)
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
_stale_flag: ContextVar[list[bool] | None] = ContextVar("cache_stale_flag", default=None)
_revalidating: ContextVar[bool] = ContextVar("cache_revalidating", default=False)
_max_age_override: ContextVar[float | None] = ContextVar("cache_max_age_override", default=None)
_revalidating_now: set[tuple] = set()
_revalidate_tasks: set[asyncio.Task] = set()


def stale_served() -> bool:
    """This request answered from at least one entry of another build."""
    flag = _stale_flag.get()
    return bool(flag and flag[0])


def revalidating() -> bool:
    """This request is the background re-run of one that did."""
    return _revalidating.get()


def _set_stale_served() -> None:
    flag = _stale_flag.get()
    if flag is not None:
        flag[0] = True
    else:
        _stale_flag.set([True])


def mark_stale(key: tuple) -> None:
    """Credit this request with an answer of another build for `key`: the
    revalidation middleware re-runs it, and that re-run skips the key."""
    _stale_keys.add(key)
    _set_stale_served()


def unmark_stale(key: tuple) -> None:
    """`key` holds this build's answer again."""
    _stale_keys.discard(key)


def start_request() -> None:
    """Credit this context with no stale answer yet."""
    _stale_flag.set([False])


def mark_revalidating(*, max_age_s: float | None = None) -> None:
    """Make cache_fetch() in this task skip entries of another build, so
    it builds them with the current code. The boot warmer and the
    background re-runs of requests work this way. When `max_age_s` is set,
    same-build entries older than that are also rebuilt."""
    _revalidating.set(True)
    _stale_flag.set([False])
    _max_age_override.set(max_age_s)


@contextmanager
def revalidating_scope(*, max_age_s: float | None = None):
    """Scoped mark_revalidating() that restores the caller's contextvars on exit."""
    t_rev = _revalidating.set(True)
    t_flag = _stale_flag.set([False])
    t_age = _max_age_override.set(max_age_s)
    try:
        yield
    finally:
        _revalidating.reset(t_rev)
        _stale_flag.reset(t_flag)
        _max_age_override.reset(t_age)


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


_ALLOWED_MODULE_PREFIX = "journal_browser."
#: dataclasses.fields() per class: it builds a new tuple on every call.
_DC_FIELDS: dict[type, tuple[dataclasses.Field, ...]] = {}


def _resolve_class(dotted: str) -> type | None:
    """Resolve an importable class strictly inside journal_browser.*."""
    if not dotted.startswith(_ALLOWED_MODULE_PREFIX):
        return None
    parts = dotted.split(".")
    for cut in range(len(parts) - 1, 0, -1):
        mod_name = ".".join(parts[:cut])
        if not mod_name.startswith(_ALLOWED_MODULE_PREFIX.rstrip(".")):
            continue
        try:
            obj: Any = importlib.import_module(mod_name)
        except ImportError:
            continue
        for name in parts[cut:]:
            obj = getattr(obj, name, None)
            if obj is None:
                break
        if isinstance(obj, type):
            return obj
    return None


def _model(fmt: str) -> type[BaseModel] | None:
    """The Pydantic model behind "json:journal_browser.<dotted name>"."""
    if not fmt.startswith(f"json:{_ALLOWED_MODULE_PREFIX}"):
        return None
    cls = _resolve_class(fmt.removeprefix("json:"))
    if cls is not None and issubclass(cls, BaseModel):
        return cls
    return None


def _encode(value: Any) -> Any:
    """Convert Python values into tagged JSON structures. Raises TypeError
    for uncacheable types (ORM instances, closures, external classes) so
    they remain memory-only."""
    cls = type(value)
    if cls in (str, bool, int, type(None)):
        return value
    if cls is float:
        if not math.isfinite(value):
            raise TypeError("non-finite float cannot be JSON-cached")
        return value
    if isinstance(value, bytes):
        return {"__jb__": "bytes", "v": base64.b64encode(value).decode("ascii")}
    if isinstance(value, datetime):
        return {"__jb__": "datetime", "v": value.isoformat()}
    if isinstance(value, date):
        return {"__jb__": "date", "v": value.isoformat()}
    if isinstance(value, Decimal):
        return {"__jb__": "decimal", "v": str(value)}
    if isinstance(value, Enum):
        if not cls.__module__.startswith(_ALLOWED_MODULE_PREFIX):
            raise TypeError(f"enum outside {_ALLOWED_MODULE_PREFIX}: {cls.__qualname__}")
        return {
            "__jb__": "enum",
            "c": f"{cls.__module__}.{cls.__qualname__}",
            "v": _encode(value.value),
        }
    if isinstance(value, BaseModel):
        if not cls.__module__.startswith(_ALLOWED_MODULE_PREFIX):
            raise TypeError(f"model outside {_ALLOWED_MODULE_PREFIX}: {cls.__qualname__}")
        return {
            "__jb__": "model",
            "c": f"{cls.__module__}.{cls.__qualname__}",
            "v": value.model_dump(mode="json"),
        }
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        if not cls.__module__.startswith(_ALLOWED_MODULE_PREFIX) or hasattr(
            value, "_sa_instance_state"
        ):
            raise TypeError(f"dataclass outside {_ALLOWED_MODULE_PREFIX}: {cls.__qualname__}")
        fields = _DC_FIELDS.get(cls) or _DC_FIELDS.setdefault(cls, dataclasses.fields(value))
        return {
            "__jb__": "dc",
            "c": f"{cls.__module__}.{cls.__qualname__}",
            "v": {f.name: _encode(getattr(value, f.name)) for f in fields},
        }
    if isinstance(value, Row):
        # A row of a Core query is plain data with no session behind it.
        # It comes back as a Row with the same column names.
        return {
            "__jb__": "row",
            "k": list(value._mapping.keys()),
            "v": [_encode(cell) for cell in value],
        }
    if cls is defaultdict:
        factory = value.default_factory
        if factory is not None and factory.__name__ not in _DEFAULTDICT_FACTORIES:
            raise TypeError(f"cannot JSON-cache a defaultdict of {factory!r}")
        return {
            "__jb__": "defaultdict",
            "f": "" if factory is None else factory.__name__,
            "v": [[_encode(k), _encode(v)] for k, v in value.items()],
        }
    if cls is tuple:
        return {"__jb__": "tuple", "v": [_encode(item) for item in value]}
    if cls is set:
        return {"__jb__": "set", "v": [_encode(item) for item in value]}
    if cls is frozenset:
        return {"__jb__": "frozenset", "v": [_encode(item) for item in value]}
    if cls is list:
        return [_encode(item) for item in value]
    if cls is dict:
        if all(type(k) is str for k in value) and "__jb__" not in value:
            return {k: _encode(v) for k, v in value.items()}
        return {"__jb__": "dict", "v": [[_encode(k), _encode(v)] for k, v in value.items()]}
    raise TypeError(f"cannot JSON-cache {cls.__module__}.{cls.__qualname__}")


#: The default factories of the defaultdicts a cached value may hold, by
#: name; "" is no factory.
_DEFAULTDICT_FACTORIES: dict[str, Any] = {
    "": None,
    "bool": bool,
    "dict": dict,
    "float": float,
    "int": int,
    "list": list,
    "set": set,
    "str": str,
    "tuple": tuple,
}


def _decode(raw: Any) -> Any:
    """Restore tagged JSON back into exact Python types, rejecting unknown
    tags or classes outside journal_browser.*."""
    if isinstance(raw, list):
        return [_decode(item) for item in raw]
    if not isinstance(raw, dict):
        return raw
    tag = raw.get("__jb__")
    if tag is None:
        return {k: _decode(v) for k, v in raw.items()}
    val = raw.get("v")
    match tag:
        case "tuple":
            if not isinstance(val, list):
                raise ValueError("invalid tuple")
            return tuple(_decode(item) for item in val)
        case "set":
            if not isinstance(val, list):
                raise ValueError("invalid set")
            return {_decode(item) for item in val}
        case "frozenset":
            if not isinstance(val, list):
                raise ValueError("invalid frozenset")
            return frozenset(_decode(item) for item in val)
        case "dict":
            if not isinstance(val, list):
                raise ValueError("invalid dict")
            return {_decode(k): _decode(v) for k, v in val}
        case "defaultdict":
            name = str(raw.get("f", ""))
            if name not in _DEFAULTDICT_FACTORIES or not isinstance(val, list):
                raise ValueError("invalid defaultdict")
            return defaultdict(
                _DEFAULTDICT_FACTORIES[name], ((_decode(k), _decode(v)) for k, v in val)
            )
        case "row":
            keys = raw.get("k")
            if (
                not isinstance(keys, list)
                or not all(isinstance(k, str) for k in keys)
                or not isinstance(val, list)
            ):
                raise ValueError("invalid row")
            # What Row.__reduce__ hands pickle: the column names and the
            # cells.
            row = Row.__new__(Row)
            row.__setstate__(
                {
                    "_parent": SimpleResultMetaData(keys),
                    "_data": tuple(_decode(cell) for cell in val),
                }
            )
            return row
        case "bytes":
            if not isinstance(val, str):
                raise ValueError("invalid bytes")
            return base64.b64decode(val.encode("ascii"), validate=True)
        case "datetime":
            if not isinstance(val, str):
                raise ValueError("invalid datetime")
            return datetime.fromisoformat(val)
        case "date":
            if not isinstance(val, str):
                raise ValueError("invalid date")
            return date.fromisoformat(val)
        case "decimal":
            if not isinstance(val, str):
                raise ValueError("invalid decimal")
            return Decimal(val)
        case "enum":
            cls = _resolve_class(str(raw.get("c", "")))
            if cls is None or not issubclass(cls, Enum):
                raise ValueError("invalid enum")
            return cls(_decode(val))
        case "model":
            cls = _resolve_class(str(raw.get("c", "")))
            if cls is None or not issubclass(cls, BaseModel):
                raise ValueError("invalid model")
            return cls.model_validate(val)
        case "dc":
            cls = _resolve_class(str(raw.get("c", "")))
            if cls is None or not dataclasses.is_dataclass(cls) or not isinstance(val, dict):
                raise ValueError("invalid dataclass")
            fields = _DC_FIELDS.get(cls) or _DC_FIELDS.setdefault(cls, dataclasses.fields(cls))
            expected = {f.name for f in fields}
            if set(val.keys()) != expected:
                raise ValueError("dataclass fields changed")
            return cls(**{k: _decode(v) for k, v in val.items()})
    raise ValueError(f"unknown cache tag: {tag!r}")


def _dumps(value: Any) -> tuple[str, bytes]:
    """(format, payload). A journal_browser Pydantic response goes through
    its own JSON when that round-trips cleanly; everything else uses
    tagged JSON ("json:py") with no pickle."""
    if isinstance(value, BaseModel):
        cls = type(value)
        if not cls.__module__.startswith(_ALLOWED_MODULE_PREFIX):
            raise TypeError(f"model outside {_ALLOWED_MODULE_PREFIX}: {cls.__qualname__}")
        fmt = f"json:{cls.__module__}.{cls.__qualname__}"
        try:
            payload = value.model_dump_json().encode()
            if cls.model_validate_json(payload).model_dump_json().encode() == payload:
                return fmt, payload
        except Exception:
            pass
    return "json:py", json.dumps(_encode(value), separators=(",", ":"), allow_nan=False).encode()


def _loads(fmt: str, payload: bytes) -> Any:
    """The value back; None when the row cannot be trusted (unknown format,
    class outside journal_browser.*, schema mismatch, broken payload)."""
    try:
        if fmt == "json:py":
            return _decode(json.loads(payload))
        if fmt.startswith(f"json:{_ALLOWED_MODULE_PREFIX}"):
            cls = _model(fmt)
            if cls is None:
                return None
            return cls.model_validate_json(payload)
        return None
    except Exception:
        return None


def _spawn_store_task(coro: Coroutine[Any, Any, None]) -> None:
    if _store_engine is None:
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    task = loop.create_task(coro)
    _store_tasks.add(task)
    task.add_done_callback(_store_tasks.discard)


def _persist(store: dict, key: tuple, value: Any, held: Any) -> None:
    """Mirror one accepted entry into the table from a background task, so
    the request that built it does not wait. `held` is the object the
    memory entry keeps: `value`, or the bundle of a stale detail entry,
    whose row starts with its epoch. A value that cannot be serialized
    stays memory-only."""
    if _store_engine is None or _store_name(store) is None or not isinstance(key, tuple):
        return
    _spawn_store_task(_write(store, key, value, held))


def _delete_persisted(store: dict, key: tuple) -> None:
    name = _store_name(store)
    if _store_engine is None or name is None or not isinstance(key, tuple):
        return
    _spawn_store_task(_delete_row(name, key))


def _delete_persisted_prefix(prefix: str) -> None:
    if _store_engine is None:
        return
    _spawn_store_task(_delete_prefix_rows(prefix))


async def _delete_row(name: str, key: tuple) -> None:
    engine = _store_engine
    if engine is None:
        return
    key_hash = hashlib.sha1(_key_text(key).encode()).hexdigest()
    try:
        async with engine.begin() as conn:
            await conn.execute(
                delete(CacheStore).where(CacheStore.store == name, CacheStore.key_hash == key_hash)
            )
    except SQLAlchemyError:
        logger.debug("cache store: delete skipped for %s %r", name, key[:2], exc_info=True)


async def _delete_prefix_rows(prefix: str) -> None:
    engine = _store_engine
    if engine is None:
        return
    encoded = json.dumps(prefix)
    escaped = encoded.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    try:
        async with engine.begin() as conn:
            await conn.execute(
                delete(CacheStore).where(
                    or_(
                        CacheStore.key_text.like(f"[{escaped},%", escape="\\"),
                        CacheStore.key_text == f"[{encoded}]",
                    )
                )
            )
    except SQLAlchemyError:
        logger.debug("cache store: prefix delete skipped for %s", prefix, exc_info=True)


async def _write(store: dict, key: tuple, value: Any, held: Any) -> None:
    global _store_engine, _store_writes, _store_failures
    engine, name = _store_engine, _store_name(store)
    try:
        fmt, payload = await asyncio.to_thread(_dumps, value)
    except Exception:
        # Not serializable (a closure, an ORM instance): memory-only.
        logger.debug("cache store: %s %r cannot be serialized", name, key[:2])
        return
    if len(payload) > STORE_MAX_ENTRY_BYTES:
        logger.warning(
            "cache store: %s %r exceeds STORE_MAX_ENTRY_BYTES (%d > %d); skipping DB mirror",
            name,
            key[:2],
            len(payload),
            STORE_MAX_ENTRY_BYTES,
        )
        return
    if engine is None or name is None:
        return
    key_text = _key_text(key)
    try:
        row = {
            "key_text": key_text[:4000],
            "build": current_build(),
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
        # The entry in memory for this key has its row now, unless a later
        # request replaced it while this one was being written.
        hit = store.get(key)
        if hit is not None and hit.value is held:
            store[key] = hit._replace(mirrored=True)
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
    """Rows past the retention, older superseded builds (keeping at most
    the current build and the single most recent previous build), then
    the oldest rows beyond the byte and row caps."""
    if _prune_lock.locked():
        return
    async with _prune_lock:
        build = current_build()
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
            prev_build = await conn.scalar(
                select(CacheStore.build)
                .where(CacheStore.build != build)
                .order_by(CacheStore.stored_at.desc())
                .limit(1)
            )
            keep_builds = [build] if prev_build is None else [build, prev_build]
            await conn.execute(delete(CacheStore).where(CacheStore.build.not_in(keep_builds)))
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
    return value, age, row.build == current_build()


async def _fetch(store: dict, key: tuple, max_age_seconds: float) -> tuple[Any, float] | None:
    """cache_fetch's lookup: (value, age in seconds) for the key's entry
    when it is younger than `max_age_seconds`, else None. A memory entry
    that is older is dropped, as cache_get drops one past its TTL."""
    if _revalidating.get() and key in _stale_keys:
        return None
    override = _max_age_override.get()
    effective_max_age = min(max_age_seconds, override) if override is not None else max_age_seconds
    hit = store.get(key)
    if hit is not None:
        age = time.monotonic() - hit.stamp
        if age >= max_age_seconds:
            store.pop(key, None)
        elif age >= effective_max_age:
            # Periodic refresh: skip hitting this entry in the warmer so it
            # rebuilds, but leave it in RAM so concurrent visitors still hit it.
            return None
        else:
            # Refresh as most recent so eviction keeps hot pages.
            del store[key]
            store[key] = hit._replace(seq=next(_seq))
            if key in _stale_keys:
                _set_stale_served()
            return hit.value, age
    loaded = await _load(store, key)
    if loaded is None:
        return None
    value, age, same_build = loaded
    if age >= effective_max_age or (not same_build and _revalidating.get()):
        return None
    _touch_and_evict(
        store,
        key,
        (time.monotonic() - age, value),
        _limit(store, None),
        True,
        count_build=False,
    )
    if same_build:
        unmark_stale(key)
    else:
        mark_stale(key)
    return value, age


async def cache_fetch(store: dict, key: tuple, ttl_seconds: float) -> Any | None:
    """cache_get, and on a miss the persisted entry of the same key when it
    is still within its TTL. That entry returns to memory with its original
    age, so it expires exactly as if the process had never restarted.

    A row of another build is served the same way; its key stays flagged
    until cache_put() builds it again. The background re-run of the request
    (main.py) skips the flagged entries, so it is the one that builds them."""
    found = await _fetch(store, key, ttl_seconds)
    return None if found is None else found[0]


async def cache_fetch_stale(
    store: dict, key: tuple, ttl_seconds: float, max_age_seconds: float
) -> tuple[Any | None, bool]:
    """cache_fetch with a second limit: (value, fresh). An entry older than
    `ttl_seconds` but younger than `max_age_seconds` is returned with
    fresh=False and stays cached, so the caller can answer with it now and
    rebuild off the request path (cache_build_stale)."""
    found = await _fetch(store, key, max_age_seconds)
    if found is None:
        return None, False
    return found[0], found[1] < ttl_seconds


async def swr_fetch(store: dict, key: tuple, epoch: Any) -> tuple[bool, Any]:
    """swr_get, and on a miss the persisted (epoch, bundle) of the same
    key: fresh when its epoch is the current one and this build wrote it,
    else the stale bundle to serve while the caller rebuilds."""
    if _revalidating.get() and key in _stale_keys:
        return False, None
    fresh, bundle = swr_get(store, key, epoch)
    if bundle is not None:
        if not fresh and _revalidating.get():
            return False, None
        return fresh, bundle
    loaded = await _load(store, key)
    if loaded is None:
        return False, None
    value, _age, same_build = loaded
    if not (isinstance(value, tuple) and len(value) == 2):
        return False, None
    if not same_build and _revalidating.get():
        return False, None
    _touch_and_evict(store, key, value, SWR_MAX_ENTRIES, True, count_build=False)
    if same_build:
        _stale_keys.discard(key)
    else:
        _stale_keys.add(key)
    return same_build and value[0] == epoch, value[1]


# --- build once ----------------------------------------------------------------
#
# cache_fetch() answers "nothing cached" to every caller of a cold key, so
# each caller built the same entry: eight simultaneous cold builds of the
# cited summary took 31 to 82 seconds each, where one alone takes 8.
# cache_build() builds a key once and the other callers wait for that result.


@dataclasses.dataclass(slots=True)
class _Build:
    #: What the waiting callers hold. The building caller resolves it with
    #: the value or the exception.
    future: asyncio.Future
    waiters: int = 0


_building: dict[tuple, _Build] = {}


def _cancelling() -> bool:
    """This task has been asked to stop (as opposed to the task it is
    waiting on)."""
    task = asyncio.current_task()
    return task is not None and task.cancelling() > 0


async def cache_build(
    store: dict, key: tuple, ttl_seconds: float, build: Callable[[], Awaitable[Any]]
) -> Any:
    """cache_fetch, and on a miss `build()` once per key: callers that
    arrive while it runs wait for its result instead of building the same
    key again.

    A caller that stops waiting does not stop the build. When the building
    caller is cancelled, the others start or join a new build. A None
    result is not cached, as with cache_put()."""
    while True:
        cached = await cache_fetch(store, key, ttl_seconds)
        if cached is not None:
            return cached
        running = _building.get(key)
        if running is None:
            break
        running.waiters += 1
        try:
            return await asyncio.shield(running.future)
        except asyncio.CancelledError:
            # The shield leaves `running` alone when this caller is
            # cancelled; a future cancelled by its builder means the build
            # has to start again.
            if running.future.cancelled() and not _cancelling():
                continue
            raise
    return await _build_once(store, key, build)


async def _build_once(store: dict, key: tuple, build: Callable[[], Awaitable[Any]]) -> Any:
    """`build()` under the key's slot, for a caller that has just missed
    or that replaces the entry on purpose. The entry in memory stays
    until the new value replaces it."""
    slot = _Build(asyncio.get_running_loop().create_future())
    _building[key] = slot
    try:
        value = await build()
    except BaseException as exc:
        _building.pop(key, None)
        if isinstance(exc, Exception):
            slot.future.set_exception(exc)
            # The building caller reports it; the waiters still receive it.
            slot.future.exception()
        else:
            slot.future.cancel()
        raise
    _building.pop(key, None)
    if value is not None:
        cache_put(store, key, value)
    slot.future.set_result(value)
    if slot.waiters:
        logger.info("cache build: %d callers joined one build of %r", slot.waiters, key[:2])
    return value


_rebuilds: dict[tuple, asyncio.Task] = {}


def schedule_rebuild(store: dict, key: tuple, build: Callable[[], Awaitable[Any]]) -> bool:
    """Build `key` in the background for the next request. A request that
    needs the same key meanwhile waits for that build instead of starting
    another. The old entry stays in memory until the new one replaces it,
    so a request answered from it does not wait. False when that rebuild
    is already running."""
    if key in _rebuilds or key in _building:
        return False

    async def _run() -> None:
        # Build with the running code, as the boot warmer does.
        mark_revalidating()
        try:
            async with _get_rebuild_sem():
                if key in _building:
                    return
                await _build_once(store, key, build)
        except Exception:
            logger.warning("cache rebuild failed for %r", key[:2], exc_info=True)

    task = asyncio.create_task(_run())
    _rebuilds[key] = task
    task.add_done_callback(lambda _: _rebuilds.pop(key, None))
    return True


async def cache_build_stale(
    store: dict,
    key: tuple,
    ttl_seconds: float,
    max_age_seconds: float,
    build: Callable[[], Awaitable[Any]],
) -> Any:
    """cache_build() for an entry that may be answered a little old. A
    fresh entry is returned. An expired one younger than
    `max_age_seconds` is returned now and rebuilt in the background.
    With nothing cached the build runs here, once per key."""
    value, fresh = await cache_fetch_stale(store, key, ttl_seconds, max_age_seconds)
    if value is not None and fresh:
        return value
    if value is not None:
        schedule_rebuild(store, key, build)
        return value
    return await cache_build(store, key, ttl_seconds, build)
