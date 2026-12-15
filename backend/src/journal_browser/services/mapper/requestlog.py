"""Asynchronous mapper request logging.

bibliofabric response listeners are sync callbacks: they only append a
row dict to an in-process queue, and one background task flushes the
queue into `mapper_requests` in batches. A logging failure never
propagates into the API call that produced the row.
"""

import asyncio
import contextlib
import logging
from collections import deque
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import async_sessionmaker

from ...db import get_engine
from ...models import MapperRequest

logger = logging.getLogger(__name__)

_FLUSH_EVERY_S = 2.0
_MAX_QUEUE = 5000

_queue: deque[dict[str, Any]] = deque(maxlen=_MAX_QUEUE)
_dropped = 0
_flusher: asyncio.Task[None] | None = None


def log_request(**row: Any) -> None:
    """Queue one mapper_requests row (sync; safe inside a listener).
    Rows carry source, method, endpoint, params, status, call_class,
    cost_usd, cache_hit, credential, body and optionally project_id."""
    global _dropped
    if len(_queue) == _MAX_QUEUE:
        _dropped += 1
    row.setdefault("created_at", datetime.now(UTC))
    _queue.append(row)
    _ensure_flusher()


def _ensure_flusher() -> None:
    global _flusher
    if _flusher is None or _flusher.done():
        with contextlib.suppress(RuntimeError):
            # No running loop (e.g. a listener fired in a thread): the
            # next log_request from the loop retries.
            _flusher = asyncio.create_task(_flush_loop())


async def _flush_loop() -> None:
    while _queue:
        await asyncio.sleep(_FLUSH_EVERY_S)
        await flush()


async def flush() -> None:
    """Write every queued row now (also the shutdown path; tests call it
    to make rows visible deterministically)."""
    if not _queue:
        return
    rows: list[dict[str, Any]] = []
    while _queue:
        rows.append(_queue.popleft())
    if _dropped:
        logger.warning("mapper request log dropped %d row(s): queue was full", _dropped)
    maker = async_sessionmaker(get_engine(), expire_on_commit=False)
    try:
        async with maker() as session:
            session.add_all(MapperRequest(**row) for row in rows)
            await session.commit()
        return
    except Exception:
        logger.exception(
            "mapper request log flush failed; retrying %d row(s) one by one", len(rows)
        )
    # One bad row must not drop the batch: budgets and usage count these rows.
    lost = 0
    for row in rows:
        try:
            async with maker() as session:
                session.add(MapperRequest(**row))
                await session.commit()
        except Exception:
            lost += 1
    if lost:
        logger.error("mapper request log dropped %d row(s) that failed to insert", lost)


async def stop() -> None:
    """Cancel the flush loop and write what is queued (lifespan shutdown)."""
    global _flusher
    if _flusher is not None and not _flusher.done():
        _flusher.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await _flusher
    _flusher = None
    await flush()


def reset() -> None:
    """Drop queued rows and the flusher (test isolation only)."""
    global _flusher, _dropped
    if _flusher is not None and not _flusher.done():
        _flusher.cancel()
    _flusher = None
    _queue.clear()
    _dropped = 0
