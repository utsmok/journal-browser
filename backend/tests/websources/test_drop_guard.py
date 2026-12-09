"""Drop guard tests for run_harvest (web-sources plan 4.3): a first run
passes, a run within the threshold passes, a drop of more than 30 percent
fails the run with a message naming the key, both counts and the flag,
--allow-drop accepts it, and a --limit run neither checks nor counts as
the reference.
"""

import sys
from pathlib import Path

import pytest
from sqlalchemy import select

sys.path.append(str(Path(__file__).resolve().parent.parent))  # tests/: flat modules import conftest
from conftest import requires_db
from journal_browser.harvest.common import (
    HarvestDataError,
    run_harvest,
)
from journal_browser.models import HarvestRun

SOURCE = "guard-demo"


def _body(counts: dict[str, int]):
    async def body(ingest) -> dict[str, int]:
        return dict(counts)

    return body


async def _guarded_run(db, counts, *, config=None, allow_drop=False):
    return await run_harvest(
        SOURCE,
        "rows",
        "all",
        config if config is not None else {},
        _body(counts),
        db,
        drop_guard_keys=["rows"],
        allow_drop=allow_drop,
    )


async def _runs(db) -> list[HarvestRun]:
    return list(
        await db.scalars(
            select(HarvestRun).where(HarvestRun.source == SOURCE).order_by(HarvestRun.id)
        )
    )


@requires_db
async def test_drop_guard_first_run_passes(db):
    """No reference run exists yet: the first run passes whatever it counts."""
    final = await _guarded_run(db, {"rows": 3})
    assert final["rows"] == 3
    runs = await _runs(db)
    assert [run.status for run in runs] == ["completed"]


@requires_db
async def test_drop_guard_passes_within_threshold(db):
    final = await _guarded_run(db, {"rows": 100})
    assert final["rows"] == 100
    # -10% and exactly -30% are both within the guard
    await _guarded_run(db, {"rows": 90})
    await _guarded_run(db, {"rows": 70})
    runs = await _runs(db)
    assert [run.status for run in runs] == ["completed", "completed", "completed"]


@requires_db
async def test_drop_guard_fails_on_big_drop(db):
    await _guarded_run(db, {"rows": 100})
    with pytest.raises(HarvestDataError, match=r"rows fell from 100 to 60"):
        await _guarded_run(db, {"rows": 60})
    runs = await _runs(db)
    failed = runs[-1]
    assert failed.status == "failed"
    # the failure message names the key, both counts and the flag
    error = failed.stats["error"]
    assert "rows" in error and "100" in error and "60" in error and "--allow-drop" in error
    # a count to zero fails the same way
    with pytest.raises(HarvestDataError, match=r"rows fell from 100 to 0"):
        await _guarded_run(db, {"rows": 0})


@requires_db
async def test_drop_guard_allow_drop_accepts(db):
    await _guarded_run(db, {"rows": 100})
    final = await _guarded_run(db, {"rows": 60}, allow_drop=True)
    assert final["rows"] == 60
    runs = await _runs(db)
    assert runs[-1].status == "completed"
    assert runs[-1].stats["rows"] == 60


@requires_db
async def test_drop_guard_limit_run_skips_check_and_is_no_reference(db):
    await _guarded_run(db, {"rows": 100})
    # A --limit run is never checked: -90% against the reference passes.
    limited = await _guarded_run(db, {"rows": 10}, config={"limit": 5})
    assert limited["rows"] == 10
    assert limited["limit"] == 5  # the cap is recorded, so no later run compares with it
    # And the limited run is not the reference: a full run still compares
    # with the original 100 and fails.
    with pytest.raises(HarvestDataError, match=r"rows fell from 100 to 5"):
        await _guarded_run(db, {"rows": 5})


@requires_db
async def test_drop_guard_keys_missing_on_reference_skip(db):
    """A guard added after the reference run: the key is not comparable on
    the old stats and the run passes."""
    await _guarded_run(db, {"other": 100})
    final = await _guarded_run(db, {"rows": 4})
    assert final["rows"] == 4
