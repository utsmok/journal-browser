"""ISO 4 journal abbreviations from the ISSN LTWA word table.

One pass downloads the LTWA table (a public HTML table on the ISSN
Portal, walked page by page through bibliofabric's typed client) and
recomputes journals.short_title for every titled journal with
journal_browser.ltwa. The computation is a pure function over the table,
so a full recompute each run keeps every journal consistent after the
table or the algorithm changes. Titles the table cannot abbreviate
meaningfully keep NULL, never an empty string. Rerun freely.

A follow run (harvest/follow.py) abbreviates only the journals stamped
since the last run and reuses a table fetched in the last
TABLE_MAX_AGE seconds (landing/issn_ltwa/table.json), so the bootstrap can
run it beside the journals sweep without walking the Portal each time.
"""

import json
import logging
import time
from pathlib import Path
from typing import Any, cast

from sqlalchemy import Table, bindparam, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..ltwa import LtwaTable, abbreviate
from ..models import Journal
from .common import run_harvest
from .follow import follow_batches, journals_write_lock, latest_seq, set_watermark, watermark

logger = logging.getLogger(__name__)

SOURCE = "issn_ltwa"
ENTITY_TYPE = "abbrev"
#: Watermark key (harvest/follow.py); the bootstrap step of the same name.
FOLLOW_STEP = "ltwa-abbrevs"
BATCH = 5_000
#: A follow run reuses the landed table when it is younger than this.
TABLE_MAX_AGE = 24 * 3600

#: Rows one LTWA page carries; the table serves only 20/30/50/100, and 100
#: keeps the walk short.
PAGE_SIZE = 100


async def fetch_entries() -> list[tuple[str, str | None]]:
    """The whole LTWA word table as (word, abbreviation) rows.

    Runs outside the session: one paced request per page against the
    Portal, mailto-identified for the polite pool."""
    from bibliofabric.issn import IssnClient

    async with IssnClient(mailto=get_settings().contact_email) as client:
        entries = await client.ltwa.collect(page_size=PAGE_SIZE)
    if not entries:
        raise RuntimeError("issn_ltwa: the LTWA table came back empty")
    return [(entry.word, entry.abbreviation) for entry in entries]


def _table_cache() -> Path:
    return Path(get_settings().landing_dir) / SOURCE / "table.json"


def _cached_entries() -> list[tuple[str, str | None]] | None:
    path = _table_cache()
    if not path.exists() or time.time() - path.stat().st_mtime > TABLE_MAX_AGE:
        return None
    return [(word, abbrev) for word, abbrev in json.loads(path.read_text(encoding="utf-8"))]


def short_title_changes(rows: list[Any], table: LtwaTable) -> tuple[list[dict], list[dict]]:
    """(updates, clears) for rows with issn_l, title, short_title; only
    rows whose abbreviation differs from the stored one."""
    updates: list[dict] = []
    clears: list[dict] = []
    for row in sorted(rows, key=lambda r: r.issn_l):
        if row.title is None:
            continue
        short = abbreviate(row.title, table)
        if short is None:
            if row.short_title is not None:
                clears.append({"b_issn_l": row.issn_l})
        elif short != row.short_title:
            updates.append({"b_issn_l": row.issn_l, "b_title": short})
    return updates, clears


async def _write(session: AsyncSession, updates: list[dict], clears: list[dict]) -> None:
    if not updates and not clears:
        return
    table = cast(Table, Journal.__table__)
    await journals_write_lock(session)
    if updates:
        await session.execute(
            table.update()
            .where(table.c.issn_l == bindparam("b_issn_l"))
            .values(short_title=bindparam("b_title")),
            updates,
        )
    if clears:
        await session.execute(
            table.update().where(table.c.issn_l == bindparam("b_issn_l")).values(short_title=None),
            clears,
        )


_COLUMNS = (Journal.issn_l, Journal.title, Journal.short_title)


async def harvest_ltwa_abbrevs(
    session: AsyncSession, follow: bool = False, upto: int | None = None
) -> dict[str, Any]:
    """Recompute journals.short_title from the current LTWA table: every
    journal, or with follow=True only those stamped since the last run."""

    async def body(ingest) -> dict[str, Any]:  # type: ignore[no-untyped-def]
        entries = _cached_entries() if follow else None
        reused = entries is not None
        if entries is None:
            entries = await fetch_entries()
            await ingest.ingest_record("table", {"entries": entries})
            cache = _table_cache()
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps(entries), encoding="utf-8")
        # One index over the word table for the whole run: rebuilding it per
        # title made a full recompute take hours.
        table = LtwaTable(entries)
        scanned = abbreviated = cleared = 0
        if follow:
            async for batch in follow_batches(session, FOLLOW_STEP, _COLUMNS, BATCH, upto):
                updates, clears = short_title_changes(batch, table)
                await _write(session, updates, clears)
                scanned, abbreviated, cleared = (
                    scanned + len(batch),
                    abbreviated + len(updates),
                    cleared + len(clears),
                )
        else:
            newest = await latest_seq(session)
            rows = (await session.execute(select(*_COLUMNS))).all()
            updates, clears = short_title_changes(list(rows), table)
            await _write(session, updates, clears)
            scanned, abbreviated, cleared = len(rows), len(updates), len(clears)
            if newest > await watermark(session, FOLLOW_STEP):
                await set_watermark(session, FOLLOW_STEP, newest)
        return {
            "ltwa_entries": len(entries),
            "table_reused": reused,
            "journals_scanned": scanned,
            "abbreviated": abbreviated,
            "cleared": cleared,
        }

    filter_set = "follow" if follow else "all"
    return await run_harvest(
        SOURCE, ENTITY_TYPE, filter_set, {"page_size": PAGE_SIZE}, body, session
    )
