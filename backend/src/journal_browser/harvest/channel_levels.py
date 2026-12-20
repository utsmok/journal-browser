"""JUFO + HK-dir channel levels on journals (national publication registers).

Downloads both registers through bibliofabric — the Finnish Publication
Forum's nightly massa dump (JufoClient.download of massa.json.zip, read
with iter_dump_records) and the Norwegian kanalregister journal table 851
(HkdirClient.journals.download_csv, read with iter_table_csv) — resolves
their ISSNs to journals through issn_map, and stamps journals.jufo_* /
journals.hkdir_*. The current level is the register's latest assessment:
JUFO's Level with the newest year of its Jufo history, HK-dir's newest
non-empty Nivå column. Each run replaces all six columns, so a journal
that left a register loses that register's level.

The JUFO Channel each journal's level came from is also landed as a
source_records payload (source jufo, entity_type journal, source_pk the
ISSN-L), so the venue fusion pass can read the register's journal facts
through bibliocanon's own adapter. HK-dir has no bibliocanon adapter and
stays columns-only.
"""

import logging
from pathlib import Path
from typing import Any, cast
from uuid import uuid4

from bibliofabric.hkdir import HkdirClient, iter_table_csv
from bibliofabric.hkdir import Journal as HkdirJournal
from bibliofabric.jufo import JufoClient, iter_dump_records
from bibliofabric.jufo.models import Channel
from sqlalchemy import TEXT, any_, bindparam, select, update
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..ingest import IngestSession, store_raw_file, store_versions
from ..models import IssnMap, Journal
from .common import HarvestDataError, normalize_issn, run_harvest
from .follow import journals_write_lock

logger = logging.getLogger(__name__)

#: massa dump path under the JUFO API base URL (https://jufo-rest.csc.fi).
JUFO_DUMP_PATH = "v1.1/massa.json.zip"
#: Full URLs the two landing files are registered under in raw_files.
JUFO_URL = "https://jufo-rest.csc.fi/v1.1/massa.json.zip"
HKDIR_URL = "https://kanalregister.hkdir.no/api/krtabeller/bulk-csv?rptNr=851"

#: Journals cleared and restamped per locked transaction: the full-table
#: replace runs in chunks so other journals writers queue per chunk
#: instead of behind one whole-table UPDATE.
CLEAR_CHUNK = 5_000

#: (level, level year, register id) keyed by normalized ISSN.
JufoIndex = dict[str, Channel]
HkdirIndex = dict[str, tuple[str, int | None, str | None]]


def jufo_levels(path: Path) -> JufoIndex:
    """ISSN-keyed JUFO Channel from a massa.json.zip dump.

    A record validates into bibliofabric's Channel model; the level year
    is the newest year of its Jufo history (None when the record names
    none). First record wins per ISSN, in dump order."""
    out: JufoIndex = {}
    for channel in iter_dump_records(path):
        if channel.level is None:
            continue
        for issn in (channel.issnl, channel.issn_print, channel.issn_online):
            key = normalize_issn(issn)
            if key:
                out.setdefault(key, channel)
    return out


def hkdir_levels(path: Path) -> HkdirIndex:
    """ISSN-keyed (level, year, tidsskrift id) from a table 851 bulk CSV.

    The Nivå columns are the per-year levels; the current one is the newest
    non-empty value ("" cells and future years the register pre-prints are
    skipped). Rows that carry no level at all are left out."""
    out: HkdirIndex = {}
    for journal in iter_table_csv(path, HkdirJournal):
        dated = sorted((year, level) for year, level in journal.levels.items() if level)
        if not dated:
            continue
        year, level = dated[-1]
        stamp = (str(level), int(year), journal.tidsskrift_id)
        for issn in (journal.print_issn, journal.online_issn):
            key = normalize_issn(issn)
            if key:
                out.setdefault(key, stamp)
    return out


async def apply_channel_levels(
    session: AsyncSession, jufo: JufoIndex, hkdir: HkdirIndex, ingest: IngestSession
) -> dict[str, int]:
    """Stamp journals from the two ISSN-keyed indexes: every variant ISSN
    resolves through issn_map, the register id rides along for the record
    links, the stamped journal's JUFO Channel lands as a fusion payload,
    and journals neither register lists are cleared. The clear + restamp
    runs in chunked transactions, each under the journals write lock."""
    if not jufo and not hkdir:
        raise HarvestDataError("channel_levels: both registers parsed empty; refusing to clear")
    # One array parameter: an IN list of every register ISSN (~120k) exceeds
    # asyncpg's 32767 bind-parameter limit.
    variants = (
        await session.execute(
            select(IssnMap.issn, IssnMap.issn_l).where(
                IssnMap.issn == any_(bindparam("issns", type_=ARRAY(TEXT)))
            ),
            {"issns": list({*jufo, *hkdir})},
        )
    ).all()
    resolved: dict[str, list[str]] = {}
    for issn, issn_l in variants:
        resolved.setdefault(issn_l, []).append(issn)
    stamps: dict[str, dict[str, Any]] = {}
    for issn_l, issns in sorted(resolved.items()):
        channel = next((jufo[i] for i in issns if i in jufo), None)
        h = next((hkdir[i] for i in issns if i in hkdir), None)
        stamps[issn_l] = {
            "il": issn_l,
            "jl": int(channel.level) if channel is not None and channel.level is not None else None,
            "jy": max(channel.level_history) if channel and channel.level_history else None,
            "jid": channel.jufo_id if channel else None,
            "hl": h[0] if h else None,
            "hy": h[1] if h else None,
            "hid": h[2] if h else None,
        }
    assert ingest.run_id is not None  # start_run() ran in run_harvest
    await store_versions(
        session,
        source="jufo",
        entity_type="journal",
        harvest_run_id=ingest.run_id,
        records=[
            (issn_l, channel.model_dump(mode="json"))
            for issn_l in sorted(stamps)
            if (channel := next((jufo[i] for i in resolved[issn_l] if i in jufo), None)) is not None
        ],
    )
    # Core-table statements: the ORM's bulk-by-primary-key executemany wants
    # the bind params named after the PK and syncs session objects we do
    # not hold; the harvest writes columns only.
    table = cast("Any", Journal.__table__)
    clear_stmt = update(table).values(
        jufo_level=None,
        jufo_level_year=None,
        jufo_id=None,
        hkdir_level=None,
        hkdir_level_year=None,
        hkdir_id=None,
    )
    stamp_stmt = (
        update(table)
        .where(table.c.issn_l == bindparam("il"))
        .values(
            jufo_level=bindparam("jl"),
            jufo_level_year=bindparam("jy"),
            jufo_id=bindparam("jid"),
            hkdir_level=bindparam("hl"),
            hkdir_level_year=bindparam("hy"),
            hkdir_id=bindparam("hid"),
        )
    )
    issn_ls = sorted((await session.execute(select(Journal.issn_l))).scalars())
    for at in range(0, len(issn_ls), CLEAR_CHUNK):
        chunk = issn_ls[at : at + CLEAR_CHUNK]
        await journals_write_lock(session)
        # Clear before the restamp, so a journal that left a register
        # loses its level.
        await session.execute(clear_stmt.where(table.c.issn_l.in_(chunk)))
        rows = [stamps[i] for i in chunk if i in stamps]
        if rows:
            await session.execute(stamp_stmt, rows)
        await session.commit()
    matched = sum(1 for s in stamps.values() if s["jl"] is not None or s["hl"] is not None)
    logger.info(
        "apply_channel_levels: %d journals stamped (jufo %d, hkdir %d issn variants)",
        matched,
        len(jufo),
        len(hkdir),
    )
    return {
        "journals": len(stamps),
        "matched": matched,
        "jufo_variants": len(jufo),
        "hkdir_variants": len(hkdir),
    }


async def _land_download(
    session: AsyncSession,
    ingest: IngestSession,
    kind: str,
    source_pk: str,
    url: str,
    suffix: str,
    download,
) -> Path:
    """Fetch one register file to a temp path and land it verbatim in the
    content-addressed landing dir, registered in raw_files."""
    landing = Path(get_settings().landing_dir) / "downloads"
    landing.mkdir(parents=True, exist_ok=True)
    tmp = landing / f"channel-levels-{uuid4().hex}{suffix}"
    try:
        await download(tmp)
        data = tmp.read_bytes()
    finally:
        tmp.unlink(missing_ok=True)
    path, _, _ = await store_raw_file(
        session,
        "channel_levels",
        kind,
        url,
        data,
        suffix,
        source_pk=source_pk,
        harvest_run_id=ingest.run_id,
    )
    return path


async def refresh_channel_levels(session: AsyncSession) -> dict[str, Any]:
    """Download both registers, parse, stamp journals. Fails by naming the
    step when either download or parse comes back empty (the runs table
    records what happened)."""

    async def _body(ingest: IngestSession) -> dict[str, Any]:
        mailto = get_settings().contact_email or None
        jufo_path = await _land_download(
            session,
            ingest,
            "jufo_dump",
            "massa",
            JUFO_URL,
            ".json.zip",
            lambda dest: _download_jufo(dest, mailto),
        )
        hkdir_path = await _land_download(
            session,
            ingest,
            "hkdir_journals",
            "851",
            HKDIR_URL,
            ".csv",
            lambda dest: _download_hkdir(dest, mailto),
        )
        jufo = jufo_levels(jufo_path)
        hkdir = hkdir_levels(hkdir_path)
        if not jufo:
            raise HarvestDataError("channel_levels: jufo dump parsed empty")
        if not hkdir:
            raise HarvestDataError("channel_levels: hkdir table parsed empty")
        return await apply_channel_levels(session, jufo, hkdir, ingest)

    return await run_harvest("channel_levels", "journal", "refresh", {}, _body, session)


async def _download_jufo(dest: Path, mailto: str | None) -> None:
    async with JufoClient(mailto=mailto) as jufo_client:
        await jufo_client.download(JUFO_DUMP_PATH, dest)


async def _download_hkdir(dest: Path, mailto: str | None) -> None:
    async with HkdirClient(mailto=mailto) as hkdir_client:
        await hkdir_client.journals.download_csv(dest)
