"""Load DOAJ's withdrawn-journals change log.

Usage: uv run python jobs/load_doaj_withdrawals.py

Two workbook downloads (the current change log and the frozen 2014-2024
one, see websources/doaj_changelog/README.md), Withdrawn tabs parsed and
loaded full-replace into doaj_withdrawals. Rerun freely.

Skip rules: the frozen historical workbook never changes, so its bytes
are re-read from the landed landing-store copy instead of re-downloaded.
When the current change log lands byte-identical to the last fetch
(raw_files content hash) and the last completed run was a full reload,
the delete+rebuild of doaj_withdrawals is skipped too — the run still
closes as completed, so the freshness table stays green.
"""

import asyncio
import json
from datetime import date
from pathlib import Path
from typing import Any, cast

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.common import HarvestDataError, download_to_landing, run_harvest
from journal_browser.ingest import IngestSession
from journal_browser.models import DoajWithdrawal, HarvestState, RawFile
from websources.doaj_changelog.client import HISTORICAL_REF, REF
from websources.doaj_changelog.parse import parse_doaj_changelog

#: Rows per insert chunk (the journal_integrity loader's value).
UPSERT_CHUNK = 2_000


async def _landed_copy(session: AsyncSession, ref: Any) -> bytes | None:
    """The newest landed copy of ref's workbook when its file still exists."""
    row = await session.scalar(
        select(RawFile)
        .where(
            RawFile.source == "doaj-withdrawals",
            RawFile.entity_type == ref.kind,
            RawFile.source_pk == ref.key,
        )
        .order_by(RawFile.fetched_at.desc(), RawFile.id.desc())
        .limit(1)
    )
    if row is None:
        return None
    path = Path(row.path)
    return path.read_bytes() if path.exists() else None


async def _reload_trusted(session: AsyncSession) -> bool:
    """True when the last completed run of this stage was a full reload:
    only then does doaj_withdrawals already hold exactly the content the
    landed copies parse to, and the rebuild can be skipped."""
    state = await session.scalar(
        select(HarvestState).where(
            HarvestState.source == "doaj-withdrawals",
            HarvestState.entity_type == "workbook",
            HarvestState.filter_set == "load_doaj_withdrawals",
            HarvestState.institution_id.is_(None),
        )
    )
    # reload=True: a full rebuild ran. table_trusted=True: the run before
    # verified byte-identical workbooks, so the table still holds exactly
    # their content. Without the second flag a skip would force the next
    # run to rebuild, and skip/rebuild would alternate forever.
    return (
        state is not None
        and state.status == "completed"
        and bool((state.stats or {}).get("reload") or (state.stats or {}).get("table_trusted"))
    )


async def _body(ingest: IngestSession) -> dict[str, Any]:
    session = ingest.session

    # The frozen 2014-2024 workbook never changes: reuse the landed copy.
    historical = await _landed_copy(session, HISTORICAL_REF)
    historical_reused = historical is not None
    if historical is None:
        historical, _ = await download_to_landing(
            session,
            ingest,
            "doaj-withdrawals",
            HISTORICAL_REF.kind,
            HISTORICAL_REF.url,
            ".xlsx",
            source_pk=HISTORICAL_REF.key,
        )
    await ingest.commit()

    data, is_new = await download_to_landing(
        session,
        ingest,
        "doaj-withdrawals",
        REF.kind,
        REF.url,
        ".xlsx",
        source_pk=REF.key,
    )
    stats: dict[str, Any] = {
        "files_new": (0 if historical_reused else 1) + (1 if is_new else 0),
        "files_known": (1 if historical_reused else 0) + (0 if is_new else 1),
    }

    if not is_new and historical_reused and await _reload_trusted(session):
        # Byte-identical current log, landed frozen workbook, and the last
        # completed run rebuilt the table: doaj_withdrawals already holds
        # exactly this content.
        stats["withdrawals"] = int(
            await session.scalar(select(func.count()).select_from(DoajWithdrawal)) or 0
        )
        stats["reload"] = False
        stats["table_trusted"] = True
        return stats

    entries: dict[tuple[str, date, str | None], dict[str, Any]] = {}
    for workbook in (historical, data):
        for entry in parse_doaj_changelog(workbook):
            entries.setdefault(
                (entry.issn, entry.withdrawn_on, entry.reason),
                {
                    "issn": entry.issn,
                    "title": entry.title,
                    "withdrawn_on": entry.withdrawn_on,
                    "reason": entry.reason,
                },
            )
    rows = sorted(entries.values(), key=lambda r: (r["withdrawn_on"], r["issn"]))
    if not rows:
        raise HarvestDataError(
            "doaj-withdrawals: workbooks parsed to zero entries; refusing to clear"
        )
    await session.execute(delete(DoajWithdrawal))
    for at in range(0, len(rows), UPSERT_CHUNK):
        await session.execute(
            pg_insert(cast("Any", DoajWithdrawal.__table__)).values(rows[at : at + UPSERT_CHUNK])
        )
    stats["withdrawals"] = len(rows)
    stats["reload"] = True
    return stats


async def main() -> dict[str, Any]:
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        stats = await run_harvest(
            "doaj-withdrawals",
            "workbook",
            "load_doaj_withdrawals",
            {"url": REF.url},
            _body,
            session,
        )
    await engine.dispose()
    print(json.dumps(stats, default=str))
    return stats


if __name__ == "__main__":
    asyncio.run(main())
