"""JCT (cOAlition S Journal Checker Tool) public dump harvest.

The dump is a two-level structure: an index sheet of current transformative
agreements (one row per agreement and relationship group, with a
per-agreement published-CSV URL) and one CSV per agreement whose rows are a
journals x institutions cross product. Both are read through
bibliofabric.jct (the index rows and sheet rows come back as validated
models with verbatim cell values; the landing copy stores the exact
response bytes). Everything is collected verbatim (landing copy +
source_records) before any normalization; publisher names are placeholder
codes until reconcile.

The index lists one row per relationship group, so an ESAC ID can appear
on several rows with a different Data URL per row (38 of 547 agreements on
the 2026-12-09 index). parse_index keeps the stored result stable: the
first row that carries both an ESAC ID and a Data URL wins, so exactly one
sheet per agreement is fetched and one Deal row is stored per agreement.

openaccess.nl is the primary source for the Dutch deals. A journal list is
stored only when it is the agreement's own (deal_publishers judges it by
the publisher its journals resolve to), and JCT never overwrites the
publisher, status or period of a deal row that openaccess.nl owns.
"""

import hashlib
import json
import logging
import re
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

from bibliofabric.jct import JCT_INDEX_URL as INDEX_URL
from bibliofabric.jct import (
    AgreementIndexEntry,
    AgreementSheetRow,
    JctClient,
    JctSettings,
    iter_index_rows,
    iter_sheet_rows,
)
from sqlalchemy import case, func, select, text
from sqlalchemy import delete as sa_delete
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..ingest import IngestSession, apply_overrides, store_raw_file
from ..models import (
    Deal,
    DealInstitution,
    DealJournal,
    Institution,
    ManualOverride,
    Publisher,
    SourceRecord,
)
from .common import (
    download_with_retry,
    normalize_issn,
    require_headers,
    run_harvest,
)
from .deal_publishers import (
    SHEET_REJECTED_KEY,
    SheetPublishers,
    family_of,
    flag,
    flag_owned,
    issn_publisher_counts,
    judge,
    list_flag_dismissed,
    load_sheet_publishers,
    rejected_sheet,
    withheld,
)

logger = logging.getLogger(__name__)

# e.g. kar2026caul -> ("kar", 2026, "caul"); letters/year optional.
_ESAC_RE = re.compile(r"^([A-Za-z]*)(\d{4})?(.*)$")

# Deal fields this source owns; ManualOverride rows win over re-ingestion.
_DEAL_FIELDS = [
    "publisher_id",
    "consortium",
    "status",
    "start_year",
    "end_year",
    "corresponding_authors_only",
    "jct_data_url",
    "last_reviewed",
    "provenance",
]


def split_esac_id(esac_id: str) -> tuple[str | None, int | None, str | None]:
    """ESAC ID -> (publisher code, start year, consortium) or Nones."""
    m = _ESAC_RE.match(esac_id.strip())
    assert m is not None  # every group is optional, so the pattern always matches
    code, year, suffix = m.group(1), m.group(2), m.group(3).strip()
    return (code.lower() or None, int(year) if year else None, suffix or None)


def parse_index(rows: list[AgreementIndexEntry]) -> list[dict[str, Any]]:
    """Index entries -> agreement dicts, one per agreement (per ESAC ID).

    The index lists one row per relationship group, so an ESAC ID repeats
    with a Data URL per group, and a few rows have no Data URL at all (a
    sheet cOAlition S does not publish). The kept row for an agreement is
    the first row in index order that carries both a non-empty ESAC ID and
    a non-empty Data URL: rows missing either are dropped first, so a
    sheet-less row never claims its ESAC ID and cannot hide a later row
    that does carry one. Every later row of a kept ESAC ID is ignored.
    This is the rule the pre-bibliofabric reader applied to the CSV dicts,
    reproduced so the stored Deals stay identical (the 2026-12-09 index:
    605 rows, 547 ESAC IDs, 546 stored agreements — the iop2026tubitak row
    is the only one without a Data URL and has no other row).
    """
    agreements = []
    seen: set[str] = set()
    for row in rows:
        esac_id = row.esac_id.strip()
        data_url = row.data_url.strip()
        if not esac_id or not data_url or esac_id in seen:
            continue
        seen.add(esac_id)
        agreements.append(
            {
                "esac_id": esac_id,
                "end_date": row.end_date.strip(),
                "ca_only": row.ca_only.strip().lower(),
                "data_url": data_url,
                "last_reviewed": row.last_reviewed.strip(),
                "raw": row.model_dump(by_alias=True),
            }
        )
    return agreements


def row_issn(row: dict[str, str]) -> str | None:
    """Online ISSN preferred over print; None when neither is ISSN-shaped."""
    return normalize_issn(row.get("ISSN (Online)")) or normalize_issn(row.get("ISSN (Print)"))


#: A sheet whose index row is unchanged is re-fetched after this many days
#: anyway. The index row is the source's change signal (Data URL, End Date,
#: C/A flag, Last Reviewed), so an unchanged row should mean an unchanged
#: sheet; the TTL bounds how long a sheet edited without an index bump can
#: stay hidden.
SHEET_REFETCH_DAYS = 90


def _index_fingerprint(agreement: dict[str, Any]) -> str:
    """sha256 over the kept index row's content fields. Equal fingerprints
    mean cOAlition S republished the same index entry, its signal that the
    agreement (and with it the sheet) is unchanged."""
    fields = {
        key: agreement[key]
        for key in ("esac_id", "end_date", "ca_only", "data_url", "last_reviewed")
    }
    return hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()


async def _stored_fingerprints(session: AsyncSession) -> dict[str, tuple[str | None, Any]]:
    """Newest stored jct/agreement payload per ESAC ID as (index
    fingerprint, harvested_at); pre-gate records carry no fingerprint."""
    rows = await session.execute(
        select(SourceRecord.source_pk, SourceRecord.payload, SourceRecord.harvested_at)
        .ext(distinct_on(SourceRecord.source_pk))
        .where(SourceRecord.source == "jct", SourceRecord.entity_type == "deal")
        .order_by(SourceRecord.source_pk, SourceRecord.harvested_at.desc(), SourceRecord.id.desc())
    )
    return {pk: ((payload or {}).get("index_fingerprint"), at) for pk, payload, at in rows.all()}


#: Columns an agreement sheet must carry.
AGREEMENT_COLUMNS = {
    "Journal Name",
    "ISSN (Print)",
    "ISSN (Online)",
    "ROR ID",
    "Institution Name",
    "Institution First Seen",
    "Institution Last Seen",
    "Journal First Seen",
    "Journal Last Seen",
}

# e.g. "Journal Name.0" -> ("Journal Name", "0"): a pandas-style suffix that
# an export with a duplicated header column adds to the copy.
_SUFFIXED_HEADER_RE = re.compile(r"(.+)\.(\d+)$")


def _normalise_suffixed_headers(rows: list[dict[str, str]], required: set[str]) -> None:
    """Fill in `<Required>.<digits>` row keys as the base required column.

    Agreement sheets exported from a source with a duplicated header column
    carry pandas-style suffixes (asme2025delft ships "Journal Name.0" where
    "Journal Name" is expected). When the plain name is absent, the suffixed
    value stands in for it; an exact key always wins.
    """
    for row in rows:
        for key, value in list(row.items()):
            match = _SUFFIXED_HEADER_RE.fullmatch(key)
            if match and match.group(1) in required and match.group(1) not in row:
                row[match.group(1)] = value


def parse_agreement(
    rows: list[dict[str, str]],
) -> tuple[list[dict[str, str]], list[dict[str, str]], int]:
    """Cross-product rows -> (unique journal rows, unique institution rows, skipped).

    Journal rows are unique by (name, print, online); rows where neither ISSN
    normalizes are skipped and counted once per unique journal. Institution
    rows are unique by ROR; rows without a ROR are ignored.
    Rows are returned verbatim.
    """
    _normalise_suffixed_headers(rows, AGREEMENT_COLUMNS)
    require_headers(rows, AGREEMENT_COLUMNS, "jct agreement")
    journals: list[dict[str, str]] = []
    institutions: list[dict[str, str]] = []
    seen_journals: set[tuple[str, str, str]] = set()
    seen_rors: set[str] = set()
    skipped_no_issn = 0
    for row in rows:
        journal_key = (
            (row.get("Journal Name") or "").strip(),
            (row.get("ISSN (Print)") or "").strip(),
            (row.get("ISSN (Online)") or "").strip(),
        )
        if journal_key not in seen_journals:
            seen_journals.add(journal_key)
            if row_issn(row) is None:
                skipped_no_issn += 1
            else:
                journals.append(row)
        ror = (row.get("ROR ID") or "").strip()
        if ror and ror not in seen_rors:
            seen_rors.add(ror)
            institutions.append(row)
    return journals, institutions, skipped_no_issn


def _parse_year(value: str) -> int | None:
    return int(value[:4]) if len(value) >= 4 and value[:4].isdigit() else None


def _parse_date(value: str) -> date | None:
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        return None


def _clean(value: str | None) -> str | None:
    return (value or "").strip() or None


def _download_failure(esac_id: str, url: str, exc: Exception) -> dict[str, Any]:
    """Stats record for a sheet download that exhausted its retries."""
    response = getattr(exc, "response", None)
    return {
        "esac_id": esac_id,
        "url": url,
        "status": getattr(response, "status_code", None),
        "body_snippet": (getattr(response, "text", None) or str(exc))[:200],
    }


async def _upsert_publisher(session: AsyncSession, code: str) -> int:
    """Placeholder publisher row per ESAC code; reconcile assigns real names."""
    name = code.upper()
    result = await session.execute(
        pg_insert(Publisher)
        .values(name=name)
        .on_conflict_do_nothing(index_elements=["name"])
        .returning(Publisher.id)
    )
    publisher_id = result.scalar()
    if publisher_id is None:
        publisher_id = await session.scalar(select(Publisher.id).where(Publisher.name == name))
    assert publisher_id is not None
    return publisher_id


# Bounded multi-row batch sizes kept well below PostgreSQL/asyncpg's 32,767
# bind-parameter limit (6 cols * 1,500 = 9,000 params for deal_journals).
_UPSERT_CHUNK = 1_500
_LOOKUP_CHUNK = 5_000


async def _upsert_institutions(
    session: AsyncSession,
    ror_names: dict[str, str],
    cache: dict[str, int] | None = None,
) -> dict[str, int]:
    """Resolve `ror -> institution_id` in bulk, inserting missing RORs.

    Existing rows matched by ROR are left alone so reconciled names and
    configuration survive re-ingestion. `institutions.name` is unique across
    different RORs (e.g. two 'Open University's), so any name colliding with
    an existing row or an earlier institution in the same batch gets the ROR
    id as a suffix.
    """
    if not ror_names:
        return {}

    resolved: dict[str, int] = {}
    if cache is not None:
        for ror in ror_names:
            if ror in cache:
                resolved[ror] = cache[ror]

    missing_rors = [ror for ror in ror_names if ror not in resolved]
    if not missing_rors:
        return resolved

    for at in range(0, len(missing_rors), _LOOKUP_CHUNK):
        chunk = missing_rors[at : at + _LOOKUP_CHUNK]
        rows = (
            await session.execute(
                select(Institution.ror, Institution.id).where(Institution.ror.in_(chunk))
            )
        ).all()
        for ror, inst_id in rows:
            if ror is not None:
                resolved[ror] = inst_id

    to_insert = [(ror, ror_names[ror]) for ror in missing_rors if ror not in resolved]
    if to_insert:
        taken_names: set[str] = set()
        candidate_names = list({name for _, name in to_insert})
        for at in range(0, len(candidate_names), _LOOKUP_CHUNK):
            chunk = candidate_names[at : at + _LOOKUP_CHUNK]
            taken_names.update(
                (
                    await session.scalars(
                        select(Institution.name).where(Institution.name.in_(chunk))
                    )
                ).all()
            )

        insert_rows: list[dict[str, str]] = []
        for ror, name in to_insert:
            final_name = f"{name} [{ror.rsplit('/', 1)[-1]}]" if name in taken_names else name
            taken_names.add(final_name)
            insert_rows.append({"name": final_name, "ror": ror})

        for at in range(0, len(insert_rows), _UPSERT_CHUNK):
            chunk = insert_rows[at : at + _UPSERT_CHUNK]
            rows = (
                await session.execute(
                    pg_insert(Institution)
                    .values(chunk)
                    .on_conflict_do_nothing(index_elements=["ror"])
                    .returning(Institution.ror, Institution.id)
                )
            ).all()
            for ror, inst_id in rows:
                if ror is not None:
                    resolved[ror] = inst_id

        still_missing = [ror for ror, _ in to_insert if ror not in resolved]
        if still_missing:
            for at in range(0, len(still_missing), _LOOKUP_CHUNK):
                chunk = still_missing[at : at + _LOOKUP_CHUNK]
                rows = (
                    await session.execute(
                        select(Institution.ror, Institution.id).where(Institution.ror.in_(chunk))
                    )
                ).all()
                for ror, inst_id in rows:
                    if ror is not None:
                        resolved[ror] = inst_id

    assert len(resolved) == len(ror_names)
    if cache is not None:
        cache.update(resolved)
    return resolved


async def _store_agreement(
    session: AsyncSession,
    agreement: dict[str, Any],
    journals: list[dict[str, str]],
    institutions: list[dict[str, str]],
    fetched_at: str,
    sheets: SheetPublishers | None = None,
    institution_cache: dict[str, int] | None = None,
) -> str | None:
    """Upsert the agreement row and its sheet. Returns the reason when the
    sheet belongs to another publisher and was withheld.

    A withheld sheet leaves no journal list on the deal: rows an earlier
    ingest stored from it go too. Excluded rows stay (an admin's removals
    are tombstones the next upsert must not resurrect). The participant list
    is stored either way: participation is a fact of the agreement, not of
    its journal list.
    """
    code, start_year, consortium = split_esac_id(agreement["esac_id"])
    # Refresh this source's provenance entries; entries from other sources
    # (owner curation docs, openaccess.nl merges) are history and stay.
    existing = await session.scalar(select(Deal).where(Deal.esac_id == agreement["esac_id"]))
    prior = [
        entry
        for entry in ((existing.provenance or []) if existing is not None else [])
        if not (isinstance(entry, dict) and entry.get("source") == "jct")
    ]
    if sheets is None:
        sheets = await load_sheet_publishers(session)
    sheet_entry: dict[str, Any] = {
        "source": "jct",
        "url": agreement["data_url"],
        "fetched_at": fetched_at,
    }
    deal_family = (sheets.families.get(existing.id) if existing is not None else None) or family_of(
        agreement["esac_id"], code.upper() if code else None
    )
    withheld_reason = withheld(
        judge(
            await issn_publisher_counts(session, [i for r in journals if (i := row_issn(r))]),
            family=deal_family,
            exclude=existing.id if existing is not None else None,
            sheets=sheets,
        ),
        rejected_sheet(existing.provenance if existing is not None else None),
    )
    if withheld_reason is not None:
        sheet_entry[SHEET_REJECTED_KEY] = withheld_reason
    values = {
        "publisher_id": await _upsert_publisher(session, code) if code else None,
        "esac_id": agreement["esac_id"],
        "consortium": consortium,
        "status": "current",  # the JCT index lists current agreements only
        "start_year": start_year,
        "end_year": _parse_year(agreement["end_date"]),
        "corresponding_authors_only": agreement["ca_only"] == "yes",
        "jct_data_url": None if withheld_reason is not None else agreement["data_url"],
        "last_reviewed": _parse_date(agreement["last_reviewed"]),
        "provenance": [
            *prior,
            {"source": "jct", "url": INDEX_URL, "fetched_at": fetched_at},
            sheet_entry,
        ],
    }
    stmt = pg_insert(Deal).values(**values)
    has_page = Deal.openaccess_nl_url.is_not(None)
    deal_id = (
        await session.execute(
            stmt.on_conflict_do_update(
                index_elements=["esac_id"],
                set_={
                    **values,
                    # openaccess.nl is the primary source. JCT's publisher
                    # is a placeholder code, so it never replaces one another
                    # source set; on a row with an openaccess.nl page that
                    # source also owns the status and the period.
                    "publisher_id": Deal.publisher_id,
                    "status": case((has_page, Deal.status), else_=stmt.excluded.status),
                    "start_year": case((has_page, Deal.start_year), else_=stmt.excluded.start_year),
                    "end_year": case((has_page, Deal.end_year), else_=stmt.excluded.end_year),
                    "updated_at": func.now(),
                },
            ).returning(Deal.id)
        )
    ).scalar_one()
    deal = await session.get(Deal, deal_id)
    assert deal is not None
    await session.refresh(deal)  # the upsert ran in SQL; the loaded row is stale
    await apply_overrides(session, "deals", str(deal_id), deal, _DEAL_FIELDS)

    if withheld_reason is not None:
        await session.execute(
            sa_delete(DealJournal).where(
                DealJournal.deal_id == deal_id,
                DealJournal.source == "jct",
                DealJournal.institution_id.is_(None),
                DealJournal.excluded.is_not(True),
            )
        )
        owned = await flag_owned(session, [deal_id])
        if deal_id not in owned and not list_flag_dismissed(deal, withheld_reason):
            flag(deal, withheld_reason)
    else:
        # Deduplicate by normalized ISSN, keeping the last row's metadata to
        # match sequential per-row ON CONFLICT behavior and avoid PostgreSQL
        # cardinality violations within a multi-row INSERT.
        deduped_journals: dict[str, dict[str, Any]] = {}
        for row in journals:
            issn = row_issn(row)
            if issn is None:  # pragma: no cover - parse_agreement already filtered
                continue
            # issn_l stays NULL; a later issn_map sweep resolves it.
            deduped_journals[issn] = {
                "deal_id": deal_id,
                "issn": issn,
                "journal_name": _clean(row.get("Journal Name")),
                "first_seen": _clean(row.get("Journal First Seen")),
                "last_seen": _clean(row.get("Journal Last Seen")),
                "source": "jct",
            }
        journal_rows = list(deduped_journals.values())
        for at in range(0, len(journal_rows), _UPSERT_CHUNK):
            chunk = journal_rows[at : at + _UPSERT_CHUNK]
            journal_stmt = pg_insert(DealJournal).values(chunk)
            await session.execute(
                journal_stmt.on_conflict_do_update(
                    index_elements=["deal_id", "issn"],
                    index_where=text("institution_id IS NULL"),
                    set_={
                        "journal_name": journal_stmt.excluded.journal_name,
                        "first_seen": journal_stmt.excluded.first_seen,
                        "last_seen": journal_stmt.excluded.last_seen,
                    },
                )
            )

    ror_names: dict[str, str] = {}
    ror_dates: dict[str, tuple[str | None, str | None]] = {}
    for row in institutions:
        ror = row.get("ROR ID", "").strip()
        if not ror:
            continue
        ror_names.setdefault(ror, _clean(row.get("Institution Name")) or ror)
        ror_dates[ror] = (
            _clean(row.get("Institution First Seen")),
            _clean(row.get("Institution Last Seen")),
        )

    if ror_names:
        ror_to_id = await _upsert_institutions(session, ror_names, cache=institution_cache)
        # An admin removal is recorded as an override tombstone; load all for
        # this agreement in one query and skip them before upserting.
        removed_keys = set(
            (
                await session.scalars(
                    select(ManualOverride.row_key).where(
                        ManualOverride.table_name == "deal_institutions",
                        ManualOverride.field == "removed",
                        ManualOverride.row_key.like(f"{deal_id}:%"),
                    )
                )
            ).all()
        )
        deduped_links: dict[int, dict[str, Any]] = {}
        for ror, (first_seen, last_seen) in ror_dates.items():
            institution_id = ror_to_id[ror]
            if f"{deal_id}:{institution_id}" in removed_keys:
                continue
            deduped_links[institution_id] = {
                "deal_id": deal_id,
                "institution_id": institution_id,
                "first_seen": first_seen,
                "last_seen": last_seen,
            }
        link_rows = list(deduped_links.values())
        for at in range(0, len(link_rows), _UPSERT_CHUNK):
            chunk = link_rows[at : at + _UPSERT_CHUNK]
            link_stmt = pg_insert(DealInstitution).values(chunk)
            await session.execute(
                link_stmt.on_conflict_do_update(
                    index_elements=["deal_id", "institution_id"],
                    set_={
                        "first_seen": link_stmt.excluded.first_seen,
                        "last_seen": link_stmt.excluded.last_seen,
                    },
                )
            )
    return withheld_reason


def _build_client() -> JctClient:
    """The run's JCT client. Tests swap this factory to inject a client
    with a mocked transport, the same seam as common._download_client."""
    return JctClient(
        # Keep the pre-client hardening for Google (120 s timeout, five
        # total attempts, 30 s retry cap) that the live runs survived.
        # Pacing stays at the JctSettings default of one request per
        # second, uniform; the old harvest paced with a jittered sleep.
        settings=JctSettings(timeout=120.0, max_retries=4, max_retry_wait=30.0),
        mailto=get_settings().contact_email or None,
    )


def _sheet_row_dicts(rows: list[AgreementSheetRow]) -> list[dict[str, str]]:
    """Validated sheet rows -> dicts keyed by the CSV column names."""
    return [row.model_dump(by_alias=True) for row in rows]


async def main(session: AsyncSession, limit: int | None = None) -> dict[str, Any]:
    """Download + store the whole JCT dump; `limit` caps agreements fetched."""

    async def body(ingest: IngestSession) -> dict[str, Any]:
        fetched_at = datetime.now(UTC).isoformat()
        async with _build_client() as client:
            # Land the index CSV (atomic file replace), then read its rows
            # from the landed bytes; one request serves both halves.
            downloads = Path(get_settings().landing_dir) / "downloads"
            downloads.mkdir(parents=True, exist_ok=True)
            tmp = downloads / f"download-{uuid4().hex}.csv"
            try:
                await download_with_retry(
                    lambda: client.agreements.download(tmp),
                    tmp,
                    retries=5,
                    label="jct/index",
                )
                index_data = tmp.read_bytes()
            finally:
                tmp.unlink(missing_ok=True)
            await store_raw_file(
                session,
                "jct",
                "index",
                INDEX_URL,
                index_data,
                ".csv",
                harvest_run_id=ingest.run_id,
            )
            agreements = parse_index(list(iter_index_rows(index_data, AgreementIndexEntry)))
            if limit is not None:
                agreements = agreements[:limit]
            # One snapshot of the stored sheets; each agreement's list is judged
            # against it.
            sheets = await load_sheet_publishers(session)
            stored = await _stored_fingerprints(session)
            institution_cache: dict[str, int] = {}
            stats: dict[str, Any] = {
                "agreements": 0,
                "agreements_skipped": 0,
                "agreements_failed": 0,
                "failed_downloads": [],
                "parse_failures": [],
                "journals": 0,
                "institutions": 0,
                "skipped_no_issn": 0,
                "sheets_withheld": [],
            }
            for agreement in agreements:
                fingerprint = _index_fingerprint(agreement)
                stored_fp, stored_at = stored.get(agreement["esac_id"], (None, None))
                if (
                    stored_fp == fingerprint
                    and stored_at is not None
                    and datetime.now(UTC) - stored_at < timedelta(days=SHEET_REFETCH_DAYS)
                ):
                    # Unchanged index row: the sheet behind it is unchanged
                    # by the source's own signal; the stored sheet and the
                    # deals already hold this content.
                    stats["agreements_skipped"] += 1
                    continue
                sheet_tmp = downloads / f"sheet-{uuid4().hex}.csv"
                try:
                    await download_with_retry(
                        lambda u=agreement["data_url"], p=sheet_tmp: client.sheets.download(u, p),
                        sheet_tmp,
                        retries=5,
                        label=f"jct/{agreement['esac_id']}",
                    )
                    sheet_bytes = sheet_tmp.read_bytes()
                except Exception as exc:
                    stats["agreements_failed"] += 1
                    stats["failed_downloads"].append(
                        _download_failure(agreement["esac_id"], agreement["data_url"], exc)
                    )
                    async with session.begin_nested():
                        await ingest.record_parse_failure(
                            {"source_pk": agreement["esac_id"], "reason": "download failed"}
                        )
                    continue
                finally:
                    sheet_tmp.unlink(missing_ok=True)
                await store_raw_file(
                    session,
                    "jct",
                    "agreement",
                    agreement["data_url"],
                    sheet_bytes,
                    ".csv",
                    source_pk=agreement["esac_id"],
                    harvest_run_id=ingest.run_id,
                )
                try:
                    rows = list(iter_sheet_rows(sheet_bytes, AgreementSheetRow))
                    journals, institutions, skipped = parse_agreement(_sheet_row_dicts(rows))
                    agreement_cache = dict(institution_cache)
                    async with session.begin_nested():
                        await ingest.ingest_record(
                            agreement["esac_id"],
                            payload={
                                "index_row": agreement["raw"],
                                "index_fingerprint": fingerprint,
                                "journals": journals,
                                "institutions": institutions,
                            },
                        )
                        withheld_reason = await _store_agreement(
                            session,
                            agreement,
                            journals,
                            institutions,
                            fetched_at,
                            sheets,
                            institution_cache=agreement_cache,
                        )
                except Exception as exc:
                    stats["agreements_failed"] += 1
                    stats["parse_failures"].append(
                        {
                            "esac_id": agreement["esac_id"],
                            "url": agreement["data_url"],
                            "error": str(exc)[:200],
                        }
                    )
                    async with session.begin_nested():
                        await ingest.record_parse_failure(
                            {"source_pk": agreement["esac_id"], "reason": "parse/store failed"}
                        )
                    continue
                stats["agreements"] += 1
                if withheld_reason is not None:
                    stats["sheets_withheld"].append(agreement["esac_id"])
                else:
                    stats["journals"] += len(journals)
                stats["institutions"] += len(institutions)
                stats["skipped_no_issn"] += skipped
                await ingest.commit()
                institution_cache.update(agreement_cache)

        default_ror = get_settings().institution_ror
        default_esac_ids = list(
            (
                await session.execute(
                    select(Deal.esac_id)
                    .join(DealInstitution, DealInstitution.deal_id == Deal.id)
                    .join(Institution, Institution.id == DealInstitution.institution_id)
                    .where(Institution.ror == default_ror)
                )
            ).scalars()
        )
        stats["default_deals"] = len(default_esac_ids)
        stats["default_esac_ids"] = default_esac_ids
        return stats

    stats = await run_harvest(
        "jct", "deal", "all", {"index_url": INDEX_URL, "limit": limit}, body, session
    )
    print(
        "jct: "
        f"agreements={stats.get('agreements')} skipped={stats.get('agreements_skipped')} "
        f"failed={stats.get('agreements_failed')} "
        f"journals={stats.get('journals')} institutions={stats.get('institutions')} "
        f"skipped_no_issn={stats.get('skipped_no_issn')} "
        f"default_deals={stats.get('default_deals')}"
    )
    print(f"jct default-institution esac_ids: {stats.get('default_esac_ids')}")
    print(f"jct sheets withheld (another publisher's): {stats.get('sheets_withheld')}")
    for failure in stats.get("failed_downloads", []):
        print(f"jct failed download: {failure}")
    return stats
