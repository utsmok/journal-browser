"""The semantic search's corpus in memory: every journal that passes
base_query for an institution, with its embedding.

The HNSW scan the search used fetches the heap row of every candidate it
visits to apply the filters, and pgvector's iterative scan has no stop at
a distance bound: for a query like "open science" the 678 journals within the
distance cap hide among the 20,000 nearest (hnsw.max_scan_tuples), so one
search read 20,000 rows at random, 10 s on a cold cache and 35 s on a busy
disk. The corpus is small enough to score exactly in memory: 62,000
journals by 384 floats is 95 MB, and the distances for one query take a
few milliseconds whatever the cache state.

The corpus is built from base_query itself (the same cutoffs and the
admin ignore list), so the search only ranks its rows and then loads the
page's journals from base_query by issn_l. It is keyed on the harvest
epoch: when the epoch moves the new corpus builds in the background and
the previous one answers meanwhile. The boot warmer builds it after a
restart (main.py).

A built corpus is also kept as a file under <landing_dir>/cache/corpus
(one structured array, the rows normalized), so the next start loads it
in a tenth of a second instead of copying 95 MB out of Postgres (2 s of
CPU there, 20 µs per vector sent). The file's name carries the scope, the
epoch, the ignore list and the build: anything that changes the rows asks
for a new file.
"""

import asyncio
import logging
import os
from collections import OrderedDict
from collections.abc import Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path

import numpy as np
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ...config import get_settings
from ...db import get_engine
from ...queries import cache_epoch
from ..cache import current_build, digest
from ..embeddings import DIMENSION
from .query import base_query

logger = logging.getLogger(__name__)

#: Corpora kept at once: the default toggles of the primary institution
#: plus one active custom toggle, bounded to fit the 2 GB container cap.
MAX_CORPORA = 2

#: COPY BINARY: the signature, then flags and the header length, then the
#: tuples (field count, then per field its length and bytes), then -1.
COPY_SIGNATURE = b"PGCOPY\n\xff\r\n\x00"
COPY_TRAILER = b"\xff\xff"

#: The fields of a kept corpus file, in order; a file of another model
# (its vectors have another dimension) is not a hit.
FILE_FIELDS = ("issn", "journal", "vector")


@dataclass(frozen=True, slots=True)
class Corpus:
    """`issns[i]` is the journal of row `rows[i]`, a unit vector (a zero
    embedding stays zero, so it never passes a distance cap below 1).
    `journals[i]` says whether that row is a journal (type "journal") or
    another kind of publication: the recommender ranks journals only."""

    issns: np.ndarray
    rows: np.ndarray
    journals: np.ndarray

    def rank(
        self, query: Sequence[float], max_distance: float, cap: int, *, journals_only: bool = False
    ) -> tuple[list, list]:
        """(issn_l, distance) of the rows within `max_distance` of `query`
        (cosine, whatever its magnitude), nearest first and by issn_l among
        equals, at most `cap` of them. journals_only drops the rows that are
        not journals before the cap applies."""
        q = np.asarray(query, dtype=np.float32)
        norm = float(np.linalg.norm(q))
        if norm == 0 or len(self.issns) == 0:
            # pgvector answers NaN for a zero vector, which passes nothing.
            return [], []
        distance = 1.0 - self.rows @ (q / norm)
        near = np.flatnonzero(distance <= max_distance)
        if journals_only:
            near = near[self.journals[near]]
        order = np.lexsort((self.issns[near], distance[near]))[:cap]
        chosen = near[order]
        return [s.decode().rstrip() for s in self.issns[chosen]], distance[chosen].tolist()


_corpora: OrderedDict[tuple, Corpus] = OrderedDict()
_building: dict[tuple, asyncio.Task] = {}


async def get_corpus(
    session: AsyncSession, *, institution_id: int, active: bool, vouched: bool
) -> Corpus:
    """The corpus for the scope as of the current epoch. Built on first
    use (the caller waits), rebuilt on an epoch bump or an ignore-list
    edit with the previous corpus answering meanwhile."""
    epoch = await cache_epoch(session)
    key = (institution_id, active, vouched, epoch, _ignored_key())
    corpus = _corpora.get(key)
    if corpus is not None:
        _corpora.move_to_end(key)
        return corpus
    task = _building.get(key)
    if task is None:
        task = asyncio.create_task(_build(key))
        _building[key] = task
        task.add_done_callback(partial(_built, key))
    previous = next((c for k, c in reversed(_corpora.items()) if k[:3] == key[:3]), None)
    if previous is not None:
        return previous
    # Nothing to serve from yet: shielded, so a visitor hanging up does
    # not cancel the build everybody else is waiting for.
    return await asyncio.shield(task)


def _ignored_key() -> tuple:
    return tuple(sorted(get_settings().ignored_issns))


def _built(key: tuple, task: asyncio.Task) -> None:
    _building.pop(key, None)
    if not task.cancelled():
        # Marked retrieved: a failure nobody awaited is already logged.
        task.exception()


async def _build(key: tuple) -> Corpus:
    institution_id, active, vouched = key[:3]
    path = _kept_path(key)
    corpus = await asyncio.to_thread(_load_file, path) if path is not None else None
    if corpus is None:
        try:
            async with async_sessionmaker(get_engine(), expire_on_commit=False)() as session:
                payload = await _copy(session, institution_id, active, vouched)
            corpus = await asyncio.to_thread(_parse, payload)
            del payload
        except Exception:
            logger.exception("semantic corpus: build failed for %r", key[:3])
            raise
        if path is not None:
            try:
                await asyncio.to_thread(_save_file, path, corpus)
            except OSError:
                logger.warning("semantic corpus: cannot keep %s", path.name, exc_info=True)
    _corpora[key] = corpus
    _corpora.move_to_end(key)
    while len(_corpora) > MAX_CORPORA:
        _corpora.popitem(last=False)
    logger.info(
        "semantic corpus: %d journals for institution %d", len(corpus.issns), institution_id
    )
    return corpus


async def _copy(session, institution_id: int, active: bool, vouched: bool) -> bytes:
    """The scope's (issn_l, embedding, is a journal) rows as a COPY BINARY
    payload, the one form Postgres sends without a text detour per float."""
    scope = base_query(institution_id=institution_id, active=active, vouched=vouched).subquery()
    issns = (await session.scalars(select(scope.c.issn_l))).all()
    if not issns:
        return b""
    connection = await session.connection()
    raw = await connection.get_raw_connection()
    buf = bytearray()

    async def sink(data: bytes) -> None:
        buf.extend(data)

    await raw.driver_connection.copy_from_query(
        "SELECT rpad(issn_l, 12), embedding, coalesce(type = 'journal', false) FROM journals"
        " WHERE embedding IS NOT NULL AND issn_l = ANY($1::text[])",
        issns,
        output=sink,
        format="binary",
    )
    return bytes(buf)


def _empty_corpus() -> Corpus:
    return Corpus(
        np.empty(0, dtype="S12"),
        np.empty((0, DIMENSION), dtype=np.float32),
        np.empty(0, dtype=bool),
    )


def _parse(payload: bytes) -> Corpus:
    """One corpus out of a COPY BINARY payload of (issn_l, embedding,
    is-journal) tuples. A tuple is the field count (int16), then per field
    its length (int32) and bytes, all in network order; a vector's bytes
    are a 4-byte dimension header and its floats, a bool is one byte. The
    rows come out unit-normalized."""
    if not payload:
        return _empty_corpus()
    if payload[: len(COPY_SIGNATURE)] != COPY_SIGNATURE or not payload.endswith(COPY_TRAILER):
        raise ValueError("semantic corpus: unexpected COPY payload")
    body = memoryview(payload)[19 + int.from_bytes(payload[15:19], "big") : -2]
    if len(body) == 0:
        return _empty_corpus()
    fields, name_len = int.from_bytes(body[0:2], "big"), int.from_bytes(body[2:6], "big")
    vector_len = int.from_bytes(body[6 + name_len : 10 + name_len], "big")
    journal_len = int.from_bytes(
        body[10 + name_len + vector_len : 14 + name_len + vector_len], "big"
    )
    size = 14 + name_len + vector_len + journal_len
    if fields != 3 or journal_len != 1 or len(body) % size:
        raise ValueError("semantic corpus: COPY rows are not all the same shape")
    record = np.dtype(
        [
            ("fields", ">i2"),
            ("name_len", ">i4"),
            ("issn", f"S{name_len}"),
            ("vector_len", ">i4"),
            ("dim", "V4"),
            ("vector", ">f4", ((vector_len - 4) // 4,)),
            ("journal_len", ">i4"),
            ("journal", "?"),
        ]
    )
    tuples = np.frombuffer(
        payload, dtype=record, count=len(body) // size, offset=len(payload) - len(body) - 2
    )
    rows = np.array(tuples["vector"], dtype=np.float32)
    norms = np.linalg.norm(rows, axis=1)
    np.divide(rows, norms[:, None], out=rows, where=(norms > 0)[:, None])
    return Corpus(np.array(tuples["issn"]), rows, tuples["journal"].copy())


_directory: Path | None = None
_unusable = False


def _kept_path(key: tuple) -> Path | None:
    """Where the corpus of `key` is kept: <landing_dir>/cache/corpus/
    <institution>.<active><vouched>.<digest>.npy, the digest of the epoch,
    the ignore list and the build. None, for the rest of the process, when
    the directory cannot be created."""
    global _directory, _unusable
    if _directory is None and not _unusable:
        path = Path(get_settings().landing_dir) / "cache" / "corpus"
        try:
            path.mkdir(parents=True, exist_ok=True)
        except OSError:
            logger.warning("semantic corpus: cannot create %s; not kept", path, exc_info=True)
            _unusable = True
        else:
            _directory = path
    if _directory is None:
        return None
    scope = f"{key[0]}.{int(key[1])}{int(key[2])}"
    return _directory / f"{scope}.{digest(*key[3:], current_build())}.npy"


def _load_file(path: Path) -> Corpus | None:
    """The corpus kept at `path`: None when there is none, it is damaged,
    or it is another model's (its vectors have another dimension)."""
    try:
        kept = np.load(path, mmap_mode="r", allow_pickle=False)
    except (OSError, ValueError):
        return None
    if kept.dtype.names != FILE_FIELDS or kept["vector"].shape[1:] != (DIMENSION,):
        return None
    return Corpus(np.array(kept["issn"]), np.array(kept["vector"]), np.array(kept["journal"]))


def _save_file(path: Path, corpus: Corpus) -> None:
    """`corpus` as the file of its key, complete before it carries the
    name (a build that dies leaves no half file); the files of the scope's
    earlier keys go."""
    kept = np.empty(
        len(corpus.issns),
        dtype=[
            ("issn", corpus.issns.dtype),
            ("journal", "?"),
            ("vector", corpus.rows.dtype, corpus.rows.shape[1:]),
        ],
    )
    kept["issn"] = corpus.issns
    kept["journal"] = corpus.journals
    kept["vector"] = corpus.rows
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        with open(tmp, "wb") as fh:
            np.save(fh, kept, allow_pickle=False)
        os.replace(tmp, path)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    for other in path.parent.glob(f"{path.name.rsplit('.', 2)[0]}.*"):
        if other != path:
            other.unlink(missing_ok=True)


async def clear_kept() -> None:
    """Every kept file goes (tests, JB_CACHE_STORE_RESET at start):
    the next build of each scope copies its rows out of Postgres again."""
    root = _directory or (Path(get_settings().landing_dir) / "cache" / "corpus")
    if root.is_dir():
        await asyncio.to_thread(_clear_directory, root)


def _clear_directory(root: Path) -> None:
    for pattern in ("*.npy", "*.tmp"):
        for path in root.glob(pattern):
            path.unlink(missing_ok=True)


async def reset() -> None:
    """Drop every corpus and stop the builds in flight (tests, the
    benchmark server). The kept files stay, like the cache store."""
    tasks = list(_building.values())
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
    _building.clear()
    _corpora.clear()


async def settle() -> None:
    """Wait for the builds in flight."""
    if _building:
        await asyncio.gather(*list(_building.values()), return_exceptions=True)
