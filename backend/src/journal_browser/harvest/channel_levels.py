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
"""

import logging
from pathlib import Path
from typing import Any, cast

from bibliofabric.hkdir import HkdirClient, iter_table_csv
from bibliofabric.hkdir import Journal as HkdirJournal
from bibliofabric.jufo import JufoClient, iter_dump_records
from sqlalchemy import TEXT, any_, bindparam, select, update
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..ingest import IngestSession
from ..models import IssnMap, Journal
from .common import HarvestDataError, normalize_issn

logger = logging.getLogger(__name__)

#: massa dump path under the JUFO API base URL (https://jufo-rest.csc.fi).
JUFO_DUMP_PATH = "v1.1/massa.json.zip"

#: (level, level year, register id) keyed by normalized ISSN.
JufoIndex = dict[str, tuple[int, int | None, str | None]]
HkdirIndex = dict[str, tuple[str, int | None, str | None]]


def jufo_levels(path: Path) -> JufoIndex:
    """ISSN-keyed (level, year, jufo id) from a massa.json.zip dump.

    A record validates into bibliofabric's Channel model; the level year is
    the newest year of its Jufo history (None when the record names none).
    First record wins per ISSN, in dump order."""
    out: JufoIndex = {}
    for channel in iter_dump_records(path):
        if channel.level is None:
            continue
        year = max(channel.level_history) if channel.level_history else None
        stamp = (int(channel.level), year, channel.jufo_id)
        for issn in (channel.issnl, channel.issn_print, channel.issn_online):
            key = normalize_issn(issn)
            if key:
                out.setdefault(key, stamp)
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
    session: AsyncSession, jufo: JufoIndex, hkdir: HkdirIndex
) -> dict[str, int]:
    """Stamp journals from the two ISSN-keyed indexes: every variant ISSN
    resolves through issn_map, the register id rides along for the record
    links, and journals neither register lists are cleared."""
    if not jufo and not hkdir:
        raise HarvestDataError("channel_levels: both registers parsed empty; refusing to clear")
    # One array parameter: an IN list of every register ISSN (~120k) exceeds
    # asyncpg's 32767 bind-parameter limit.
    variants = (
        await session.execute(
            select(IssnMap.issn, IssnMap.issn_l).where(
                IssnMap.issn == any_(bindparam("issns", type_=ARRAY(TEXT)))
            ),
            {"issns": [*jufo, *hkdir]},
        )
    ).all()
    resolved: dict[str, list[str]] = {}
    for issn, issn_l in variants:
        resolved.setdefault(issn_l, []).append(issn)
    rows: list[dict[str, Any]] = []
    for issn_l, issns in sorted(resolved.items()):
        j = next((jufo[i] for i in issns if i in jufo), None)
        h = next((hkdir[i] for i in issns if i in hkdir), None)
        rows.append(
            {
                "il": issn_l,
                "jl": j[0] if j else None,
                "jy": j[1] if j else None,
                "jid": j[2] if j else None,
                "hl": h[0] if h else None,
                "hy": h[1] if h else None,
                "hid": h[2] if h else None,
            }
        )
    # Full replace first, so a journal that left a register loses its level.
    # Core-table statements: the ORM's bulk-by-primary-key executemany wants
    # the bind params named after the PK and syncs session objects we do
    # not hold; the harvest writes columns only.
    table = cast("Any", Journal.__table__)
    await session.execute(
        update(table).values(
            jufo_level=None,
            jufo_level_year=None,
            jufo_id=None,
            hkdir_level=None,
            hkdir_level_year=None,
            hkdir_id=None,
        )
    )
    if rows:
        stmt = (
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
        await session.execute(stmt, rows)
    matched = sum(1 for r in rows if r["jl"] is not None or r["hl"] is not None)
    logger.info(
        "apply_channel_levels: %d journals stamped (jufo %d, hkdir %d issn variants)",
        matched,
        len(jufo),
        len(hkdir),
    )
    return {
        "journals": len(rows),
        "matched": matched,
        "jufo_variants": len(jufo),
        "hkdir_variants": len(hkdir),
    }


async def refresh_channel_levels(session: AsyncSession) -> dict[str, Any]:
    """Download both registers, parse, stamp journals. Fails by naming the
    step when either download or parse comes back empty (the runs table
    records what happened)."""
    ingest = IngestSession(session)
    await ingest.start_run("channel_levels", "journal", "refresh", {})
    landing = Path(get_settings().landing_dir) / "channel_levels"
    landing.mkdir(parents=True, exist_ok=True)
    mailto = get_settings().contact_email or None
    async with JufoClient(mailto=mailto) as jufo_client:
        jufo_path = await jufo_client.download(JUFO_DUMP_PATH, landing / "jufo_massa.json.zip")
    async with HkdirClient(mailto=mailto) as hkdir_client:
        hkdir_path = await hkdir_client.journals.download_csv(landing / "hkdir_851.csv")
    jufo = jufo_levels(jufo_path)
    hkdir = hkdir_levels(hkdir_path)
    if not jufo:
        raise HarvestDataError("channel_levels: jufo dump parsed empty")
    if not hkdir:
        raise HarvestDataError("channel_levels: hkdir table parsed empty")
    stats = await apply_channel_levels(session, jufo, hkdir)
    await ingest.finish_run("completed", dict(stats))
    await session.commit()
    return stats
