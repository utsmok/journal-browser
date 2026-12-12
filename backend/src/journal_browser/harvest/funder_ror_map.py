"""FundRef -> ROR funder map from the ROR data dump (funder_ror_map).

Crossref is replacing Funder Registry ids with ROR ids, so funder identity
resolves through ROR first. ROR records carry the registry's ids as
fundref external ids; this module indexes them into funder_ror_map, then
backfills the canonical ror columns of jisc_funders and openalex_funders
and rebuilds funder_links. fundref stays as a lookup alias: a funder
whose fundref maps gets its ROR, and funder_links match on ROR.

Usage: uv run python jobs/harvest_funder_ror_map.py [--dump PATH]
Without --dump the job first refreshes the stored Zenodo dump
(harvest/ror.refresh_ror_dump; skips releases it already stored) and reads
the newest landed copy; with no dump stored at all it fails by naming the
step.
"""

import logging
from pathlib import Path
from typing import Any, cast

from sqlalchemy import CursorResult, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..identifiers import normalize_fundref, normalize_ror
from ..ingest import IngestSession
from ..models import FunderRorMap, RawFile
from .common import HarvestDataError
from .funders import refresh_funder_links
from .ror import display_name, dump_records, refresh_ror_dump

logger = logging.getLogger(__name__)

#: rows per upsert chunk
CHUNK = 5_000


def fundref_ids_of(record: dict[str, Any]) -> list[str]:
    """Bare FundRef ids of one ROR organization record: the preferred value
    first, then the rest of ``all``, deduplicated."""
    out: list[str] = []
    for ext in record.get("external_ids") or []:
        if str(ext.get("type") or "").lower() != "fundref":
            continue
        for value in [ext.get("preferred"), *(ext.get("all") or [])]:
            fid = normalize_fundref(value)
            if fid and fid not in out:
                out.append(fid)
    return out


async def backfill_funder_rors(session: AsyncSession) -> dict[str, int]:
    """Fill NULL ror columns on jisc_funders and openalex_funders from the
    map. ROR is canonical: a ror already stored is never overwritten, and a
    fundref without a map row keeps its NULL (its links stay on fundref)."""
    stats: dict[str, int] = {}
    for table in ("jisc_funders", "openalex_funders"):
        result = await session.execute(
            text(
                f"UPDATE {table} f SET ror = m.ror"
                " FROM funder_ror_map m"
                " WHERE f.fundref = m.fundref AND f.ror IS NULL"
            )
        )
        stats[table] = cast(CursorResult[Any], result).rowcount or 0
    return stats


async def build_funder_ror_map(session: AsyncSession, dump_path: Path) -> dict[str, Any]:
    """funder_ror_map from one ROR dump file (the zip or its JSON), then
    backfill + funder_links. Full replace of mapped ids; ids that left the
    dump are dropped by the caller's truncation below (the dump is the
    authority on the mapping)."""
    ingest = IngestSession(session)
    await ingest.start_run("ror", "funder_ror_map", "build", {"dump": str(dump_path)})
    stats: dict[str, Any] = {"records": 0, "mapped": 0}
    pairs: dict[str, tuple[str, str | None]] = {}
    for record in dump_records(Path(dump_path)):
        stats["records"] += 1
        ror = normalize_ror(record.get("id"))
        if ror is None:
            continue
        for fid in fundref_ids_of(record):
            pairs[fid] = (ror, display_name(record.get("names") or []))
    if stats["records"] == 0:
        raise HarvestDataError(f"funder_ror_map: dump {dump_path} has no records")
    await session.execute(text("delete from funder_ror_map"))
    rows = [
        {"fundref": fid, "ror": ror, "name": name} for fid, (ror, name) in sorted(pairs.items())
    ]
    for start in range(0, len(rows), CHUNK):
        stmt = pg_insert(cast("Any", FunderRorMap.__table__)).values(rows[start : start + CHUNK])
        await session.execute(
            stmt.on_conflict_do_update(
                index_elements=["fundref"],
                set_={"ror": stmt.excluded.ror, "name": stmt.excluded.name},
            )
        )
    stats["mapped"] = len(rows)
    stats["backfilled"] = await backfill_funder_rors(session)
    stats["funder_links"] = await refresh_funder_links(session)
    await ingest.finish_run("completed", dict(stats))
    await session.commit()
    logger.info("build_funder_ror_map: %s", stats)
    return stats


async def refresh_funder_ror_map(session: AsyncSession) -> dict[str, Any]:
    """Build the map from the newest stored ROR dump, refreshing it first
    (refresh_ror_dump returns None when the newest release is stored)."""
    dump_stats = await refresh_ror_dump(session)
    raw = (
        await session.execute(
            select(RawFile)
            .where(RawFile.source == "ror", RawFile.entity_type == "dump")
            .order_by(RawFile.fetched_at.desc(), RawFile.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if raw is None:
        raise HarvestDataError(
            "funder_ror_map: no ROR dump stored; run jobs/harvest_ror.py --dump-latest first"
        )
    stats = await build_funder_ror_map(session, Path(raw.path))
    stats["dump_release"] = raw.source_pk
    if dump_stats is None:
        stats["dump_refresh"] = "release already stored"
    logger.info("refresh_funder_ror_map: release %s", raw.source_pk)
    return stats
