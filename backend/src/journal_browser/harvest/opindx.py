"""Opindx OJF scores harvest: Zenodo CSV -> opindx_journals.
Zenodo concept 23599869 publishes one CSV per citation year
(ojf5_scores_<year>.csv, UTF-8 with BOM, backslash-N as the null marker,
CC-BY-4.0). The run downloads the newest year's CSV, stores it in the
landing dir content-addressed, parses the identity and score columns
the discrepancy pass reads, and replaces that year's rows wholesale
(one delete + chunked inserts under one transaction). Rows keep the
dataset run and pinned OpenAlex snapshot from ojf5_manifest.json, so
later reads can tell which snapshot a disagreement came from.
"""

import csv
import io
import json
import logging
import re
from pathlib import Path
from typing import Any

from bibliofabric.zenodo import ZenodoClient
from sqlalchemy import delete, insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..ingest import IngestSession, store_raw_file
from ..models import OpindxJournal

logger = logging.getLogger(__name__)
#: The Opindx OJF5 Zenodo concept (all versions hang off it).
CONCEPT_ID = 23599869
MANIFEST_KEY = "ojf5_manifest.json"
#: Rows per INSERT chunk (asyncpg caps statements at 32,767 binds; 14
#: columns -> 2,000 rows per statement is safe).
INSERT_CHUNK = 2_000
#: The columns kept, with their types. Everything else in the CSV stays
#: in the landing file only.
_COLUMNS: dict[str, str] = {
    "openalex_id": "text",
    "title": "text",
    "publisher": "text",
    "issns": "text",
    "is_open_access": "bool",
    "score_year": "int",
    "norwegian_level": "text",
    "canonical_journal_key": "text",
    "issn_l": "text",
    "in_n": "bool",
    "ojf_raw": "float",
    "ojf_filtered": "float",
    "ojf_status_filtered": "text",
    "maturity_status": "text",
}
_BOOL = {"true": True, "false": False}


def _value(raw: str | None, kind: str) -> Any:
    """One CSV cell typed; '\\N', '' and bare 'nan'/'null' mean NULL."""
    if raw is None:
        return None
    text = raw.strip()
    if not text or text in ("\\N", "nan", "NaN", "null", "NULL"):
        return None
    if kind == "text":
        return text
    if kind == "int":
        return int(float(text))
    if kind == "float":
        return float(text)
    value = _BOOL.get(text.lower())
    if value is None:
        raise ValueError(f"not a bool: {text!r}")
    return value


def parse_row(row: dict[str, str], run: str, snapshot: str) -> dict[str, Any] | None:
    """One CSV row as an opindx_journals values dict; None when the row
    carries no canonical identity (a compatibility row)."""
    key = _value(row.get("canonical_journal_key"), "text")
    if not key:
        return None
    values: dict[str, Any] = {
        "canonical_journal_key": key,
        "dataset_run": run,
        "openalex_snapshot": snapshot or None,
    }
    for column, kind in _COLUMNS.items():
        values[column] = _value(row.get(column), kind)
    return values


async def harvest_opindx(
    session: AsyncSession,
    *,
    limit: int | None = None,
    year: int | None = None,
) -> dict[str, Any]:
    """Download the newest Opindx CSV, store it in the landing dir, and
    replace that citation year's rows. `year` pins a specific year (the
    default harvests the newest); `limit` caps the parsed rows."""
    stats: dict[str, Any] = {
        "record_id": None,
        "csv_key": None,
        "rows_parsed": 0,
        "rows_skipped": 0,
        "rows_inserted": 0,
    }
    ingest = IngestSession(session)
    await ingest.start_run("opindx", "journals", "opindx", {"concept": CONCEPT_ID})
    async with ZenodoClient() as client:
        latest = await client.records.latest(CONCEPT_ID)
        record_id = latest.id
        stats["record_id"] = str(record_id)
        run = "unknown-run"
        snapshot = ""
        if latest.metadata is not None:
            version = (latest.metadata.version or "").strip()
            if version:
                run = f"data-{version}"
        files = latest.files or []
        years: dict[int, str] = {}
        for f in files:
            if f.key is not None and (m := re.fullmatch(r"ojf5_scores_(\d{4})\.csv", f.key)):
                years[int(m.group(1))] = f.key
        if not years:
            await ingest.finish_run("failed", dict(stats))
            raise RuntimeError(f"opindx: no ojf5_scores_<year>.csv in record {record_id}")
        if year is not None:
            if year not in years:
                await ingest.finish_run("failed", dict(stats))
                raise RuntimeError(f"opindx: no ojf5_scores_{year}.csv in record {record_id}")
            score_year = year
        else:
            score_year = max(years)
        key = years[score_year]
        stats["csv_key"] = key
        url = f"https://zenodo.org/records/{record_id}/files/{key}"
        download_to = Path(get_settings().landing_dir) / "opindx" / "journals" / key
        download_to.parent.mkdir(parents=True, exist_ok=True)
        await client.records.download_file(record_id, key, download_to)
        if any(f.key == MANIFEST_KEY for f in files):
            manifest_to = download_to.parent / MANIFEST_KEY
            await client.records.download_file(record_id, MANIFEST_KEY, manifest_to)
            manifest = json.loads(manifest_to.read_text(encoding="utf-8"))
            run = manifest.get("run") or run
            snapshot = manifest.get("openalex_snapshot") or ""
        data = download_to.read_bytes()
        landing_path, _, _ = await store_raw_file(
            session,
            "opindx",
            "journals",
            url,
            data,
            ".csv",
            source_pk=str(record_id),
            harvest_run_id=ingest.run_id,
        )
        logger.info("opindx: stored %s (%d bytes) at %s", key, len(data), landing_path)
        reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig")))
        rows: list[dict[str, Any]] = []
        for row in reader:
            values = parse_row(row, run, snapshot)
            if values is None:
                stats["rows_skipped"] += 1
                continue
            values["score_year"] = score_year
            rows.append(values)
            if limit is not None and len(rows) >= limit:
                break
    stats["rows_parsed"] = len(rows)
    # One year is self-contained: replace it wholesale.
    await session.execute(delete(OpindxJournal).where(OpindxJournal.score_year == score_year))
    for at in range(0, len(rows), INSERT_CHUNK):
        await session.execute(insert(OpindxJournal), rows[at : at + INSERT_CHUNK])
    stats["rows_inserted"] = len(rows)
    logger.info("opindx: %s", stats)
    final = await ingest.finish_run("completed", dict(stats))
    await session.commit()
    return final
