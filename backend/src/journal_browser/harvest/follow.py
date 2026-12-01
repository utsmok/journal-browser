"""Resumable progress for journal-derived steps and budget-paused harvests.

Watermarks. Every OpenAlex journal upsert stamps journals.ingest_seq from
journals_ingest_seq (models.journals.JOURNALS_INGEST_SEQ). A step that
derives data from journal rows keeps the highest stamp it has processed
in harvest_state (local / journal_follow / <step>, stats.seq) and only
reads rows stamped after it. The bootstrap runs these steps beside the
journals sweep and relaunches them as pages land; the nightly wave runs
them once to pick up whatever a resumed sweep or the delta route added.
Their own writes never touch ingest_seq, so steps cannot retrigger each
other.

Write lock. Steps that update journal rows concurrently deadlocked on
2026-12-01. Each write transaction on journals takes one advisory lock
first (journals_write_lock), so writers queue for the short write while
their reads, network calls and model inference still overlap.

Continuations. A credit-priced step that stops at the OpenAlex budget
reserve registers itself as paused (local / paused / <step>, with the
command that resumes it and, for the sweep, the cursor). The bootstrap
finishes with what it has; jobs/resume_paused.py reruns the registered
commands after the 00:00 UTC budget reset.
"""

from collections.abc import AsyncIterator, Sequence
from typing import Any

from sqlalchemy import Row, func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import HarvestState, Journal

SOURCE = "local"
FOLLOW_ENTITY = "journal_follow"
PAUSED_ENTITY = "paused"

#: pg_advisory_xact_lock key shared by every journals writer that can run
#: beside another one (the sweep's page upserts and the follower steps).
JOURNALS_WRITE_LOCK_KEY = 7_340_001


async def journals_write_lock(session: AsyncSession) -> None:
    """Hold the journals write lock until the current transaction ends."""
    await session.execute(
        text("SELECT pg_advisory_xact_lock(:key)"), {"key": JOURNALS_WRITE_LOCK_KEY}
    )


async def _state(session: AsyncSession, entity: str, step: str) -> HarvestState | None:
    return await session.scalar(
        select(HarvestState).where(
            HarvestState.source == SOURCE,
            HarvestState.entity_type == entity,
            HarvestState.filter_set == step,
            HarvestState.institution_id.is_(None),
        )
    )


async def _put_state(
    session: AsyncSession, entity: str, step: str, status: str, stats: dict[str, Any]
) -> None:
    await session.execute(
        pg_insert(HarvestState)
        .values(
            source=SOURCE,
            entity_type=entity,
            filter_set=step,
            institution_id=None,
            status=status,
            stats=stats,
            updated_at=func.now(),
        )
        .on_conflict_do_update(
            index_elements=["source", "entity_type", "filter_set"],
            index_where=text("institution_id IS NULL"),
            set_={"status": status, "stats": stats, "updated_at": func.now()},
        )
    )


# ── Watermarks ────────────────────────────────────────────────────────────


async def watermark(session: AsyncSession, step: str) -> int:
    """Highest journals.ingest_seq `step` has processed (0 = none)."""
    state = await _state(session, FOLLOW_ENTITY, step)
    return int((state.stats or {}).get("seq", 0)) if state is not None else 0


async def set_watermark(session: AsyncSession, step: str, seq: int) -> None:
    await _put_state(session, FOLLOW_ENTITY, step, "completed", {"seq": seq})


async def latest_seq(session: AsyncSession) -> int:
    """The newest committed journal stamp (0 = no journals)."""
    return int(await session.scalar(select(func.max(Journal.ingest_seq))) or 0)


async def follow_batches(
    session: AsyncSession,
    step: str,
    columns: Sequence[Any],
    batch: int,
    upto: int | None = None,
) -> AsyncIterator[list[Row[Any]]]:
    """Journal rows stamped after `step`'s watermark, `batch` at a time, in
    stamp order, up to `upto` (default: the newest stamp at the call).

    After the caller handles a batch (and takes journals_write_lock before
    writing), resuming the iterator moves the watermark past the batch and
    commits, so the writes and the watermark land together and a crash
    resumes at the first unfinished batch.
    """
    low = await watermark(session, step)
    high = await latest_seq(session) if upto is None else upto
    while low < high:
        rows = (
            await session.execute(
                select(Journal.ingest_seq, *columns)
                .where(Journal.ingest_seq > low, Journal.ingest_seq <= high)
                .order_by(Journal.ingest_seq)
                .limit(batch)
            )
        ).all()
        if not rows:
            break
        yield list(rows)
        low = int(rows[-1].ingest_seq)
        await set_watermark(session, step, low)
        await session.commit()
    if low < high:
        # Stamps up to `high` with no rows left (re-stamped or deleted
        # journals): nothing to process, but the watermark still moves.
        await set_watermark(session, step, high)
        await session.commit()


async def follow_ranges(
    session: AsyncSession, step: str, size: int, upto: int | None = None
) -> AsyncIterator[tuple[int, int]]:
    """(low, high] stamp ranges after `step`'s watermark, at most `size`
    stamps wide, for steps that process journals with one set-based SQL
    statement (`WHERE ingest_seq > low AND ingest_seq <= high`). Resuming
    the iterator moves the watermark to `high` and commits, as in
    follow_batches."""
    low = await watermark(session, step)
    high = await latest_seq(session) if upto is None else upto
    while low < high:
        top = min(low + size, high)
        yield low, top
        low = top
        await set_watermark(session, step, low)
        await session.commit()


def follow_args(argv: Sequence[str]) -> tuple[bool, int | None, list[str]]:
    """(follow, upto, remaining args) from a follower job's command line:
    `--follow` selects the incremental run, `--upto SEQ` caps it at a
    journals.ingest_seq the bootstrap read before launching the job."""
    follow = "--follow" in argv
    upto: int | None = None
    rest: list[str] = []
    args = iter(argv)
    for arg in args:
        if arg == "--follow":
            continue
        if arg == "--upto":
            upto = int(next(args))
            continue
        rest.append(arg)
    return follow, upto, rest


async def checkpoint(
    session: AsyncSession, step: str, command: Sequence[str], **extra: Any
) -> None:
    """Record where a running resumable step is (status 'running'): a
    crash resumes here, and pause() turns it into a continuation."""
    await _put_state(session, PAUSED_ENTITY, step, "running", {"command": list(command), **extra})


#: Set by jobs/bootstrap.py for each step subprocess: the step name and its
#: command as a JSON list, so a budget stop anywhere in the step can
#: register the step as paused (record_plan_pause).
PLAN_STEP_ENV = "JB_PLAN_STEP"
PLAN_COMMAND_ENV = "JB_PLAN_COMMAND"


async def record_plan_pause(reason: str) -> None:
    """Register the running bootstrap step as paused, on its own
    connection (the caller's transaction may roll back). No-op outside a
    bootstrap step; a step that pauses twice keeps one entry."""
    import json
    import os

    from sqlalchemy.ext.asyncio import create_async_engine

    from ..config import get_settings

    step = os.environ.get(PLAN_STEP_ENV)
    command = os.environ.get(PLAN_COMMAND_ENV)
    if not step or not command:
        return
    engine = create_async_engine(get_settings().database_url)
    try:
        async with engine.begin() as conn:
            current = (
                await conn.execute(
                    select(HarvestState.status, HarvestState.stats).where(
                        HarvestState.source == SOURCE,
                        HarvestState.entity_type == PAUSED_ENTITY,
                        HarvestState.filter_set == step,
                        HarvestState.institution_id.is_(None),
                    )
                )
            ).first()
            # The step's own checkpoint (the sweep's cursor) stays intact.
            stats = {**dict((current.stats if current else None) or {}), "reason": reason}
            stats["command"] = json.loads(command)
            await conn.execute(
                pg_insert(HarvestState)
                .values(
                    source=SOURCE,
                    entity_type=PAUSED_ENTITY,
                    filter_set=step,
                    institution_id=None,
                    status="paused",
                    stats=stats,
                    updated_at=func.now(),
                )
                .on_conflict_do_update(
                    index_elements=["source", "entity_type", "filter_set"],
                    index_where=text("institution_id IS NULL"),
                    set_={"status": "paused", "stats": stats, "updated_at": func.now()},
                )
            )
    finally:
        await engine.dispose()


async def step_status(session: AsyncSession, step: str) -> str | None:
    """'running', 'paused' or 'completed' for a resumable step; None when it
    never registered."""
    state = await _state(session, PAUSED_ENTITY, step)
    return state.status if state is not None else None


async def pause(session: AsyncSession, step: str, command: Sequence[str], **extra: Any) -> None:
    """Register `step` as paused at the OpenAlex budget reserve; `command`
    (a job path plus arguments, run from backend/) resumes it."""
    await _put_state(session, PAUSED_ENTITY, step, "paused", {"command": list(command), **extra})


async def resume_point(session: AsyncSession, step: str) -> dict[str, Any] | None:
    """The stats (command, cursor, ...) of a paused or interrupted `step`,
    None when it last finished."""
    state = await _state(session, PAUSED_ENTITY, step)
    if state is None or state.status not in ("paused", "running"):
        return None
    return dict(state.stats or {})


async def resolve(session: AsyncSession, step: str) -> None:
    """Mark a paused or interrupted `step` as finished; drops its cursor."""
    state = await _state(session, PAUSED_ENTITY, step)
    if state is not None and state.status in ("paused", "running"):
        stats = {"command": (state.stats or {}).get("command", [])}
        await _put_state(session, PAUSED_ENTITY, step, "completed", stats)


async def paused_steps(session: AsyncSession) -> list[tuple[str, dict[str, Any], Any]]:
    """(step, stats, updated_at) of every paused step, oldest first."""
    rows = await session.execute(
        select(HarvestState.filter_set, HarvestState.stats, HarvestState.updated_at)
        .where(
            HarvestState.source == SOURCE,
            HarvestState.entity_type == PAUSED_ENTITY,
            HarvestState.status == "paused",
        )
        .order_by(HarvestState.updated_at)
    )
    return [(step, dict(stats or {}), at) for step, stats, at in rows.all()]
