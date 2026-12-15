"""In-process mapper background jobs.

One uvicorn worker runs the API, so a mapper job is an asyncio task with
a row in `mapper_jobs`. `asyncio.create_task` copies the requester's
context (project id and browser keys), so the job's API calls carry the
requester's credential and its request-log rows name the project. Rows
still queued or running at startup become `interrupted`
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


@dataclass
class _Running:
    handle: JobHandle
    task: asyncio.Task[dict[str, Any]]


_tasks: dict[str, _Running] = {}
_progress_writes: set[asyncio.Task[None]] = set()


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
    """Create the mapper_jobs row and run the coroutine as a task now.

    Returns the job id; poll with `get`, stop with `cancel`."""
    job_id = uuid.uuid4().hex
    async with _maker()() as session:
        session.add(MapperJob(id=job_id, project_id=project_id, kind=kind, status="queued"))
        await session.commit()

    handle = JobHandle(id=job_id, project_id=project_id, kind=kind)

    async def _run_with_lifecycle() -> dict[str, Any]:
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

    task = asyncio.create_task(_run_with_lifecycle())
    _tasks[job_id] = _Running(handle, task)
    task.add_done_callback(lambda _t: _tasks.pop(job_id, None))
    return job_id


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
    _tasks.clear()
    requestlog.reset()
