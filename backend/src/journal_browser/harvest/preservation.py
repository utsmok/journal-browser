"""Per-journal archive holdings: Portico + DOAJ persistence + Crossref.

Three free sources say who preserves a journal's content, and none covers
the others (Laakso et al. 2021, https://doi.org/10.1002/asi.24460, is why
"no known archive" is worth stating at all). :func:`harvest_preservation`
rebuilds ``journal_archives`` wholesale, one row per (issn_l, archive,
source):

1. Portico: the e-journals.xlsx holdings download (websources/portico);
   every Print/e-ISSN resolved through the harvested issn_map, content-set
   rows for one journal merged (preserved beats queued, widest year span).
2. DOAJ: journals.doaj_persistence as stored by harvest/doaj.py, split
   into archive names ("British Library; Koninklijke Bibliotheek" is two).
3. Crossref: the ``archive`` names publishers deposit with their works
   (source_records, source='crossref', entity_type='work'), aggregated per
   journal in one SQL pass with the issued-year span of the naming works.
   The Crossref REST API does not expose this field; it is read from the
   stored enrichment payloads.

Rerun freely: the rebuild deletes and rewrites the rows of the sources it
processed, so a run without Portico leaves the landed Portico rows alone.
"""

import logging
from pathlib import Path
from typing import Any
from uuid import uuid4

from sqlalchemy import delete, func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from websources.portico import PorticoRow, parse_holdings, year_span

from ..config import get_settings
from ..ingest import IngestSession
from ..models import ARCHIVE_SOURCES, IssnMap, Journal, JournalArchive
from .common import (
    HarvestDataError,
    _download_client,
    download_with_retry,
    run_harvest,
    store_raw_file,
)

logger = logging.getLogger(__name__)

SOURCE = "preservation"
#: raw_files / source_records entity label for the landed workbook.
ENTITY = "journal_archive"
PORTICO_URL = "https://api.portico.org/holdings/e-journals.xlsx"
#: Human-facing Portico title search; the per-row source link.
PORTICO_PAGE_URL = "https://portico.org/coverage/titles"
#: Where Crossref documents the deposited archive_locations element.
CROSSREF_DOC_URL = "https://support.crossref.org/hc/en-us/articles/360020084732-Archive-locations"
#: Rows per INSERT batch.
BATCH = 1_000

#: DOAJ persistence values that name a known service, mapped to the
#: display spelling the other sources use. Anything else (national
#: libraries, "e-library") is kept verbatim: it is still the archive name.
_DOAJ_ARCHIVE_NAMES = {
    "clockss": "CLOCKSS",
    "lockss": "LOCKSS",
    "portico": "Portico",
    "pkp": "PKP PN",
    "pkp pn": "PKP PN",
    "pmc": "PMC",
    "pubmed central": "PMC",
    "internet archive": "Internet Archive",
}

#: One SQL pass over the stored Crossref work payloads: distinct
#: (work, issn_l) after issn_map resolution, then the deposited archive
#: names with the works' issued-year span. Filtered on source + entity_type
#: so it rides ix_source_records_lookup.
_CROSSREF_ARCHIVES_SQL = text(
    """
    WITH latest_cr AS (
        SELECT DISTINCT ON (sr.source_pk) sr.id, sr.payload
        FROM source_records sr
        WHERE sr.source = 'crossref' AND sr.entity_type = 'work'
        ORDER BY sr.source_pk, sr.harvested_at DESC, sr.id DESC
    ),
    work_issn AS (
        SELECT DISTINCT sr.id, im.issn_l
        FROM latest_cr sr
        CROSS JOIN LATERAL jsonb_array_elements_text(sr.payload->'issn') AS i(value)
        JOIN issn_map im ON im.issn = i.value
        WHERE jsonb_typeof(sr.payload->'issn') = 'array'
          AND jsonb_typeof(sr.payload->'archive') = 'array'
    ),
    work_archive AS (
        SELECT wi.issn_l, a.value AS archive,
               (sr.payload->'issued'->'date_parts'->0->>0)::int AS year
        FROM work_issn wi
        JOIN latest_cr sr ON sr.id = wi.id
        CROSS JOIN LATERAL jsonb_array_elements_text(sr.payload->'archive') AS a(value)
        WHERE (sr.payload->'issued'->'date_parts'->0->>0) ~ '^[0-9]{4}'
    )
    SELECT issn_l, archive, count(*)::int AS works,
           min(year)::int AS first_year, max(year)::int AS last_year
    FROM work_archive
    GROUP BY issn_l, archive
    """
)


def normalize_doaj_persistence(values: list[Any] | None) -> list[str]:
    """The stored DOAJ persistence list as archive names: ';'-joined cells
    split (DOAJ packs several national libraries into one cell), known
    services mapped to their display name, the rest kept verbatim."""
    names: list[str] = []
    for value in values or []:
        if not isinstance(value, str):
            continue
        for cell in value.split(";"):
            name = cell.strip()
            if not name:
                continue
            display = _DOAJ_ARCHIVE_NAMES.get(name.casefold(), name)
            if display not in names:
                names.append(display)
    return names


def merge_portico_rows(rows: list[PorticoRow]) -> dict[str, Any]:
    """One journal's content-set rows into one archive statement: preserved
    beats queued, and the year span is the widest seen. A single raw Years
    text is kept verbatim; merged spans become "first-last"."""
    status = next((r.status for r in rows if r.status == "preserved"), None) or next(
        (r.status for r in rows if r.status is not None), None
    )
    spans = [span for span in (year_span(r.years) for r in rows) if span]
    first = min(s[0] for s in spans) if spans else None
    last = max(s[1] for s in spans) if spans else None
    texts = {r.years for r in rows if r.years}
    years_text = texts.pop() if len(texts) == 1 else None
    if first is not None and years_text is None:
        years_text = f"{first}-{last}"
    return {
        "status": status,
        "years_text": years_text,
        "first_year": first,
        "last_year": last,
    }


def portico_entries(
    rows: list[PorticoRow], journals: set[str], issn_map: dict[str, str]
) -> list[dict[str, Any]]:
    """Parsed Portico rows as journal_archives entries: every Print/e-ISSN
    resolved through the harvested issn_map, rows of one journal merged
    into one statement (the file lists one row per content set)."""
    per_journal: dict[str, list[PorticoRow]] = {}
    for row in rows:
        print_issns = row.print_issns or ((row.print_issn,) if row.print_issn else ())
        e_issns = row.e_issns or ((row.e_issn,) if row.e_issn else ())
        matched_issn_ls: dict[str, None] = {}
        for issn in (*print_issns, *e_issns):
            issn_l = issn_map.get(issn)
            if issn_l and issn_l in journals:
                matched_issn_ls[issn_l] = None
        for issn_l in matched_issn_ls:
            per_journal.setdefault(issn_l, []).append(row)
    return [
        {
            "issn_l": issn_l,
            "archive": "Portico",
            "source": "portico",
            **merge_portico_rows(rows_),
            "source_url": PORTICO_PAGE_URL,
        }
        for issn_l, rows_ in per_journal.items()
    ]


async def _portico_entries(
    session: AsyncSession, ingest: IngestSession, journals: set[str], issn_map: dict[str, str]
) -> list[dict[str, Any]]:
    """Download + parse the Portico holdings workbook, land it, and resolve
    its rows onto journal ISSNs-L."""
    landing = Path(get_settings().landing_dir) / "downloads"
    landing.mkdir(parents=True, exist_ok=True)
    tmp = landing / f"portico-{uuid4().hex}.xlsx"
    try:
        async with _download_client(retries=3) as client:
            await download_with_retry(
                lambda: client.download(PORTICO_URL, tmp),
                tmp,
                retries=3,
                label=f"{SOURCE}/portico",
            )
        data = tmp.read_bytes()
    finally:
        tmp.unlink(missing_ok=True)
    await store_raw_file(
        session,
        "portico",
        ENTITY,
        PORTICO_URL,
        data,
        ".xlsx",
        source_pk=PORTICO_URL,
        harvest_run_id=ingest.run_id,
    )
    rows = parse_holdings(data)
    return portico_entries(rows, journals, issn_map)


async def _doaj_entries(session: AsyncSession) -> list[dict[str, Any]]:
    """The stored DOAJ persistence lists as archive rows."""
    result = await session.execute(
        select(Journal.issn_l, Journal.doaj_persistence).where(
            Journal.doaj_persistence.is_not(None)
        )
    )
    entries = []
    for issn_l, values in result:
        for name in normalize_doaj_persistence(values):
            entries.append(
                {
                    "issn_l": issn_l,
                    "archive": name,
                    "source": "doaj",
                    "status": None,
                    "years_text": None,
                    "first_year": None,
                    "last_year": None,
                    "source_url": f"https://doaj.org/toc/{issn_l}",
                }
            )
    return entries


async def _crossref_entries(session: AsyncSession) -> list[dict[str, Any]]:
    """Aggregated Crossref work `archive` statements."""
    result = await session.execute(_CROSSREF_ARCHIVES_SQL)
    return [
        {
            "issn_l": row.issn_l,
            "archive": row.archive,
            "source": "crossref",
            "status": None,
            "years_text": None,
            "first_year": row.first_year,
            "last_year": row.last_year,
            "source_url": CROSSREF_DOC_URL,
        }
        for row in result
    ]


async def rebuild_preservation(
    session: AsyncSession,
    ingest: IngestSession,
    *,
    skip_portico: bool = False,
    portico_entries: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Rebuild journal_archives from the three sources. Rows of every
    processed source are deleted first, so the table mirrors what the
    sources currently say; a --skip-portico run leaves the Portico rows
    from the last full run in place. Tests pass ``portico_entries`` so the
    rebuild never downloads; live runs pass neither flag."""
    journals = set(await session.scalars(select(Journal.issn_l)))
    issn_map = {
        row.issn: row.issn_l for row in await session.execute(select(IssnMap.issn, IssnMap.issn_l))
    }

    entries: list[dict[str, Any]] = []
    stats: dict[str, Any] = {"journals": len(journals)}
    sources = list(ARCHIVE_SOURCES)
    if skip_portico:
        sources.remove("portico")
    elif portico_entries is not None:
        stats["portico_rows"] = len(portico_entries)
        entries.extend(portico_entries)
    else:
        portico = await _portico_entries(session, ingest, journals, issn_map)
        stats["portico_rows"] = len(portico)
        entries.extend(portico)
    doaj = await _doaj_entries(session)
    stats["doaj_rows"] = len(doaj)
    entries.extend(doaj)
    crossref = await _crossref_entries(session)
    stats["crossref_rows"] = len(crossref)
    entries.extend(crossref)

    await session.execute(delete(JournalArchive).where(JournalArchive.source.in_(sources)))
    written = 0
    for start in range(0, len(entries), BATCH):
        chunk = entries[start : start + BATCH]
        stmt = pg_insert(JournalArchive).values(chunk)
        await session.execute(
            stmt.on_conflict_do_update(
                index_elements=["issn_l", "archive", "source"],
                set_={
                    "status": stmt.excluded.status,
                    "years_text": stmt.excluded.years_text,
                    "first_year": stmt.excluded.first_year,
                    "last_year": stmt.excluded.last_year,
                    "source_url": stmt.excluded.source_url,
                    "updated_at": func.now(),
                },
            )
        )
        written += len(chunk)
    stats["rows"] = written
    stats["journals_with_archive"] = len({e["issn_l"] for e in entries})
    return stats


async def harvest_preservation(
    session: AsyncSession, *, skip_portico: bool = False
) -> dict[str, Any]:
    """The run-wrapped rebuild; fails by naming the step that broke
    (download, parse, or SQL)."""

    async def body(ingest: IngestSession) -> dict[str, Any]:  # type: ignore[no-untyped-def]
        try:
            return await rebuild_preservation(session, ingest, skip_portico=skip_portico)
        except HarvestDataError:
            raise
        except Exception as exc:
            raise HarvestDataError(f"preservation: rebuild failed ({exc})") from exc

    return await run_harvest(
        SOURCE,
        ENTITY,
        "all",
        {"skip_portico": skip_portico},
        body,
        session,
    )
