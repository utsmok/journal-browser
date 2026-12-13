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

from sqlalchemy import CursorResult, bindparam, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..identifiers import normalize_fundref, normalize_ror
from ..models import FunderRorMap, HarvestRun, JiscFunder, RawFile
from .common import HarvestDataError, run_harvest
from .funders import refresh_funder_links
from .jisc_normalize import _funder_ids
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
    """Apply the jisc_funders.ror ownership rule: the funder-ror-map stage
    owns the ror of every row whose Jisc identifiers list no ROR, and
    re-maps it every run — including correcting a stored value the map no
    longer agrees with (never fill-only, so a wrong mapping is never
    pinned). A row whose identifiers do carry a ROR keeps the Jisc value;
    jisc_normalize's upsert never blanks the column, so a mapped value
    survives the weekly refresh until the map corrects it.
    openalex_funders stays fill-only: the OpenAlex payload is that
    column's authority (refresh_openalex_funders rewrites it)."""
    mapped = dict((await session.execute(select(FunderRorMap.fundref, FunderRorMap.ror))).all())
    rows = (
        await session.execute(
            select(JiscFunder.id, JiscFunder.identifiers, JiscFunder.fundref, JiscFunder.ror)
        )
    ).all()
    remaps: list[dict[str, Any]] = []
    for jisc_id, idents, fundref, ror in rows:
        jisc_ror, _ = _funder_ids(idents)
        if jisc_ror is not None or fundref is None:
            continue
        if (mapped_ror := mapped.get(fundref)) is not None and mapped_ror != ror:
            remaps.append({"b_id": jisc_id, "b_ror": mapped_ror})
    if remaps:
        await session.execute(
            cast("Any", JiscFunder.__table__)
            .update()
            .where(JiscFunder.__table__.c.id == bindparam("b_id"))
            .values(ror=bindparam("b_ror")),
            remaps,
        )
    stats: dict[str, int] = {"jisc_funders": len(remaps)}
    result = await session.execute(
        text(
            "UPDATE openalex_funders f SET ror = m.ror"
            " FROM funder_ror_map m"
            " WHERE f.fundref = m.fundref AND f.ror IS NULL"
        )
    )
    stats["openalex_funders"] = cast(CursorResult[Any], result).rowcount or 0
    return stats


async def _map_and_backfill(session: AsyncSession, dump_path: Path) -> dict[str, Any]:
    """funder_ror_map from one ROR dump file (the zip or its JSON), then
    backfill + funder_links. Full replace of mapped ids; ids that left the
    dump are dropped by the truncation below (the dump is the authority on
    the mapping)."""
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
    logger.info("_map_and_backfill: %s", stats)
    return stats


async def build_funder_ror_map(session: AsyncSession, dump_path: Path) -> dict[str, Any]:
    """funder_ror_map from one ROR dump file (the manual --dump route), as
    a harvest_runs run (ror/funder_ror_map, filter_set build)."""
    config = {"dump": str(dump_path)}

    async def body(_ingest: Any) -> dict[str, Any]:
        return await _map_and_backfill(session, dump_path)

    final = await run_harvest("ror", "funder_ror_map", "build", config, body, session)
    logger.info("build_funder_ror_map: %s", final)
    return final


async def _last_mapped_release(session: AsyncSession) -> str | None:
    """dump release id (raw_files.source_pk) the newest completed
    funder_ror_map run recorded, or None before the first such run (and
    after a manual --dump build, which records no release)."""
    stats = (
        await session.execute(
            select(HarvestRun.stats)
            .where(
                HarvestRun.source == "ror",
                HarvestRun.entity_type == "funder_ror_map",
                HarvestRun.status == "completed",
            )
            .order_by(HarvestRun.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    return (stats or {}).get("dump_release")


async def refresh_funder_ror_map(session: AsyncSession) -> dict[str, Any]:
    """Build the map from the newest stored ROR dump, refreshing it first
    (refresh_ror_dump returns None when the newest release is stored).
    Release-gated: when that release is the one the last completed run
    already mapped, the dump is not re-parsed and the funder_ror_map
    table is left alone — the run then only re-backfills the ror columns
    (weekly jisc refreshes hand the map new rows to own) and rebuilds
    funder_links. Either path records a completed run, so freshness never
    ages the stage out."""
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
    last_release = await _last_mapped_release(session)
    dump_path = Path(raw.path)

    async def body(_ingest: Any) -> dict[str, Any]:
        stats: dict[str, Any] = {"dump_release": raw.source_pk}
        if last_release == raw.source_pk:
            stats["skip_dump_parse"] = f"release {raw.source_pk} is already mapped"
            stats["backfilled"] = await backfill_funder_rors(session)
            stats["funder_links"] = await refresh_funder_links(session)
            logger.info("refresh_funder_ror_map: release %s unchanged; %s", raw.source_pk, stats)
        else:
            stats.update(await _map_and_backfill(session, dump_path))
        return stats

    final = await run_harvest(
        "ror", "funder_ror_map", "refresh", {"release": raw.source_pk}, body, session
    )
    if dump_stats is None:
        final["dump_refresh"] = "release already stored"
    logger.info("refresh_funder_ror_map: release %s", raw.source_pk)
    return final
