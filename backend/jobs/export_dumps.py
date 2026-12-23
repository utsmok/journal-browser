"""Periodic CC BY-SA 4.0 Parquet dumps of the public canonical tables (ECO-8).

Usage: uv run python jobs/export_dumps.py [--out DIR] [--date YYYY-MM-DD]

Writes one dated directory per run (`<landing>/dumps/<YYYY-MM-DD>/`,
default) with a Parquet file per public table (journals, the home institution's works, deals,
discrepancy stats and records), a manifest.json (row counts, sha256,
schemas, source snapshot dates), a deletions.json diff against the
previous dump, a CC-BY-SA-4.0 LICENSE, and a KBART title list (NISO RP-9-2026
column order) for the journals OJB lists. Read-only on the database; the
tables hold only the fields the public site shows, never harvest state,
embeddings, or curation workflow columns. The discrepancy records are the
rows the public discrepancy page lists: only those the last
jobs/verify_discrepancies.py run confirmed, none before its first run.

jobs/publish_dumps_zenodo.py uploads a dump to Zenodo; scripts/zenodo_dump.sh
runs verification, this export, and the upload once a month.
"""

import argparse
import asyncio
import csv
import hashlib
import json
import logging
import os
import re
import shutil
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.common import get_home_institution
from journal_browser.models import Deal, DealJournal, Journal, Publisher, Work
from journal_browser.services.discrepancy_verification import load_verification
from journal_browser.services.mapper import works as mapper_works_service
from journal_browser.services.search import WORKS_CUTOFF
from journal_browser.services.venue_discrepancies import agreement_rows

logger = logging.getLogger(__name__)

CHUNK = 2000
DUMP_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# ── Public column selections ────────────────────────────────────────────────
# Everything the public journal page shows (OpenAlex, DOAJ, Crossref, Jisc,
# JUFO/HK-dir, venue fusion). Excluded: the SCImago columns (in_scimago,
# latest_quartile; SCImago allows only non-commercial use), publisher_id,
# all harvest stamps (*_harvested_at, openalex_payload_at,
# wikidata_checked_at, harvested_at, fused_at), search_text/search_vector/
# embedding/embedding_text_hash/ingest_seq, and the openaire_meta blob.
JOURNAL_COLUMNS: tuple[str, ...] = (
    "issn_l",
    "openalex_id",
    "title",
    "publisher_name",
    "publisher_canonical",
    "type",
    "is_oa",
    "is_in_doaj",
    "homepage_url",
    "country_code",
    "issns",
    "alternate_titles",
    "topics",
    "apc_prices",
    "summary_stats",
    "counts_by_year",
    "works_count",
    "cited_by_count",
    "last_active_year",
    "works_2020_plus",
    "listed_in",
    "latest_apc_euro",
    "latest_apc_period",
    "list_price_source",
    "list_price_currency",
    "list_price_amount",
    "list_price_year",
    "list_price_euro",
    "oa_status_observed",
    "language",
    "doaj_in_doaj",
    "doaj_has_apc",
    "doaj_apc_max",
    "doaj_apc_currency",
    "doaj_homepage_url",
    "doaj_licenses",
    "doaj_persistence",
    "doaj_languages",
    "doaj_subjects",
    "doaj_oa_start",
    "doaj_boai",
    "doaj_review_process",
    "doaj_principles",
    "crossref_dois_by_year",
    "crossref_coverage",
    "jisc_in_opf",
    "jisc_oa_prohibited",
    "jisc_sherpa_id",
    "jisc_allows_sa_submitted",
    "jisc_allows_sa_accepted",
    "jisc_allows_sa_published",
    "jisc_embargo_accepted_months",
    "jisc_policy",
    "fused_has_apc",
    "fused_oa_model",
    "fused_provenance",
    "short_title",
    "jufo_id",
    "jufo_level",
    "jufo_level_year",
    "hkdir_id",
    "hkdir_level",
    "hkdir_level_year",
    "host_ror_id",
    "host_ror_types",
    "host_wikidata_class",
)

# Public work fields (the site's work cards): no institution or Pure ids,
# no harvest-run or re-check stamps, no normalized-search text.
WORK_COLUMNS: tuple[str, ...] = (
    "doi_normalized",
    "title",
    "year",
    "work_type",
    "publisher",
    "cerif_issn",
    "oa_status",
    "journal_issn_l",
)

# The national register fields (routers/deal_export.py) plus the public
# deal-page texts. Excluded: needs_curation*/curation_resolved_reason
# (curation workflow), contract_text and its stamps (third-party PDF text),
# provenance (harvest bookkeeping).
DEAL_COLUMNS: tuple[str, ...] = (
    "id",
    "esac_id",
    "consortium",
    "status",
    "start_year",
    "end_year",
    "duration_text",
    "corresponding_authors_only",
    "summary",
    "conditions_text",
    "workflow_text",
    "article_types_text",
    "cap_text",
    "cap_numbers",
    "contract_url",
    "openaccess_nl_url",
    "jct_data_url",
    "per_year_oa_counts",
    "links",
    "cap_usage",
    "last_reviewed",
    "updated_at",
)
DEAL_PUBLIC_COLUMNS = (*DEAL_COLUMNS, "publisher_name", "n_shared_journals")

_JSON_COLS = {
    "issns",
    "alternate_titles",
    "topics",
    "apc_prices",
    "summary_stats",
    "counts_by_year",
    "listed_in",
    "doaj_licenses",
    "doaj_persistence",
    "doaj_languages",
    "doaj_subjects",
    "doaj_principles",
    "crossref_dois_by_year",
    "crossref_coverage",
    "jisc_policy",
    "fused_provenance",
    "host_ror_types",
    "cap_numbers",
    "per_year_oa_counts",
    "links",
    "cap_usage",
}
_INT_COLS = {
    "works_count",
    "cited_by_count",
    "last_active_year",
    "works_2020_plus",
    "latest_apc_period",
    "list_price_year",
    "doaj_oa_start",
    "jisc_sherpa_id",
    "jisc_embargo_accepted_months",
    "jufo_level",
    "jufo_level_year",
    "hkdir_level_year",
    "id",
    "start_year",
    "end_year",
    "year",
    "n_shared_journals",
}
_FLOAT_COLS = {"latest_apc_euro", "list_price_amount", "list_price_euro", "doaj_apc_max"}
_BOOL_COLS = {
    "is_oa",
    "is_in_doaj",
    "in_scimago",
    "doaj_in_doaj",
    "doaj_has_apc",
    "doaj_boai",
    "jisc_in_opf",
    "jisc_oa_prohibited",
    "jisc_allows_sa_submitted",
    "jisc_allows_sa_accepted",
    "jisc_allows_sa_published",
    "fused_has_apc",
    "corresponding_authors_only",
}
_DATE_COLS = {"last_reviewed"}
_TS_COLS = {"updated_at"}

_PA_TYPES: dict[str, pa.DataType] = {}


def _pa_type(name: str) -> pa.DataType:
    if name not in _PA_TYPES:
        if name in _JSON_COLS:
            _PA_TYPES[name] = pa.string()
        elif name in _INT_COLS:
            _PA_TYPES[name] = pa.int64()
        elif name in _FLOAT_COLS:
            _PA_TYPES[name] = pa.float64()
        elif name in _BOOL_COLS:
            _PA_TYPES[name] = pa.bool_()
        elif name in _DATE_COLS:
            _PA_TYPES[name] = pa.date32()
        elif name in _TS_COLS:
            _PA_TYPES[name] = pa.timestamp("us", tz="UTC")
        else:
            _PA_TYPES[name] = pa.string()
    return _PA_TYPES[name]


def _cell(value: Any) -> Any:
    """One cell as Parquet wants it: JSONB as JSON text, Decimal as float."""
    if isinstance(value, dict | list | tuple):
        return json.dumps(value, ensure_ascii=False, default=str)
    if isinstance(value, Decimal):
        return float(value)
    return value


DISCREPANCY_STATS_SCHEMA = pa.schema(
    [
        ("field", pa.string()),
        ("left_source", pa.string()),
        ("right_source", pa.string()),
        ("compared", pa.int64()),
        ("agreed", pa.int64()),
        ("minor", pa.int64()),
        ("conflicted", pa.int64()),
        ("rate", pa.float64()),
    ]
)
DISCREPANCY_RECORDS_SCHEMA = pa.schema(
    [
        ("issn_l", pa.string()),
        ("title", pa.string()),
        ("openalex_id", pa.string()),
        ("field", pa.string()),
        ("level", pa.string()),
        ("chosen", pa.string()),
        ("values", pa.string()),
        ("dissent", pa.string()),
        ("verification", pa.string()),
        ("evidence", pa.string()),
    ]
)

# ── KBART (NISO RP-9-2026, Table 2 field order; ojb_issns is a permitted
#    extra field, RP-9-2026 §3.8.31) ────────────────────────────────────────
KBART_COLUMNS: tuple[str, ...] = (
    "publication_title",
    "alternate_publication_title",
    "alternate_title_type",
    "print_identifier",
    "online_identifier",
    "date_first_issue_online",
    "num_first_vol_online",
    "num_first_issue_online",
    "date_last_issue_online",
    "num_last_vol_online",
    "num_last_issue_online",
    "title_url",
    "contributor",
    "contributor_type",
    "title_id",
    "embargo_info",
    "coverage_depth",
    "notes",
    "publisher_name",
    "publication_type",
    "content_type",
    "date_monograph_published_print",
    "date_monograph_published_online",
    "monograph_volume",
    "monograph_edition",
    "duration",
    "parent_publication_title_id",
    "preceding_publication_title_id",
    "access_type",
    "ojb_issns",
)

LICENSE_TEXT = """Creative Commons Attribution-ShareAlike 4.0 International (CC BY-SA 4.0)

The data files in this dump are released under CC BY-SA 4.0. You may copy,
redistribute, and adapt the data for any purpose, including commercial
use, if you credit the Open Journal Browser NL and release what you derive
from it under the same licence.

Summary: https://creativecommons.org/licenses/by-sa/4.0/
Legal code: https://creativecommons.org/licenses/by-sa/4.0/legalcode

Credit: Open Journal Browser NL, University of Twente,
https://journalbrowser.samuelmok.cc

The dump is factual metadata harvested from public sources: OpenAlex
(CC0), DOAJ (journal metadata CC BY-SA 4.0), Crossref, Wikidata (CC0),
Jisc Open Policy Finder, the ISSN Portal, JUFO (CC BY 4.0), the national
publication-level registers, and the open deal registers. ShareAlike
follows from the DOAJ licence. SCImago data is left out, because SCImago
allows only non-commercial use. The dump carries no third-party full
texts. See manifest.json for the date of each source snapshot.
"""


def _kbart_cell(value: Any) -> str:
    if value is None:
        return ""
    return str(value).replace("\t", " ").replace("\r", " ").replace("\n", " ")


def _kbart_row(j: dict[str, Any], deal_issns: set[str | None]) -> list[str]:
    fully_oa = bool(j["is_in_doaj"]) or bool(j["is_oa"])
    access = "F" if fully_oa else ("M" if j["issn_l"] in deal_issns else "P")
    row = {
        "publication_title": j["title"],
        "alternate_publication_title": j["short_title"],
        "alternate_title_type": "abbreviated" if j["short_title"] else None,
        "title_url": j["homepage_url"] or j["doaj_homepage_url"],
        "title_id": j["issn_l"],
        "coverage_depth": "full",
        "publisher_name": j["publisher_canonical"] or j["publisher_name"],
        "publication_type": "serial",
        "content_type": "text",
        "access_type": access,
        "ojb_issns": "; ".join(i for i in (j["issns"] or []) if i),
    }
    return [_kbart_cell(row.get(col)) for col in KBART_COLUMNS]


async def _write_parquet(
    session: AsyncSession,
    stmt: Any,
    columns: tuple[str, ...],
    path: Path,
    *,
    per_row: list[dict[str, Any]] | None = None,
) -> int:
    """Stream the statement in chunks into one Parquet file; optionally
    keep every row for a second pass (KBART). Returns the row count."""
    schema = pa.schema([(name, _pa_type(name)) for name in columns])
    writer = pq.ParquetWriter(path, schema)
    result = await session.stream(stmt.execution_options(stream_results=True, max_row_buffer=CHUNK))
    total = 0
    try:
        async for partition in result.partitions(CHUNK):
            rows = [{name: _cell(row._mapping[name]) for name in columns} for row in partition]
            if per_row is not None:
                per_row.extend(rows)
            writer.write_table(pa.Table.from_pylist(rows, schema=schema))
            total += len(rows)
    finally:
        writer.close()
    return total


async def _discrepancy_parquets(session: AsyncSession, out: Path) -> tuple[int, int, str | None]:
    """The venue-fusion agreement stats and the verified per-journal
    disagreement rows, as the public discrepancy page serves them, plus
    the time of the verification run (None before its first run)."""
    rows = [
        {
            "field": a.field,
            "left_source": a.left,
            "right_source": a.right,
            "compared": a.compared,
            "agreed": a.agreed,
            "minor": a.minor,
            "conflicted": a.conflicted,
            "rate": a.rate,
        }
        for a in await agreement_rows(session)
    ]
    pq.write_table(pa.Table.from_pylist(rows, schema=DISCREPANCY_STATS_SCHEMA), out)
    verification = load_verification()
    records = [
        {
            "issn_l": row.issn_l,
            "title": row.title,
            "openalex_id": row.openalex_id,
            "field": row.field,
            "level": row.level,
            "chosen": _cell(row.chosen),
            "values": _cell(row.values),
            "dissent": _cell(row.dissent),
            "verification": row.verification.status,
            "evidence": row.verification.evidence,
        }
        for row in (verification.rows if verification else [])
        if row.verification.status in ("confirmed", "confirmed_absent")
    ]
    pq.write_table(
        pa.Table.from_pylist(records, schema=DISCREPANCY_RECORDS_SCHEMA),
        out.with_name("discrepancy_records.parquet"),
    )
    verified_at = verification.summary.generated_at.isoformat() if verification else None
    return len(rows), len(records), verified_at


#: A DOI that only the tests use. One such record reached the live store.
TEST_DOI = "10.1234/mapper-test"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _previous_dump(out_root: Path, current: str) -> Path | None:
    if not out_root.is_dir():
        return None
    dated = sorted(p for p in out_root.iterdir() if p.is_dir() and DUMP_DATE.match(p.name))
    older = [p for p in dated if p.name < current]
    return older[-1] if older else None


def _shared_journal_count() -> Any:
    return (
        select(func.count())
        .select_from(DealJournal)
        .where(
            DealJournal.deal_id == Deal.id,
            DealJournal.institution_id.is_(None),
            DealJournal.excluded.is_(False),
        )
        .correlate(Deal)
        .scalar_subquery()
    )


def _keys(path: Path, key_col: str | None) -> list[str]:
    """Primary keys of a dumped table (deals: esac_id, else id:n)."""
    if not path.exists():
        return []
    if key_col is not None:
        column = pq.read_table(path, columns=[key_col]).column(key_col)
        return [k for k in column.to_pylist() if k is not None]
    table = pq.read_table(path, columns=["esac_id", "id"])
    return [
        e or f"deal:{i}"
        for e, i in zip(
            table.column("esac_id").to_pylist(), table.column("id").to_pylist(), strict=True
        )
    ]


async def _dump(
    session: AsyncSession,
    out_root: Path,
    stage: Path,
    final: Path,
    today: str,
    generated_at: str,
) -> dict[str, Any]:
    # The published text calls these the home institution's works, and one
    # database can hold several institutions.
    home = await get_home_institution(session)
    if home is None:
        raise SystemExit("no home institution in the database")
    own_works = (Work.institution_id == home.id, Work.retired_at.is_(None))
    journals: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    counts["journals"] = await _write_parquet(
        session,
        select(*[getattr(Journal, c).label(c) for c in JOURNAL_COLUMNS])
        .where(WORKS_CUTOFF)
        .order_by(Journal.title.nulls_last()),
        JOURNAL_COLUMNS,
        stage / "journals.parquet",
        per_row=journals,
    )
    counts["works"] = await _write_parquet(
        session,
        select(*[getattr(Work, c).label(c) for c in WORK_COLUMNS])
        # Works Pure no longer lists are gone from the site too.
        .where(*own_works)
        .order_by(Work.year, Work.doi_normalized),
        WORK_COLUMNS,
        stage / "works.parquet",
    )
    deals_stmt = (
        select(
            *[getattr(Deal, c).label(c) for c in DEAL_COLUMNS],
            Publisher.name.label("publisher_name"),
            _shared_journal_count().label("n_shared_journals"),
        )
        .outerjoin(Publisher, Publisher.id == Deal.publisher_id)
        .order_by(Deal.id)
    )
    counts["deals"] = await _write_parquet(
        session, deals_stmt, DEAL_PUBLIC_COLUMNS, stage / "deals.parquet"
    )
    stats_n, records_n, verified_at = await _discrepancy_parquets(
        session, stage / "discrepancy_stats.parquet"
    )
    counts["discrepancy_stats"] = stats_n
    counts["discrepancy_records"] = records_n

    deal_issns = set(
        (
            await session.execute(
                select(DealJournal.issn_l)
                .join(Deal, Deal.id == DealJournal.deal_id)
                .where(
                    DealJournal.institution_id.is_(None),
                    DealJournal.excluded.is_(False),
                    Deal.status == "current",
                )
            )
        ).scalars()
    )
    kbart_path = stage / f"OpenJournalBrowser_NL_AllJournals_{today}.txt"
    kbart_rows = sorted(
        (_kbart_row(j, deal_issns) for j in journals),
        key=lambda r: (r[0].casefold(), r[0]),
    )
    with kbart_path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh, delimiter="\t", lineterminator="\n")
        writer.writerow(KBART_COLUMNS)
        writer.writerows(kbart_rows)

    stamps = {
        "journals": await session.scalar(select(func.max(Journal.harvested_at))),
        "works": await session.scalar(select(func.max(Work.updated_at)).where(*own_works)),
        "deals": await session.scalar(select(func.max(Deal.updated_at))),
        "discrepancy_stats": await session.scalar(select(func.max(Journal.fused_at))),
    }

    previous = _previous_dump(out_root, today)
    deletions: dict[str, Any] = {"previous_dump": previous.name if previous else None}
    for name, path, key_col in (
        ("journals", stage / "journals.parquet", "issn_l"),
        ("works", stage / "works.parquet", "doi_normalized"),
        ("deals", stage / "deals.parquet", None),
    ):
        current_keys = _keys(path, key_col)
        removed = (
            sorted(set(_keys(previous / path.name, key_col)) - set(current_keys))
            if previous is not None
            else []
        )
        deletions[name] = {"key": key_col or "esac_id or id", "removed": removed}
    del_path = stage / "deletions.json"
    del_path.write_text(json.dumps(deletions, indent=2) + "\n", encoding="utf-8")

    skg_if_path: Path | None = None
    skg_if_doc: dict[str, Any] | None = None
    if mapper_works_service.canon_file_exists():
        skg_if_doc = mapper_works_service.export_skg_if_document()
        skg_if_doc["@graph"] = [
            e for e in skg_if_doc["@graph"] if TEST_DOI not in str(e["local_identifier"])
        ]
        for entity in skg_if_doc["@graph"]:
            # Abstracts belong to their publishers, and LICENSE_TEXT says that
            # the dump carries no third-party texts.
            entity.pop("abstracts", None)
        skg_if_path = stage / "mapper_works.skg-if.json"
        skg_if_path.write_text(
            json.dumps(skg_if_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

    (stage / "LICENSE").write_text(LICENSE_TEXT, encoding="utf-8")

    manifest = {
        "generated_at": generated_at,
        "dump_date": today,
        "license": "CC-BY-SA-4.0",
        "generator": "journal-browser jobs/export_dumps.py",
        "tables": [],
    }
    for name, file_name in (
        ("journals", "journals.parquet"),
        ("works", "works.parquet"),
        ("deals", "deals.parquet"),
        ("discrepancy_stats", "discrepancy_stats.parquet"),
        ("discrepancy_records", "discrepancy_records.parquet"),
    ):
        schema = pq.read_schema(stage / file_name)
        stamp = stamps.get(name)
        manifest["tables"].append(
            {
                "table": name,
                "file": file_name,
                "rows": counts[name],
                "sha256": _sha256(stage / file_name),
                "schema": [{"name": f.name, "type": str(f.type)} for f in schema],
                "source_updated_at": stamp.isoformat() if stamp is not None else None,
            }
        )
    manifest["kbart"] = {
        "file": kbart_path.name,
        "rows": len(kbart_rows),
        "sha256": _sha256(kbart_path),
        "columns": list(KBART_COLUMNS),
        "standard": "NISO RP-9-2026",
    }
    manifest["discrepancy_records_verified_at"] = verified_at
    manifest["deletions"] = {
        "file": "deletions.json",
        "previous_dump": previous.name if previous else None,
    }
    if skg_if_path is not None and skg_if_doc is not None:
        manifest["skg_if"] = {
            "file": skg_if_path.name,
            "entities": len(skg_if_doc["@graph"]),
            "sha256": _sha256(skg_if_path),
            "context": skg_if_doc["@context"],
            "standard": "RDA SKG-IF",
        }
    (stage / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    if final.exists():
        shutil.rmtree(final)
    stage.rename(final)
    sizes = {p.name: p.stat().st_size for p in sorted(final.iterdir())}
    summary: dict[str, Any] = {
        "dir": str(final),
        "rows": counts,
        "kbart_rows": len(kbart_rows),
        "sizes": sizes,
    }
    if skg_if_doc is not None:
        summary["skg_if_entities"] = len(skg_if_doc["@graph"])
    return summary


async def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default=None, help="dump root (default <landing_dir>/dumps)")
    parser.add_argument("--date", default=None, help="dump directory date (default today, UTC)")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")

    out_root = Path(args.out) if args.out else Path(get_settings().landing_dir) / "dumps"
    today = args.date or datetime.now(UTC).strftime("%Y-%m-%d")
    final = out_root / today
    stage = out_root / f".tmp-export-{today}-{os.getpid()}"
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with maker() as session:
            summary = await _dump(
                session,
                out_root,
                stage,
                final,
                today,
                datetime.now(UTC).isoformat(timespec="seconds"),
            )
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise
    finally:
        await engine.dispose()
    logger.info("dump complete: %s", json.dumps(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
