"""Job lifecycle: start, progress, cancel, interrupted sweep, and the
queue (two run, twenty wait, the next gets 429)."""

import asyncio
from contextlib import suppress

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select

from journal_browser.db import get_engine
from journal_browser.models import MapperJob, MapperProject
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


def _holding_body(started: list[str], gates: dict[str, asyncio.Event]):
    """A job body like a real one: it holds a database connection for its
    whole run, says so in `started`, and ends when its gate opens."""

    async def body(handle) -> dict:
        async with jobs._maker()() as session:
            await session.connection()
            started.append(handle.id)
            await gates.setdefault(handle.id, asyncio.Event()).wait()
        return {}

    return body


async def _wait_for(condition) -> None:
    for _ in range(100):
        if condition():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("condition not reached")


async def _status(db, job_id: str) -> str:
    """The job's status as the job's own session wrote it."""
    db.expire_all()
    row = await jobs.get(db, job_id)
    assert row is not None
    return row.status


async def _cancel_all(job_ids: list[str]) -> None:
    """End every job a test left running or waiting."""
    for job_id in job_ids:
        await jobs.cancel(job_id)
    await asyncio.sleep(0.05)


async def test_full_queue_answers_429_and_a_freed_slot_starts_the_next_job(db) -> None:
    started: list[str] = []
    gates: dict[str, asyncio.Event] = {}
    body = _holding_body(started, gates)
    running = [await jobs.start("p-j", "search", body) for _ in range(2)]
    queued = [await jobs.start("p-j", "search", body) for _ in range(20)]
    try:
        await _wait_for(lambda: len(started) == 2)
        assert {await _status(db, job_id) for job_id in queued} == {"queued"}
        # A waiting job holds no connection: only the two running jobs do.
        assert get_engine().pool.checkedout() == 2
        with pytest.raises(HTTPException) as refused:
            await jobs.start("p-j", "search", body)
        assert refused.value.status_code == 429
        assert refused.value.detail == (
            "too many mapper jobs: 2 are running and 20 are waiting; retry in a minute"
        )
        # The refused job left no row.
        assert (await db.scalar(select(func.count()).select_from(MapperJob))) == 22

        # One running job ends: exactly one waiting job takes its slot.
        gates[started[0]].set()
        await _wait_for(lambda: len(started) == 3)
        await asyncio.sleep(0.05)
        assert len(started) == 3 and started[2] in queued
    finally:
        await _cancel_all(running + queued)


async def test_api_answers_429_when_the_queue_is_full(mapper_client) -> None:
    started: list[str] = []
    body = _holding_body(started, {})
    job_ids = [await jobs.start("p-j", "search", body) for _ in range(22)]
    project = (await mapper_client.post("/api/v1/mapper/projects", json={"name": "J"})).json()
    try:
        res = await mapper_client.post(
            f"/api/v1/mapper/projects/{project['id']}/harvest/start", json={}
        )
        assert res.status_code == 429
        assert res.json() == {
            "detail": "too many mapper jobs: 2 are running and 20 are waiting; retry in a minute"
        }
    finally:
        await _cancel_all(job_ids)


async def test_cancel_closes_a_queued_job_and_frees_its_place(db) -> None:
    """A waiting job never ran, so cancel closes its row itself; its
    queue place is free again."""
    started: list[str] = []
    body = _holding_body(started, {})
    running = [await jobs.start("p-j", "search", body) for _ in range(2)]
    queued = [await jobs.start("p-j", "search", body) for _ in range(20)]
    try:
        await _wait_for(lambda: len(started) == 2)
        with pytest.raises(HTTPException):
            await jobs.start("p-j", "search", body)
        assert await jobs.cancel(queued[0]) is True
        db.expire_all()
        row = await jobs.get(db, queued[0])
        assert row is not None and row.status == "cancelled" and row.finished_at is not None
        assert jobs._current_queue().waiting == 19
        # The freed place takes one more job, and only one.
        queued.append(await jobs.start("p-j", "search", body))
        with pytest.raises(HTTPException):
            await jobs.start("p-j", "search", body)
    finally:
        await _cancel_all(running + queued)
    assert queued[0] not in started


async def test_mark_interrupted_sweeps_queued(db) -> None:
    """A job still waiting at shutdown is swept like a running one."""
    started: list[str] = []
    body = _holding_body(started, {})
    running = [await jobs.start("p-j", "search", body) for _ in range(2)]
    queued = await jobs.start("p-j", "search", body)
    try:
        await _wait_for(lambda: len(started) == 2)
        assert await jobs.mark_interrupted(db) >= 3
        assert await _status(db, queued) == "interrupted"
    finally:
        await _cancel_all([*running, queued])
