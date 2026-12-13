"""Continue the steps a spent OpenAlex budget paused (harvest/follow.py).

Usage: uv run python jobs/resume_paused.py

The first stage of the nightly wave, right after the 00:00 UTC budget
reset. Each paused step, oldest first, reruns its registered command: the
journals sweep continues from its stored cursor, other steps rerun as the
idempotent jobs they are. A step that reaches the reserve again stays
paused for the next night. Afterwards the follower steps catch up on the
journals the resumed sweep added, and once the sweep has finished, the
deal-register steps that need the whole journal universe rerun.

No-op (exit 0) when nothing is paused. Exits 1 when a resumed command
fails; the step then stays paused, so the next night retries it.
"""

import asyncio
import json
import os
import sys
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.follow import (
    PLAN_COMMAND_ENV,
    PLAN_STEP_ENV,
    checkpoint,
    latest_seq,
    pause,
    paused_steps,
    resolve,
    resume_point,
    step_status,
    watermark,
)
from journal_browser.harvest.openalex_journals import SWEEP_STEP

BACKEND_ROOT = Path(__file__).resolve().parent.parent

#: The steps that follow the journals sweep (jobs/bootstrap.py FOLLOWERS),
#: in an order that respects their reads, with the journals.ingest_seq
#: watermark each one follows (harvest/follow.py).
FOLLOWER_COMMANDS = [
    (["jobs/ingest_scimagojr.py", "--follow"], "scimagojr"),
    (["jobs/backfill_flags.py", "--follow"], "flags"),
    (["jobs/harvest_doaj.py", "--follow"], "doaj"),
    (["jobs/harvest_ltwa_abbrevs.py", "--follow"], "ltwa-abbrevs"),
    (["jobs/embed_journals.py", "--follow"], "embeddings"),
]

#: Steps that need the complete journal universe (jobs/bootstrap.py runs
#: them after the sweep); rerun once a resumed sweep finishes.
UNIVERSE_COMMANDS = [
    ["jobs/harvest_publishers.py"],
    ["jobs/harvest_publisher_ror.py"],
    ["jobs/reconcile.py"],
    ["jobs/backfill_issn_l.py"],
    ["jobs/harvest_issn_portal.py"],
    ["jobs/harvest_oa_colors.py"],
    ["jobs/normalize_jisc.py"],
]


async def run(step: str, command: list[str]) -> bool:
    """Run one job from backend/; a budget stop inside it re-registers
    `step` as paused (harvest/follow.py record_plan_pause)."""
    print(f"resume_paused[{step}]: {' '.join(command)}", flush=True)
    env = {**os.environ, PLAN_STEP_ENV: step, PLAN_COMMAND_ENV: json.dumps(command)}
    proc = await asyncio.create_subprocess_exec(sys.executable, *command, cwd=BACKEND_ROOT, env=env)
    ok = await proc.wait() == 0
    print(f"resume_paused[{step}]: {'done' if ok else 'FAILED'}", flush=True)
    return ok


async def needed_followers(session: AsyncSession) -> list[list[str]]:
    """The follower commands whose journals watermark lags the newest
    ingest_seq stamp. A resumed sweep (or delta) that added journal rows
    leaves pending stamps; a pause that added none (any other paused
    stage) leaves every follower current, and none is run."""
    latest = await latest_seq(session)
    return [
        command for command, step in FOLLOWER_COMMANDS if await watermark(session, step) < latest
    ]


async def main() -> int:
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    failed: list[str] = []
    sweep_finished = False
    try:
        async with maker() as session:
            paused = await paused_steps(session)
        if not paused:
            print("resume_paused: nothing paused", flush=True)
            return 0
        for step, stats, _at in paused:
            command = list(stats.get("command") or [])
            if not command:
                continue
            # The sweep's cursor travels along; the old pause reason does not.
            extra = {k: v for k, v in stats.items() if k not in ("command", "reason")}
            async with maker() as session:
                await checkpoint(session, step, command, **extra)
                await session.commit()
            ok = await run(step, command)
            async with maker() as session:
                status = await step_status(session, step)
                if not ok:
                    failed.append(step)
                    current = await resume_point(session, step) or extra
                    kept = {k: v for k, v in current.items() if k not in ("command", "reason")}
                    await pause(session, step, command, **kept, reason="job failed")
                elif status != "paused":
                    # Finished without reaching the reserve again (the sweep
                    # resolves itself; resolve() is a no-op then).
                    await resolve(session, step)
                    sweep_finished = sweep_finished or step == SWEEP_STEP
                await session.commit()
        # Only followers with pending journal stamps run: a resumed stage
        # that touched no journals needs none of them.
        async with maker() as session:
            followers = await needed_followers(session)
        for command in followers:
            if not await run("journal-followers", command):
                failed.append(command[0])
        if sweep_finished:
            for command in UNIVERSE_COMMANDS:
                if not await run("journal-universe", command):
                    failed.append(command[0])
    finally:
        await engine.dispose()
    if failed:
        print(f"resume_paused: FAILED: {', '.join(failed)}", flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
