"""Recompute derived journal flags from stored counts_by_year.

Idempotent recompute: last_active_year and works_2020_plus are rebuildable
at any time. in_scimago is owned by the scimagojr ingest (it backfills on
every run).

Usage: uv run python jobs/backfill_flags.py [--follow [--upto SEQ]]

Without --follow every journal is recomputed. --follow recomputes only the
journals stamped since the last run (harvest/follow.py), RANGE stamps per
transaction; the bootstrap runs it beside the journals sweep.
"""

import asyncio
import json
import sys
from typing import Any, cast

from sqlalchemy import text
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.follow import (
    follow_args,
    follow_ranges,
    journals_write_lock,
    latest_seq,
    set_watermark,
    watermark,
)

STEP = "flags"
RANGE = 20_000

# Both statements take a (low, high] journals.ingest_seq range; the full
# run passes one range that covers every row, NULL stamps included.
IN_RANGE = "coalesce({t}.ingest_seq, 0) > :low AND coalesce({t}.ingest_seq, 0) <= :high"

UPDATE = text(
    f"""
    WITH parsed AS (
        SELECT j.issn_l,
               max((e->>'year')::int)
                 FILTER (
                   WHERE e->>'works_count' ~ '^[0-9]+$'
                     AND coalesce((e->>'works_count')::int, 0) > 0
                 ) AS latest,
               sum(CASE WHEN e->>'works_count' ~ '^[0-9]+$'
                        THEN (e->>'works_count')::int ELSE 0 END)
                 FILTER (WHERE (e->>'year')::int >= :window_start
                         AND (e->>'year')::int <= :window_end) AS total
        FROM journals j, jsonb_array_elements(j.counts_by_year) e
        WHERE e->>'year' ~ '^[0-9]+$' AND {IN_RANGE.format(t="j")}
        GROUP BY j.issn_l
    )
    UPDATE journals
    SET last_active_year = parsed.latest,
        works_2020_plus = coalesce(parsed.total, 0)
    FROM parsed
    WHERE journals.issn_l = parsed.issn_l
      AND (
        journals.last_active_year IS DISTINCT FROM parsed.latest
        OR journals.works_2020_plus IS DISTINCT FROM coalesce(parsed.total, 0)
      )
    """
)

# Journals re-harvested with empty/NULL counts_by_year must not keep stale
# flags from an earlier harvest (the aggregate above never sees them).
RESET_EMPTY = text(
    f"""
    UPDATE journals
    SET last_active_year = NULL, works_2020_plus = 0
    WHERE (counts_by_year IS NULL OR counts_by_year = '[]'::jsonb)
      AND (last_active_year IS NOT NULL OR works_2020_plus IS DISTINCT FROM 0)
      AND {IN_RANGE.format(t="journals")}
    """
)


async def recompute(session: AsyncSession, window: dict, low: int, high: int) -> tuple[int, int]:
    """(rows updated, rows reset) for journals stamped in (low, high]."""
    await journals_write_lock(session)
    bounds = {"low": low, "high": high}
    updated = cast(CursorResult[Any], await session.execute(UPDATE, {**window, **bounds}))
    reset = cast(CursorResult[Any], await session.execute(RESET_EMPTY, bounds))
    return updated.rowcount or 0, reset.rowcount or 0


async def main() -> None:
    follow, upto, _ = follow_args(sys.argv[1:])
    settings = get_settings()
    window = {
        "window_start": settings.data_window_start,
        "window_end": settings.data_window_end or 9999,
    }
    engine = create_async_engine(settings.database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    updated = reset = 0
    async with maker() as session:
        if follow:
            async for low, high in follow_ranges(session, STEP, RANGE, upto):
                u, r = await recompute(session, window, low, high)
                updated, reset = updated + u, reset + r
        else:
            newest = await latest_seq(session)
            updated, reset = await recompute(session, window, -1, 2**62)
            if newest > await watermark(session, STEP):
                await set_watermark(session, STEP, newest)
            await session.commit()
    await engine.dispose()
    mode = "follow" if follow else "full"
    print(json.dumps({"mode": mode, "rows_updated": updated, "rows_reset": reset}))


if __name__ == "__main__":
    asyncio.run(main())
