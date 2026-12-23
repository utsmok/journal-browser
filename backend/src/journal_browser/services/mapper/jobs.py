"""In-process mapper background jobs.

One uvicorn worker runs the API, so a mapper job is an asyncio task with
a row in `mapper_jobs`. At most MAX_RUNNING jobs run at once and
MAX_WAITING wait for a slot: a waiting row says `queued` and holds no
database connection until it starts. `asyncio.create_task` copies the
requester's context (project id and browser keys), so the job's API calls
carry the requester's credential and its request-log rows name the
project. Rows still queued or running at startup become `interrupted`
(mark_interrupted): the user restarts them, and the canon store plus
HTTP cache make a rerun cheap.
"""

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import async_sessionmaker

from ...db import get_engine
from ...models import MapperJob
from . import requestlog

logger = logging.getLogger(__name__)

CoroFactory = Callable[["JobHandle"], Awaitable[dict[str, Any]]]


@dataclass
class JobHandle:
    """What a job coroutine gets: identity plus progress reporting."""

    id: str
    project_id: str
    kind: str
    _progress: dict[str, Any] = field(default_factory=dict)

    def progress(self, **fields: Any) -> None:
        """Merge fields into the job's progress (visible in memory at
        once; flushed to the row in the background)."""
        self._progress.update(fields)
        task = asyncio.create_task(_write_progress(self.id, dict(self._progress)))
        _progress_writes.add(task)
        task.add_done_callback(_progress_writes.discard)


#: A running job holds a database connection for minutes, so 30 at once
#: would take the whole pool. The 23rd job is refused (429) instead of
#: queueing without end.
MAX_RUNNING = 2
MAX_WAITING = 20


@dataclass
class _Queue:
    """The job slots of one event loop (each test runs on a new loop)."""

    loop: asyncio.AbstractEventLoop
    gate: asyncio.Semaphore = field(default_factory=lambda: asyncio.Semaphore(MAX_RUNNING))
    waiting: int = 0


@dataclass
class _Running:
    handle: JobHandle
    task: asyncio.Task[dict[str, Any]]
    queue: _Queue
    #: True until the job holds a running slot.
    waiting: bool = True


_tasks: dict[str, _Running] = {}
_queue: _Queue | None = None
_progress_writes: set[asyncio.Task[None]] = set()


def _current_queue() -> _Queue:
    global _queue
    loop = asyncio.get_running_loop()
    if _queue is None or _queue.loop is not loop:
        _queue = _Queue(loop)
    return _queue


def _maker() -> async_sessionmaker:
    return async_sessionmaker(get_engine(), expire_on_commit=False)


async def _write_progress(job_id: str, progress: dict[str, Any]) -> None:
    try:
        async with _maker()() as session:
            await session.execute(
                update(MapperJob).where(MapperJob.id == job_id).values(progress=progress)
            )
            await session.commit()
    except Exception:
        logger.exception("job progress write failed (job %s)", job_id)


async def start(project_id: str, kind: str, coro_factory: CoroFactory) -> str:
    """Create the mapper_jobs row and run the coroutine as a task.

    Returns the job id; poll with `get`, stop with `cancel`. Answers 429
    when MAX_RUNNING jobs run and MAX_WAITING wait."""
    queue = _current_queue()
    # Counted before the first await, so starters racing each other cannot overshoot.
    if queue.waiting >= MAX_WAITING:
        raise HTTPException(
            status_code=429,
            detail=(
                f"too many mapper jobs: {MAX_RUNNING} are running and "
                f"{MAX_WAITING} are waiting; retry in a minute"
            ),
        )
    queue.waiting += 1
    job_id = uuid.uuid4().hex
    try:
        async with _maker()() as session:
            session.add(MapperJob(id=job_id, project_id=project_id, kind=kind, status="queued"))
            await session.commit()
    except BaseException:
        queue.waiting -= 1
        raise

    handle = JobHandle(id=job_id, project_id=project_id, kind=kind)

    async def _run_with_lifecycle() -> dict[str, Any]:
        # The slot comes before any session: a queued job holds no connection.
        await queue.gate.acquire()
        _stop_waiting(running)
        try:
            async with _maker()() as session:
                await session.execute(
                    update(MapperJob)
                    .where(MapperJob.id == job_id)
                    .values(status="running", started_at=datetime.now(UTC))
                )
                await session.commit()
            result = await coro_factory(handle)
            async with _maker()() as session:
                row = await session.get(MapperJob, job_id)
                if row is not None and row.status == "running":
                    row.status = "done"
                    row.result = result
                    row.progress = dict(handle._progress)
                    row.finished_at = datetime.now(UTC)
                    await session.commit()
            return result
        except asyncio.CancelledError:
            await _finish(job_id, "cancelled")
            raise
        except Exception as error:
            logger.exception("mapper job %s (%s) failed", job_id, kind)
            await _finish(job_id, "failed", error=str(error) or error.__class__.__name__)
            raise
        finally:
            queue.gate.release()

    # `running` is bound before the task takes its first step.
    task = asyncio.create_task(_run_with_lifecycle())
    running = _Running(handle, task, queue)
    _tasks[job_id] = running
    task.add_done_callback(lambda _t: _tasks.pop(job_id, None))
    return job_id


def _stop_waiting(running: _Running) -> None:
    """The job left the queue: it got a slot, or was cancelled while waiting."""
    if running.waiting:
        running.waiting = False
        running.queue.waiting -= 1


async def _finish(job_id: str, status: str, error: str | None = None) -> None:
    try:
        async with _maker()() as session:
            row = await session.get(MapperJob, job_id)
            if row is None:
                return
            row.status = status
            row.error = error
            row.finished_at = datetime.now(UTC)
            await session.commit()
    except Exception:
        logger.exception("mapper job %s final write failed", job_id)


async def get(session: Any, job_id: str) -> MapperJob | None:
    """The job row, or None for an unknown id."""
    return await session.get(MapperJob, job_id)


async def cancel(job_id: str) -> bool:
    """Cancel a live task (done/failed rows are left alone). True when a
    task was cancelled."""
    running = _tasks.get(job_id)
    if running is None or running.task.done():
        return False
    running.task.cancel()
    if running.waiting:
        # A task cancelled before its first step runs none of its own code,
        # so the row of a job that never ran is closed here.
        _stop_waiting(running)
        await _finish(job_id, "cancelled")
    return True


async def mark_interrupted(session: Any) -> int:
    """At startup: rows still queued/running lost their process. They
    become `interrupted`; the user restarts them from the UI."""
    result = await session.execute(
        update(MapperJob)
        .where(MapperJob.status.in_(("queued", "running")))
        .values(status="interrupted", finished_at=datetime.now(UTC))
        .execution_options(synchronize_session=False)
    )
    await session.commit()
    return result.rowcount or 0


async def running_jobs(session: Any, project_id: str) -> list[MapperJob]:
    """Live (queued/running) rows of one project, newest first."""
    result = await session.execute(
        select(MapperJob)
        .where(MapperJob.project_id == project_id)
        .order_by(MapperJob.created_at.desc())
    )
    return [row for row in result.scalars() if row.status in ("queued", "running")]


def _reset_for_test() -> None:
    global _queue
    _tasks.clear()
    _queue = None
    requestlog.reset()
