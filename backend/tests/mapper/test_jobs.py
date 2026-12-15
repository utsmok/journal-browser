"""Job lifecycle: start, progress, cancel, interrupted sweep."""

import asyncio
from contextlib import suppress

import pytest

from journal_browser.models import MapperProject
from journal_browser.services.mapper import jobs


@pytest.fixture(autouse=True)
async def _project(db):
    db.add(MapperProject(id="p-j", name="J"))
    await db.commit()
    yield


async def test_start_get_and_succeed(db) -> None:
    started = asyncio.Event()

    async def body(handle) -> dict:
        started.set()
        await asyncio.sleep(0)
        return {"done": 1}

    job_id = await jobs.start("p-j", "lookup", body)
    assert await started.wait()
    running = jobs._tasks[job_id]
    await running.task
    db.expire_all()  # the job wrote the row through its own session
    row = await jobs.get(db, job_id)
    assert row is not None
    assert row.kind == "lookup" and row.project_id == "p-j"
    assert row.status == "done"
    assert row.result == {"done": 1}
    assert row.finished_at is not None


async def test_progress_writes_job_row(db) -> None:
    async def body(handle) -> dict:
        handle.progress(stage="Embedding works", done=3, total=10)
        await asyncio.sleep(0)
        return {}

    job_id = await jobs.start("p-j", "screen", body)
    await jobs._tasks[job_id].task
    await asyncio.sleep(0.05)  # the progress write is its own task
    db.expire_all()
    row = await jobs.get(db, job_id)
    assert row is not None and row.progress["stage"] == "Embedding works"
    assert row.progress["done"] == 3 and row.progress["total"] == 10


async def test_failed_job_stores_error(db) -> None:
    async def body(handle) -> dict:
        raise RuntimeError("boom")

    job_id = await jobs.start("p-j", "map", body)
    with pytest.raises(RuntimeError):
        await jobs._tasks[job_id].task
    db.expire_all()
    row = await jobs.get(db, job_id)
    assert row is not None and row.status == "failed"
    assert row.error is not None and "boom" in row.error


async def test_cancel_marks_row_cancelled(db) -> None:
    async def body(handle) -> dict:
        await asyncio.sleep(60)  # cancelled long before this fires
        return {}

    job_id = await jobs.start("p-j", "harvest", body)
    await _await_running(db, job_id)
    assert await jobs.cancel(job_id) is True
    task = jobs._tasks[job_id].task
    with suppress(asyncio.CancelledError):
        await task
    db.expire_all()
    row = await jobs.get(db, job_id)
    assert row is not None and row.status == "cancelled"


async def test_cancel_unknown_or_finished_job(db) -> None:
    assert await jobs.cancel("00000000-0000-0000-0000-000000000000") is False

    async def body(handle) -> dict:
        return {}

    job_id = await jobs.start("p-j", "map", body)
    await jobs._tasks[job_id].task
    assert await jobs.cancel(job_id) is False  # done tasks are left alone


async def test_mark_interrupted_sweeps_stale_running(db) -> None:
    blocking = asyncio.Event()

    async def body(handle) -> dict:
        await blocking.wait()
        return {}

    job_id = await jobs.start("p-j", "map", body)
    await _await_running(db, job_id)
    interrupted = await jobs.mark_interrupted(db)
    assert interrupted >= 1
    db.expire_all()
    row = await jobs.get(db, job_id)
    assert row is not None and row.status == "interrupted"
    # The task is still live; clean it up (a real process death would not).
    blocking.set()
    await jobs._tasks[job_id].task


async def _await_running(db, job_id: str) -> None:
    """The job writes its status through its own session; wait for the
    row to say running before acting on it."""
    for _ in range(40):
        db.expire_all()
        row = await jobs.get(db, job_id)
        if row is not None and row.status == "running":
            return
        await asyncio.sleep(0.05)
    raise AssertionError("job never reached running")
