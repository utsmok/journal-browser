"""ROR records for partner_institutions: gap-fill, dump refresh, monthly release.

Usage: uv run python jobs/harvest_ror.py [--dump-latest] [--dump PATH] [--refresh]
[--ttl-days N] [--limit N]

Default: fetch a record for every partner the table only knows from a work
payload (payload IS NULL), plus every record older than --ttl-days (30),
in ROR id order. The refresh brings status changes, relocations and type
edits in: ROR publishes a new data dump every month. --refresh re-fetches
every row instead; --limit N stops after N rows, for a first run in
several slices. --dump-latest bulk-refreshes every partner from the newest
Zenodo data dump first (skipped when that release is already stored), so
the API pass only asks about partners the dump lacks. ROR (https://ror.org,
data CC0) serves each record at
https://api.ror.org/v2/organizations/{id}. The request names the
configured contact (settings.contact_email) in its User-Agent, which puts
it in ROR's polite pool. ROR allows 2000 requests per 5 minutes per
address; the client paces at 5 requests per second, well under it.

A 404 marks the row not_found and leaves the payload empty; the id is
asked again once that mark is as old as the ttl (ROR registers new ids).
Idempotent; commits per chunk, so an interrupted run resumes as a rerun.
"""

import json
import logging
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any, TextIO, cast

from bibliofabric.ror import RorClient, RorSettings
from bibliofabric.ror.dump import iter_dump_records
from sqlalchemy import and_, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..identifiers import normalize_ror
from ..ingest import IngestSession
from ..models import PartnerInstitution, RawFile
from .common import HarvestDataError, paced_single_gets, store_landing_file
from .partner_rollup import build_search_fields, refresh_partner_rollups

logger = logging.getLogger(__name__)

ROR_API = "https://api.ror.org/v2/organizations/"
#: the API client paces at 5 requests per second (300 per 5 minutes), with
#: 5 requests in flight; bibliofabric's Limiter spaces the starts
ROR_REQUESTS_PER_SECOND = 5.0
ROR_CONCURRENCY = 5
#: rows per fetch-and-commit chunk
CHUNK = 500
#: mark for a ROR id the registry does not know (yet)
NOT_FOUND = "not_found"
#: a record older than this many days is fetched again
TTL_DAYS = 30

#: names[] types in order of preference for the display name.
_NAME_PRIORITY = ("ror_display", "label", "acronym", "alias")
#: types in order of preference for the one type a partner is grouped
#: under. ROR lists an organisation's roles in no particular order, and
#: what it is comes first: a teaching hospital that also hands out grants
#: is healthcare.
_TYPE_PRIORITY = (
    "education",
    "healthcare",
    "facility",
    "government",
    "company",
    "nonprofit",
    "archive",
    "funder",
    "other",
)
_COLUMNS = (
    "name",
    "org_type",
    "country_code",
    "city",
    "lat",
    "lng",
    "parent_ror",
    "parent_name",
    "status",
    "payload",
    "search_text",
    "acronyms",
)


def display_name(names: list[dict[str, Any]]) -> str | None:
    """First non-empty value of the most preferred name type."""
    for kind in _NAME_PRIORITY:
        for entry in names:
            if kind in (entry.get("types") or []) and (value := (entry.get("value") or "").strip()):
                return value
    return None


def display_type(types: list[str]) -> str | None:
    """The most preferred type of a ROR record; a type outside the priority
    list ranks last, in registry order."""
    rank = {kind: i for i, kind in enumerate(_TYPE_PRIORITY)}
    ordered = sorted(types, key=lambda kind: rank.get(kind, len(rank)))
    return ordered[0] if ordered else None


def ror_row(record: dict[str, Any], ror: str) -> dict[str, Any]:
    """partner_institutions columns from one ROR v2 organization record.

    Coordinates come from the first location whose GeoNames details carry
    both; the city is the GeoNames city, or the place name for records
    without one."""
    geonames = [loc.get("geonames_details") or {} for loc in record.get("locations") or []]
    geo = next((g for g in geonames if g.get("lat") is not None and g.get("lng") is not None), {})
    parent = next(
        (r for r in record.get("relationships") or [] if (r.get("type") or "").lower() == "parent"),
        {},
    )
    types = record.get("types") or []
    name = display_name(record.get("names") or [])
    city = geo.get("city") or geo.get("name")
    search_text, acronyms = build_search_fields(ror=ror, name=name, city=city, payload=record)
    return {
        "ror": ror,
        "name": name,
        "org_type": display_type(types),
        "country_code": geo.get("country_code"),
        "city": city,
        "lat": geo.get("lat"),
        "lng": geo.get("lng"),
        "parent_ror": normalize_ror(parent.get("id")),
        "parent_name": parent.get("label"),
        "status": record.get("status"),
        "payload": record,
        "search_text": search_text,
        "acronyms": acronyms or None,
    }


def _get(client: RorClient):
    """Single-record GET for paced_single_gets; a 404 maps to None there.

    The client raises bibliofabric's NotFoundError on a 404 itself, and
    returns the record validated into the typed Organization model; the
    stored payload stays the full record dump."""

    async def fetch(ror: str) -> dict[str, Any]:
        org = await client.organizations.get(f"https://ror.org/{ror}")
        return org.model_dump(mode="json")

    return fetch


async def harvest_ror(
    session: AsyncSession,
    *,
    refresh: bool = False,
    limit: int | None = None,
    ttl_days: int = TTL_DAYS,
) -> dict[str, int]:
    """Fetch ROR records for the rows without one and for the records older
    than `ttl_days`, and upsert them. A not_found mark is trusted until it
    is that old, then the id is asked for again."""
    stats = {"selected": 0, "fetched": 0, "not_found": 0, "failed": 0}
    ingest = IngestSession(session)
    await ingest.start_run(
        "ror",
        "partner",
        "refresh" if refresh else f"ttl:{ttl_days}",
        {"refresh": refresh, "limit": limit, "ttl_days": ttl_days},
    )
    stmt = select(PartnerInstitution.ror).order_by(PartnerInstitution.ror)
    if not refresh:
        stale = PartnerInstitution.updated_at < func.now() - timedelta(days=ttl_days)
        stmt = stmt.where(
            or_(
                and_(
                    PartnerInstitution.payload.is_(None),
                    PartnerInstitution.status.is_distinct_from(NOT_FOUND),
                ),
                stale,
            )
        )
    if limit is not None:
        stmt = stmt.limit(limit)
    todo = [ror for (ror,) in (await session.execute(stmt)).all()]
    stats["selected"] = len(todo)
    if not todo:
        await ingest.finish_run("completed", dict(stats))
        await session.commit()
        return stats
    contact = get_settings().contact_email
    table = cast("Any", PartnerInstitution.__table__)
    # ROR reads the mailto out of the User-Agent for its polite pool; the
    # client's Limiter spaces starts at ROR_REQUESTS_PER_SECOND.
    async with RorClient(
        settings=RorSettings(
            max_requests_per_second=ROR_REQUESTS_PER_SECOND, max_concurrency=ROR_CONCURRENCY
        ),
        mailto=contact or None,
    ) as client:
        for start in range(0, len(todo), CHUNK):
            chunk = todo[start : start + CHUNK]
            payloads, failed = await paced_single_gets(_get(client), chunk)
            stats["failed"] += len(failed)
            if failed:
                logger.warning(
                    "harvest_ror: %d lookups failed, e.g. %s", len(failed), sorted(failed)[:5]
                )
            missing = [
                ror for ror, payload in payloads.items() if payload is None and ror not in failed
            ]
            fetched = [
                ror_row(payload, ror)
                for ror, payload in payloads.items()
                if payload is not None and ror not in failed
            ]
            if fetched:
                await _upsert(session, fetched)
            if missing:
                await session.execute(
                    update(table)
                    .where(table.c.ror.in_(missing))
                    .values(status=NOT_FOUND, updated_at=text("now()"))
                )
            await session.commit()
            stats["fetched"] += len(fetched)
            stats["not_found"] += len(missing)
            logger.info(
                "harvest_ror: %d/%d ids done (fetched %d, not found %d)",
                min(start + CHUNK, len(todo)),
                len(todo),
                stats["fetched"],
                stats["not_found"],
            )
    if stats["fetched"] > 0:
        await refresh_partner_rollups(session)
        await session.commit()
    await ingest.finish_run("completed", dict(stats))
    await session.commit()
    logger.info("harvest_ror: %s", stats)
    return stats


async def _upsert(session: AsyncSession, rows: list[dict[str, Any]]) -> None:
    """Write ror_row results. A ROR record without a value keeps what the
    work payload gave; openalex_id is never touched."""
    table = cast("Any", PartnerInstitution.__table__)
    stmt = pg_insert(table).values(rows)
    await session.execute(
        stmt.on_conflict_do_update(
            index_elements=["ror"],
            set_={
                **{
                    col: func.coalesce(stmt.excluded[col], table.c[col])
                    for col in _COLUMNS
                    if col not in ("payload", "search_text", "acronyms")
                },
                "payload": stmt.excluded.payload,
                "search_text": stmt.excluded.search_text,
                "acronyms": stmt.excluded.acronyms,
                "updated_at": text("now()"),
            },
        )
    )


def _decode_array(stream: TextIO) -> Iterator[dict[str, Any]]:
    """The objects of a top-level JSON array, decoded one at a time from
    1 MB reads, so the array never sits in memory as one value."""
    decoder = json.JSONDecoder()
    buffer, pos = "", 0
    while True:
        chunk = stream.read(1 << 20)
        buffer, pos = buffer[pos:] + chunk, 0
        while True:
            while pos < len(buffer) and buffer[pos] in " \t\r\n,[":
                pos += 1
            if pos >= len(buffer) or buffer[pos] == "]":
                break
            try:
                record, pos = decoder.raw_decode(buffer, pos)
            except json.JSONDecodeError:
                if not chunk:
                    raise
                break  # the object continues in the next read
            yield record
        if not chunk:
            return


def dump_records(path: Path) -> Iterator[dict[str, Any]]:
    """Every organization record of a ROR data dump: the zip from
    https://zenodo.org/communities/ror-data, or the JSON file inside it. A
    zip is parsed by bibliofabric's iter_dump_records, which streams the
    records and picks the schema v2 member of v1 zips; a bare JSON file is
    streamed here. Both hold the same v2 records the API serves."""
    if path.suffix != ".zip":
        with path.open(encoding="utf-8") as stream:
            yield from _decode_array(stream)
        return
    for org in iter_dump_records(path):
        yield org.model_dump(mode="json")


async def load_ror_dump(session: AsyncSession, path: Path) -> dict[str, int]:
    """Fill and refresh partner_institutions from a ROR data dump instead of
    the API: every partner the dump holds gets the dump's record, whatever
    its age. A partner the dump lacks stays as it was, for the API pass."""
    wanted = set((await session.execute(select(PartnerInstitution.ror))).scalars())
    stats = {"partners": len(wanted), "records": 0, "loaded": 0}
    rows: list[dict[str, Any]] = []
    for record in dump_records(path):
        stats["records"] += 1
        ror = normalize_ror(record.get("id"))
        if ror is None or ror not in wanted:
            continue
        rows.append(ror_row(record, ror))
        if len(rows) == CHUNK:
            await _upsert(session, rows)
            await session.commit()
            stats["loaded"] += len(rows)
            rows = []
    if rows:
        await _upsert(session, rows)
        await session.commit()
        stats["loaded"] += len(rows)
    if stats["loaded"] > 0:
        await refresh_partner_rollups(session)
        await session.commit()
    stats["not_in_dump"] = stats["partners"] - stats["loaded"]
    logger.info("load_ror_dump: %s", stats)
    return stats


async def refresh_ror_dump(session: AsyncSession) -> dict[str, Any] | None:
    """Bulk refresh every partner from the newest Zenodo dump release.

    Idempotent per release: the release version is looked up in raw_files
    first, so a rerun (or the nightly stage running while ROR still
    publishes monthly) skips the 100 MB+ download and the re-read and
    returns None, leaving the work to the API gap fill. On a new release
    the zip lands in landing/ror/dump/<version>.zip through the client's
    atomic download, every partner the dump holds gets its record
    (load_ror_dump), and the file is recorded in raw_files so a crash
    between download and record replays the cheap upsert path.
    """
    contact = get_settings().contact_email
    async with RorClient(
        settings=RorSettings(
            max_requests_per_second=ROR_REQUESTS_PER_SECOND, max_concurrency=ROR_CONCURRENCY
        ),
        mailto=contact or None,
    ) as client:
        dump = await client.dumps.latest()
        version = dump.version or (str(dump.record_id) if dump.record_id is not None else None)
        zip_url = dump.zip_url
        if not version or not zip_url:
            raise HarvestDataError(
                f"ROR dump release carries no version or zip file (title: {dump.title!r})"
            )
        existing = await session.scalar(
            select(RawFile).where(
                RawFile.source == "ror",
                RawFile.entity_type == "dump",
                RawFile.source_pk == version,
            )
        )
        if existing is not None and Path(existing.path).exists():
            logger.info(
                "refresh_ror_dump: release %s already stored at %s; nothing to do",
                version,
                existing.path,
            )
            return None
        landing = Path(get_settings().landing_dir) / "ror" / "dump"
        landing.mkdir(parents=True, exist_ok=True)
        dest = landing / f"{version}.zip"
        await client.dumps.download(dump, dest)
        stats = await load_ror_dump(session, dest)
        await store_landing_file(
            session,
            source="ror",
            entity_type="dump",
            source_pk=version,
            url=zip_url,
            path=dest,
        )
        await session.commit()
        logger.info("refresh_ror_dump: release %s loaded: %s", version, stats)
        return stats
