"""OpenAPC harvest: land release CSVs, journal ISSN-L×period aggregates, per-article evidence.

ODbL data from the OpenAPC release archive on Zenodo, read through
bibliofabric.openapc at the release named by RELEASE_PIN below.
Collect-only: raw files land before any normalization, and every
normalization pass re-reads the landed copy, never in-memory fetch bytes.
"""

import csv
import itertools
import logging
from collections.abc import Awaitable, Callable, Iterable, Iterator
from pathlib import Path
from statistics import fmean
from typing import Any

from bibliofabric.openapc import OpenapcClient, OpenapcSettings, ReleaseArchive
from sqlalchemy import delete, insert, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..harvest.denorm import refresh_apcs
from ..ingest import IngestSession, store_raw_file, store_versions
from ..models import ApcEvidence, HarvestRun, JournalApcAggregate, RawFile, SourceRecord
from .common import (
    HarvestDataError,
    download_with_retry,
    ensure_home_institution,
    issn_checksum_ok,
    lookup_issn_l,
    normalize_issn,
    parse_csv_rows,
    require_headers,
    run_harvest,
)

logger = logging.getLogger(__name__)

SOURCE = "openapc"

# The release the harvest reads (a Zenodo version tag of the OpenAPC
# record family 6883472); None follows the newest release. The newest
# release on 2026-12-09 was v5.17.2-1-0. Bumping the pin is a deliberate
# data change: aggregates and evidence rows shift with the release.
RELEASE_PIN: str | None = "v5.17.2-1-0"

# Release-archive entity (the bibliofabric.openapc.dialect.RELEASE_FILES
# keys, which follow the files) -> raw_files entity_type, the harvest
# vocabulary. Every file lands raw; only apc + ta are normalized.
ENTITIES: dict[str, str] = {
    "apc_de": "apc",
    "transformative_agreements": "ta",
    "contracts": "contracts",
    "additional_costs": "additional_costs",
    "bpc": "bpc",
}

Resolver = Callable[[str | None], Awaitable[str | None]]

# OpenAPC writes missing values as NA (plus the usual empties).
_MISS = {"", "na", "nan", "none", "null", "-"}


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    v = value.strip()
    return v if v.lower() not in _MISS else None


def _to_int(value: str | None) -> int | None:
    v = _clean(value)
    if v is None:
        return None
    try:
        return int(v)
    except ValueError:
        return None


def _to_euro(value: str | None) -> float | None:
    v = _clean(value)
    if v is None:
        return None
    try:
        return round(float(v), 2)
    except ValueError:
        return None


def _to_bool(value: str | None) -> bool | None:
    v = _clean(value)
    if v is None:
        return None
    return {"true": True, "false": False}.get(v.lower())


async def build_aggregates(
    rows: Iterable[dict[str, str]], resolve: Resolver
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Group apc_de + TA rows by (issn_l, period) -> insert-ready aggregate dicts.

    A row's own issn_l column wins; otherwise resolve(issn), a strict
    issn_map lookup (None when unmapped — never key a non-linking ISSN).
    Rows with no ISSN-L or no parseable period are skipped and counted.
    """
    groups: dict[tuple[str, int], list[float | None]] = {}
    counters = {"rows": 0, "unresolved_issn": 0, "invalid_issn": 0, "skipped": 0}
    for row in rows:
        counters["rows"] += 1
        try:
            issn_l = normalize_issn(_clean(row.get("issn_l")))
            if issn_l is None:
                issn_l = await resolve(_clean(row.get("issn")))
            if issn_l is not None and not issn_checksum_ok(issn_l):
                counters["invalid_issn"] += 1
                logger.warning(
                    "openapc: checksum-invalid ISSN %r skipped (doi=%s)", issn_l, row.get("doi")
                )
                continue
            period = _to_int(row.get("period"))
            if issn_l is None:
                counters["unresolved_issn"] += 1
                continue
            if period is None:
                counters["skipped"] += 1
                continue
            groups.setdefault((issn_l, period), []).append(_to_euro(row.get("euro")))
        except Exception:  # per-record isolation: one bad row never kills the run
            counters["skipped"] += 1
            logger.warning("openapc aggregate row skipped: %r", row.get("doi"))
    # Articles an agreement paid for arrive as €0 and rows without an amount
    # as None. Only amounts above zero describe what a publication cost, so
    # they alone feed the euro_* figures; the counts keep the rest visible.
    aggregates = []
    for (issn_l, period), euros in sorted(groups.items()):
        paid = [e for e in euros if e is not None and e > 0]
        aggregates.append(
            {
                "issn_l": issn_l,
                "period": period,
                "source": SOURCE,
                "article_count": len(euros),
                "paid_count": len(paid),
                "zero_count": sum(1 for e in euros if e == 0),
                "euro_min": min(paid) if paid else None,
                "euro_max": max(paid) if paid else None,
                "euro_mean": round(fmean(paid), 2) if paid else None,
            }
        )
    return aggregates, counters


async def build_evidence(
    ta_rows: list[dict[str, str]],
    institution_name: str,
    resolve: Resolver,
    contracts_map: dict[str, str],
) -> tuple[list[dict[str, Any]], int]:
    """TA rows for one institution -> apc_evidence field dicts (+ verbatim payloads).

    resolve must return None when unmapped: a third-party ISSN is not
    assumed to be a linking ISSN. Returns (items, agreements filled from
    contracts). Items get their final source_pk in ingest_evidence().
    """
    target = institution_name.strip().lower()
    items: list[dict[str, Any]] = []
    filled = 0
    for row in ta_rows:
        institution = _clean(row.get("institution"))
        if institution is None or institution.lower() != target:
            continue
        group_id = _clean(row.get("group_id"))
        doi = _clean(row.get("doi"))
        issn_l = normalize_issn(_clean(row.get("issn_l")))
        if issn_l is not None and not issn_checksum_ok(issn_l):
            logger.warning(
                "openapc evidence: checksum-invalid ISSN %r dropped (doi=%s)", issn_l, doi
            )
            issn_l = None
        if issn_l is None:
            issn_l = await resolve(_clean(row.get("issn")))
        agreement = _clean(row.get("agreement"))
        if agreement is None and group_id and group_id in contracts_map:
            agreement = contracts_map[group_id]
            filled += 1
        items.append(
            {
                "source_pk": f"{group_id}|{doi}" if (group_id or doi) else None,
                "payload": dict(row),
                "fields": {
                    "doi": doi,
                    "period": _to_int(row.get("period")),
                    "euro": _to_euro(row.get("euro")),
                    "is_hybrid": _to_bool(row.get("is_hybrid")),
                    "agreement": agreement,
                    "group_id": group_id,
                    "issn_l": issn_l,
                },
            }
        )
    return items, filled


async def _land_release(
    session: AsyncSession, ingest: IngestSession, limit: int | None = None
) -> tuple[dict[str, Path] | None, dict[str, Any]]:
    """Download the pinned Zenodo release and land its five CSVs, or
    return (None, facts) when this release is already fully landed and the
    run is not a --limit smoke run: Zenodo version records are immutable,
    so the landed record URL pins the file contents. A rerun over an
    unchanged release then skips the download AND the aggregate/evidence
    rebuild, while the run itself still closes as completed (freshness).

    The archive streams to a temporary file through bibliofabric (its
    pacing and retries), and every CSV member lands content-addressed via
    store_raw_file, so a rerun over an unchanged file touches the stored
    copy instead of duplicating it. Normalization reads those landed
    copies, never the fetch bytes. Returns (entity_type -> landed path or
    None when skipped, release facts for the run stats).
    """
    settings = get_settings()
    async with OpenapcClient(
        settings=OpenapcSettings(timeout=120.0),
        mailto=settings.contact_email or None,
    ) as client:
        release = await client.releases.resolve(version=RELEASE_PIN)
        record_url = f"https://zenodo.org/records/{release.record_id}"
        if limit is None:
            completed_release = await session.scalar(
                select(HarvestRun.id)
                .where(
                    HarvestRun.source == SOURCE,
                    HarvestRun.entity_type == "apc_row",
                    HarvestRun.status == "completed",
                    HarvestRun.stats["release_record_id"].astext == str(release.record_id),
                )
                .limit(1)
            )
            known = set(
                (
                    await session.execute(
                        select(RawFile.entity_type).where(
                            RawFile.source == SOURCE,
                            RawFile.url == record_url,
                            RawFile.entity_type.in_(ENTITIES.values()),
                        )
                    )
                ).scalars()
            )
            if completed_release is not None and known == set(ENTITIES.values()):
                logger.info(
                    "openapc: release %s (record %s) already landed; skipping download and rebuild",
                    release.version,
                    release.record_id,
                )
                return None, {
                    "release_version": release.version,
                    "release_record_id": release.record_id,
                    "files_skipped": len(known),
                }
        landing = Path(settings.landing_dir) / "downloads"
        landing.mkdir(parents=True, exist_ok=True)
        tmp = landing / f"openapc-{release.record_id}.zip"
        try:
            await download_with_retry(
                lambda: client.files.download_archive(release, tmp),
                tmp,
                retries=3,
                label="openapc/archive",
            )
            paths: dict[str, Path] = {}
            facts: dict[str, Any] = {
                "release_version": release.version,
                "release_record_id": release.record_id,
                "files_new": 0,
                "files_known": 0,
            }
            with ReleaseArchive(tmp, release=release) as archive:
                for entity, entity_type in ENTITIES.items():
                    path, _, is_new = await store_raw_file(
                        session,
                        SOURCE,
                        entity_type,
                        record_url,
                        archive.file_bytes(entity),
                        ".csv",
                        source_pk=archive.member_name(entity),
                        harvest_run_id=ingest.run_id,
                    )
                    paths[entity_type] = path
                    facts["files_new" if is_new else "files_known"] += 1
        finally:
            tmp.unlink(missing_ok=True)
    logger.info(
        "openapc: release %s (record %s): %d files new, %d known",
        release.version,
        release.record_id,
        facts["files_new"],
        facts["files_known"],
    )
    return paths, facts


async def _body(ingest: IngestSession, limit: int | None) -> dict[str, Any]:
    session = ingest.session
    stats: dict[str, Any] = {}

    # 1. Land the pinned release; normalization re-reads the landed
    # copies, never the fetch bytes.
    paths, landed = await _land_release(session, ingest, limit)
    stats.update(landed)
    if paths is None:
        # The release is byte-identical to what is landed and already
        # normalized; rebuilding would rewrite identical aggregate and
        # evidence rows. The run still closes as completed.
        stats["unchanged_release"] = True
        return stats
    await ingest.commit()

    _REQUIRED_HEADERS: dict[str, set[str]] = {
        "apc": {"issn_l", "issn", "doi", "period", "euro"},
        "ta": {"issn_l", "institution", "group_id", "doi", "agreement", "is_hybrid", "euro"},
        "contracts": {"group_id", "contract_name"},
    }

    def iter_rows(entity_type: str) -> Iterator[dict[str, str]]:
        required = _REQUIRED_HEADERS[entity_type]
        with paths[entity_type].open("r", encoding="utf-8-sig", errors="replace", newline="") as fh:
            reader = csv.DictReader(fh)
            fields = set(reader.fieldnames or ())
            first = next(reader, None)
            if first is None:
                raise HarvestDataError(f"openapc {entity_type}: payload has no rows")
            missing = required - fields
            if missing:
                raise HarvestDataError(f"openapc {entity_type}: missing columns {sorted(missing)}")
            yield first
            yielded = 1
            for row in reader:
                if limit and yielded >= limit:
                    break
                yield row
                yielded += 1

    # In-memory caches: the TA file alone holds tens of thousands of ISSNs.
    # Strict (issn_map only) per coordinator: never key on a passthrough ISSN.
    resolved: dict[str | None, str | None] = {}

    async def resolve(issn: str | None) -> str | None:
        if issn not in resolved:
            resolved[issn] = await lookup_issn_l(session, issn)
        return resolved[issn]

    # 2. contracts.csv -> group_id -> contract_name (live-verified columns).
    contract_rows = parse_csv_rows(paths["contracts"].read_bytes())
    require_headers(contract_rows, _REQUIRED_HEADERS["contracts"], "openapc contracts")
    stats["contracts_rows"] = len(contract_rows)
    contracts_map = {
        gid: name
        for r in contract_rows
        if (gid := _clean(r.get("group_id"))) and (name := _clean(r.get("contract_name")))
    }
    logger.info(
        "contracts.csv: %d rows, %d with group_id+contract_name",
        len(contract_rows),
        len(contracts_map),
    )

    # 3. Journal aggregates over apc_de + TA (full replace, streamed from disk).
    aggregates, agg_counters = await build_aggregates(
        itertools.chain(iter_rows("apc"), iter_rows("ta")), resolve
    )
    stats.update({f"aggregate_{k}": v for k, v in agg_counters.items()})
    stats["aggregate_rows"] = len(aggregates)
    await session.execute(delete(JournalApcAggregate).where(JournalApcAggregate.source == SOURCE))
    if aggregates:
        await session.execute(insert(JournalApcAggregate), aggregates)
    # One venue-fusion payload per journal: the newest period with paid
    # articles, as one release-CSV row shaped for bibliocanon's openapc
    # adapter (only the fields it reads). The price fields are the only
    # facts it carries, and only a positive euro claims an APC.
    newest_paid: dict[str, dict[str, Any]] = {}
    for aggregate in aggregates:
        if (aggregate["paid_count"] or 0) <= 0:
            continue
        current = newest_paid.get(aggregate["issn_l"])
        if current is None or aggregate["period"] > current["period"]:
            newest_paid[aggregate["issn_l"]] = aggregate
    assert ingest.run_id is not None  # start_run() ran in run_harvest
    stats["fusion_payloads"] = await store_versions(
        session,
        source=SOURCE,
        entity_type="journal",
        harvest_run_id=ingest.run_id,
        records=[
            (
                aggregate["issn_l"],
                {
                    "issn_l": aggregate["issn_l"],
                    "period": aggregate["period"],
                    "euro": aggregate["euro_mean"],
                },
            )
            for aggregate in newest_paid.values()
        ],
    )
    await ingest.commit()

    # 4. Per-article evidence for the home institution (full replace).
    home = await ensure_home_institution(session)
    inst_name = home.name
    evidence, filled = await build_evidence(
        list(iter_rows("ta")), inst_name, resolve, contracts_map
    )
    stats["twente_rows"] = len(evidence)
    stats["contracts_agreement_fills"] = filled
    stats["evidence_unresolved_issn"] = sum(1 for e in evidence if e["fields"]["issn_l"] is None)
    for i, item in enumerate(evidence):
        item["source_pk"] = item["source_pk"] or str(i)
        await ingest.ingest_record(item["source_pk"], item["payload"])
    await ingest.commit()  # source_records need ids before apc_evidence can link them
    # Latest source_record per evidence pk. Unchanged rows are ingest
    # duplicates (no row for THIS run), so the lookup cannot be scoped to
    # the current run or a second run would NULL every provenance link.
    record_ids = dict(
        (
            await session.execute(
                select(SourceRecord.source_pk, SourceRecord.id)
                .ext(distinct_on(SourceRecord.source_pk))
                .where(
                    SourceRecord.source == SOURCE,
                    SourceRecord.entity_type == "apc_row",
                    SourceRecord.source_pk.in_([i["source_pk"] for i in evidence]),
                )
                .order_by(SourceRecord.source_pk, SourceRecord.harvested_at.desc())
            )
        ).all()
    )
    await session.execute(delete(ApcEvidence).where(ApcEvidence.source == SOURCE))
    if evidence:
        await session.execute(
            insert(ApcEvidence),
            [
                {
                    **item["fields"],
                    "institution_id": home.id,
                    "source": SOURCE,
                    "source_record_id": record_ids.get(item["source_pk"]),
                }
                for item in evidence
            ],
        )
    stats["evidence_rows"] = len(evidence)
    await ingest.commit()
    return stats


async def main(session: AsyncSession, limit: int | None = None) -> dict[str, Any]:
    """Land OpenAPC CSVs, rebuild journal aggregates + home-institution evidence.

    --limit caps rows parsed per normalized file (smoke runs).
    """
    stats = await run_harvest(
        SOURCE,
        "apc_row",
        "all",
        {"release": RELEASE_PIN, "limit": limit},
        lambda ingest: _body(ingest, limit),
        session,
    )
    await refresh_apcs(session)
    await session.commit()
    for key in sorted(stats):
        print(f"{key}: {stats[key]}")
    return stats
