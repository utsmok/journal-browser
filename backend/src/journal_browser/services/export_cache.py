"""CSV exports kept as files.

The large exports (a publisher's OpenAlex-only list, the cited works) run
to 150 MB and take half a minute of queries and row formatting, cold and
warm alike. This cache renders a document once per cache key and sends
the file afterwards: no query, no per-row work, and the file is still
there after a restart.

The files live in <landing_dir>/cache/exports, named
<key digest>.<build>.csv, in a folder named after the first two
characters of the digest. A crawler can leave tens of thousands of files
here, and a request that lists them all stalls the site (2027-01-02). The
key carries the data epoch, so a harvest bump asks for a new document.
The build is the deployment's code digest: a file of another build is
served and rebuilt in the background, the way cache_store serves a row of
another build (cache.py).
"""

import asyncio
import logging
import os
import shutil
import tempfile
import time
from collections.abc import AsyncGenerator, AsyncIterable, AsyncIterator
from contextlib import suppress
from pathlib import Path
from typing import Any, BinaryIO

import anyio
from fastapi.responses import FileResponse, Response, StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.types import Receive, Scope, Send

from ..config import get_settings
from ..queries import cache_epoch
from . import cache

logger = logging.getLogger(__name__)

#: Room for the kept documents together; above it the oldest go first.
EXPORT_MAX_BYTES = 4 * 1024**3
#: A document that was never finished (its build died) goes after this
#: many seconds.
UNFINISHED_TTL = 3600.0
#: Seconds between two prunes: one reads every kept file.
PRUNE_INTERVAL = 600.0
#: Bytes per send of a kept document. Starlette reads 64 KB at a time on
#: a worker thread, which is thousands of hops for 150 MB.
CHUNK_BYTES = 1024 * 1024

_directory: Path | None = None
_pruned_at = float("-inf")
_unusable = False


class _KeptFile(FileResponse):
    chunk_size = CHUNK_BYTES


class _KeptStream(StreamingResponse):
    """A document on its way to the visitor and into a file. The writer
    closes when the response ends for any reason (sent, failed, or the
    visitor gone), so a half-written file goes at once instead of when
    the garbage collector gets to the generator."""

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            writer = self.body_iterator
            if isinstance(writer, AsyncGenerator):
                with anyio.CancelScope(shield=True):
                    await writer.aclose()


def directory() -> Path | None:
    """The directory the documents live in, created on first use. None,
    for the rest of the process, when it cannot be created."""
    global _directory, _unusable
    if _directory is None and not _unusable:
        path = Path(get_settings().landing_dir) / "cache" / "exports"
        try:
            path.mkdir(parents=True, exist_ok=True)
        except OSError:
            logger.warning(
                "export cache: cannot create %s; exports are not kept", path, exc_info=True
            )
            _unusable = True
        else:
            _directory = path
    return _directory


async def export_key(session: AsyncSession, *parts: Any) -> tuple:
    """The key of one export: a digest of what selects its rows, plus the
    data epoch that invalidates every other cached answer."""
    return ("export", cache.digest(parts), await cache_epoch(session))


async def export_hit(key: tuple, filename: str, *, media_type: str = "text/csv") -> Response | None:
    """The document kept for `key`, ready to send. None when the caller
    must build it: nothing is kept, it is older than the snapshot TTL, or
    it is another build's and this is the background re-run that rebuilds
    it. Another build's document is served and flagged, so the
    revalidation middleware re-runs the request (main.py)."""
    found = await asyncio.to_thread(_kept, key)
    if found is None:
        return None
    path, build = found
    if not await asyncio.to_thread(_fresh, path):
        return None
    if build == cache.current_build():
        cache.unmark_stale(key)
    elif cache.revalidating():
        return None
    else:
        cache.mark_stale(key)
    return _KeptFile(
        path, media_type=media_type, filename=filename, content_disposition_type="attachment"
    )


def export_keep(key: tuple, response: StreamingResponse) -> StreamingResponse:
    """`response`, its document written to the cache while it streams;
    export_hit() finds the file afterwards. A file that cannot be written
    costs the visitor nothing: the document streams on as before."""
    root = directory()
    if root is None:
        return response
    return _KeptStream(
        _written(response.body_iterator, root, cache.digest(key), key),
        status_code=response.status_code,
        media_type=response.media_type,
        headers=dict(response.headers),
        background=response.background,
    )


async def clear_exports() -> None:
    """Drop every kept document (JB_CACHE_STORE_RESET at start)."""
    global _directory
    root = _directory or (Path(get_settings().landing_dir) / "cache" / "exports")
    _directory = None
    await asyncio.to_thread(shutil.rmtree, root, True)


def _folder(root: Path, token: str) -> Path:
    return root / token[:2]


def _kept(key: tuple) -> tuple[Path, str] | None:
    """(path, build) of the document stored for `key`, preferring the
    current build when two builds' files coexist briefly."""
    root = directory()
    if root is None:
        return None
    token = cache.digest(key)
    folder = _folder(root, token)
    build = cache.current_build()
    preferred = folder / f"{token}.{build}.csv"
    if preferred.exists():
        return preferred, build
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                name = entry.name
                if name.endswith(".csv") and name.startswith(f"{token}."):
                    return folder / name, name[len(token) + 1 : -4]
    except FileNotFoundError:
        pass
    except OSError:
        logger.warning("export cache: cannot list %s", folder, exc_info=True)
    return None


def _fresh(path: Path) -> bool:
    try:
        return time.time() - path.stat().st_mtime < cache.SNAPSHOT_TTL
    except OSError:
        return False


def _unlink_quiet(path: str) -> None:
    with suppress(OSError):
        os.unlink(path)


async def _written(
    chunks: AsyncIterable[str | bytes | memoryview], root: Path, token: str, key: tuple
) -> AsyncIterator[bytes]:
    """Each chunk as it comes, written to a temporary file that becomes
    <token>.<build>.csv once the document is complete."""
    global _pruned_at
    folder = _folder(root, token)
    fh, tmp = await asyncio.to_thread(_open, folder, token)
    try:
        async for chunk in chunks:
            if isinstance(chunk, str):
                data = chunk.encode()
            elif isinstance(chunk, bytes):
                data = chunk
            else:
                data = bytes(chunk)
            if fh is not None:
                try:
                    await asyncio.to_thread(fh.write, data)
                except OSError:
                    logger.warning(
                        "export cache: cannot write %s; document not kept", tmp, exc_info=True
                    )
                    await asyncio.to_thread(fh.close)
                    fh = None
            yield data
        if fh is not None and tmp is not None:
            await asyncio.to_thread(fh.close)
            fh = None
            final = folder / f"{token}.{cache.current_build()}.csv"
            if await asyncio.to_thread(_install, tmp, final):
                cache.unmark_stale(key)
                tmp = None
                if time.monotonic() - _pruned_at >= PRUNE_INTERVAL:
                    _pruned_at = time.monotonic()
                    await asyncio.to_thread(_prune, root)
    finally:
        if fh is not None:
            await asyncio.to_thread(fh.close)
        if tmp is not None:
            await asyncio.to_thread(_unlink_quiet, tmp)


def _open(folder: Path, token: str) -> tuple[BinaryIO | None, str | None]:
    """A temporary file in the cache directory for one document, readable
    like every other file in the landing zone (mkstemp makes it private)."""
    try:
        folder.mkdir(exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=folder, prefix=f"{token}.", suffix=".tmp")
        os.chmod(tmp, 0o644)
    except OSError:
        logger.warning("export cache: cannot write in %s; document not kept", folder, exc_info=True)
        return None, None
    return os.fdopen(fd, "wb"), tmp


def _install(tmp: str, final: Path) -> bool:
    """The finished document under its name; the other builds' files of
    the same key go."""
    try:
        os.replace(tmp, final)
    except OSError:
        logger.warning("export cache: cannot keep %s", final.name, exc_info=True)
        return False
    for other in final.parent.glob(f"{final.name.split('.')[0]}.*.csv"):
        if other != final:
            _unlink_quiet(str(other))
    return True


def _prune(root: Path) -> None:
    """Forget unfinished and expired documents, then the oldest ones
    until the rest fit EXPORT_MAX_BYTES."""
    now = time.time()
    kept: list[tuple[float, int, str]] = []
    for folder, _, names in os.walk(root):
        for name in names:
            path = os.path.join(folder, name)
            try:
                stat = os.stat(path)
            except OSError:
                continue
            unfinished = name.endswith(".tmp")
            limit = UNFINISHED_TTL if unfinished else cache.STORE_RETENTION.total_seconds()
            if now - stat.st_mtime > limit:
                _unlink_quiet(path)
            elif not unfinished:
                kept.append((stat.st_mtime, stat.st_size, path))
    kept.sort()
    total = sum(size for _, size, _ in kept)
    for _, size, path in kept:
        if total <= EXPORT_MAX_BYTES:
            break
        _unlink_quiet(path)
        total -= size
