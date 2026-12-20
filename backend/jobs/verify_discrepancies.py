"""Deterministic 100% re-check of every listed venue disagreement (ECO-13).

Before a disagreement goes on the public discrepancies page, this job
re-derives each source's value from the raw stored source payload
(source_records, through bibliocanon's own venue adapters) and confirms
it equals the value in journals.fused_provenance; it also re-runs the
dissent through bibliocanon's comparator and confirms the dissenting
value really differs. Every listed row lands in one of four outcomes:
confirmed, confirmed_absent (the DOAJ record is absent but the DOAJ CSV
feed's denormalized journal columns confirm the kept answer, and the
dissent still re-derives from its payload and differs), mismatched
(values, chosen sources, dissent, or conflict level no longer reproduce
from the payloads), or payload_missing (a named source's payload is
absent or no longer parses, or the journal no longer fuses at all).

Writes `landing/verification/discrepancies_verification.json` (the
per-row outcome the public endpoint serves from) and
`discrepancies_report.csv` (counts per field, source, and level), plus a
log line per mismatch example. Read-only on the database. `--dry-run`
computes everything and writes only the CSV report, leaving the serving
artifact alone: the mode for a report-only check.

Usage: cd backend && JB_DATABASE_URL=... uv run python jobs/verify_discrepancies.py [--dry-run]
"""

import argparse
import asyncio
import csv
import json
import logging
from collections import Counter
from collections.abc import Mapping
from datetime import UTC, datetime
from itertools import batched
from pathlib import Path
from typing import Any

from bibliocanon.discrepancies import APC_CROSS_FIELD
from bibliocanon.fusion import rules_of
from bibliocanon.model import ConflictLevel, EntityKind
from bibliocanon.record import KINDS
from bibliocanon.venue import VenueFacts
from pydantic import TypeAdapter
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.venue_fusion import (
    doaj_record,
    fuse_journal,
    jct_payloads,
    venue_provenance,
)
from journal_browser.homepage_links import LinkState, link_states
from journal_browser.models import Journal
from journal_browser.schemas import (
    DiscrepancyVerificationOut,
    RowVerificationOut,
    VerificationCounts,
    VerificationSummaryOut,
    VerifiedDiscrepancyOut,
)
from journal_browser.services.venue_discrepancies import DISAGREEMENTS_SQL, listed_entry
from journal_browser.source_payloads import (
    crossref_record,
    issn_record,
    jct_record,
    jufo_record,
    openalex_record,
    stored_payloads,
    wikidata_record,
)

logger = logging.getLogger(__name__)

#: Journals per payload batch, like the fusion pass.
CHUNK = 2000

#: Fusion source name -> (stored entity_type, adapter that rebuilds the
#: record from the newest stored payload).
_PAYLOAD_SOURCES: dict[str, tuple[str, Any]] = {
    "doaj": ("journal", doaj_record),
    "openalex": ("sources", openalex_record),
    "crossref_journals": ("journal", crossref_record),
    "wikidata": ("journal", wikidata_record),
    "issn_portal": ("issn", issn_record),
    "jufo": ("journal", jufo_record),
}

_RULES = rules_of(VenueFacts)
_ADAPTERS: dict[str, TypeAdapter[Any]] = {}


def _typed(field: str, value: Any) -> Any:
    """One stored JSON value as the field's own type, the way
    bibliocanon.discrepancies.agreement() types stored values."""
    adapter = _ADAPTERS.get(field)
    if adapter is None:
        annotation = KINDS[EntityKind.VENUE].facts.model_fields[field].annotation
        adapter = TypeAdapter(Any if annotation is None else annotation)
        _ADAPTERS[field] = adapter
    return adapter.validate_python(value)


def _cell(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _fresh_cross_field(venue: Any) -> dict[str, Any] | None:
    """The cross-field row the stored payloads now fuse into: has_apc
    false beside a positive listed price (bibliocanon._apc_cross_field's
    rule, rebuilt from the fresh provenance the way DISAGREEMENTS_SQL
    synthesizes the stored row)."""
    if venue.has_apc is not False or not any(p.value > 0 for p in venue.apc_prices or ()):
        return None
    has_apc = venue.provenance.get("has_apc")
    prices = venue.provenance.get("apc_prices")
    values: dict[str, Any] = dict(has_apc.values) if has_apc else {}
    for source, listed in (prices.values if prices else {}).items():
        values.setdefault(source, listed)
    chosen = list(has_apc.chosen) if has_apc else []
    dissent = [s for s in (prices.chosen if prices else []) if s not in chosen]
    return {
        "field": APC_CROSS_FIELD,
        "conflict": ConflictLevel.CONFLICT.value,
        "chosen": chosen,
        "values": values,
        "dissent": dissent,
    }


def _dissent_comparator_reasons(field: str, venue: Any, fresh: dict[str, Any]) -> list[str]:
    """The dissent re-run through the field's comparator: a reason per
    dissenting source whose value does not actually differ from the kept
    value. The cross-field row has no field comparator of its own; its
    contradiction (a positive listed price beside the kept has-apc
    false) is already re-derived in _fresh_cross_field."""
    if field not in VenueFacts.model_fields:
        return []
    rule = _RULES.get(field)
    canonical = getattr(venue, field, None)
    if canonical is None and fresh["chosen"]:
        canonical = _typed(field, fresh["values"][fresh["chosen"][0]])
    reasons = []
    for source in fresh["dissent"]:
        value = _typed(field, fresh["values"][source])
        if rule is not None and rule.compare is not None:
            level = rule.compare([canonical, value])
        else:
            level = ConflictLevel.NONE if canonical == value else ConflictLevel.CONFLICT
        if level is ConflictLevel.NONE:
            reasons.append(f"{source}'s value compares equal to the kept value")
    return reasons


def _norm(field: str, value: Any) -> Any:
    """One stored JSON value normalized the way bibliocanon types it, so
    JSON-shaped and model-shaped copies of the same answer compare equal."""
    typed = _typed(field, value)
    if isinstance(typed, list):
        return [v.model_dump(mode="json") if hasattr(v, "model_dump") else v for v in typed]
    return typed.model_dump(mode="json") if hasattr(typed, "model_dump") else typed


def _doaj_flag_confirms(field: str, value: Any, row: Any) -> bool:
    """Whether the DOAJ CSV feed's denormalized journal columns give the
    same answer the provenance records for DOAJ (harvest/doaj.py writes
    them from the same CSV row the record was built from). The feed lists
    the journal — a complete dump, not a lookup — so its flag is evidence,
    not absence."""
    if row.doaj_in_doaj is not True:
        return False
    if field == "in_doaj":
        return value is True
    if field == "open_access":
        return row.doaj_boai is not None and value == row.doaj_boai
    if field == "has_apc":
        return row.doaj_has_apc is not None and value == row.doaj_has_apc
    if field == "apc":
        return row.doaj_apc_max is not None and _norm(field, value) == _norm(
            field, {"value": float(row.doaj_apc_max), "currency": row.doaj_apc_currency}
        )
    if field == "apc_prices":
        return row.doaj_apc_max is not None and _norm(
            field, [{"value": float(row.doaj_apc_max), "currency": row.doaj_apc_currency}]
        ) == _norm(field, value if isinstance(value, list) else [value])
    return False


def _fresh_source_value(
    issn_l: str, field: str, records: dict[str, Any], source: str
) -> Any | None:
    """One source's value for one field, re-derived by fusing its own
    record alone (the value the full fusion carries in provenance when
    the other sources join)."""
    record = records.get(source)
    if record is None:
        return None
    venue = fuse_journal(
        issn_l,
        record if source == "doaj" else None,
        record if source == "openalex" else None,
        record if source == "crossref_journals" else None,
        record if source == "wikidata" else None,
        record if source == "issn_portal" else None,
        jufo=record if source == "jufo" else None,
        jct=record if source == "jct" else None,
    )
    provenance = venue.provenance.get(field) if venue is not None else None
    return provenance.values.get(source) if provenance is not None else None


def _absent_outcome(
    entry: dict[str, Any], row: Any, records: dict[str, Any], dump_at: datetime | None
) -> RowVerificationOut | None:
    """confirmed_absent when the kept answer survives without the stored
    payload: DOAJ's feed flag gives the same answer, every other named
    source's value still re-derives from its payload, and the dissent
    still differs under the comparator. None keeps the row withheld."""
    values = entry["values"]
    if "doaj" not in values or not set(values) - {"doaj"} <= set(records):
        return None
    if not _doaj_flag_confirms(entry["field"], values["doaj"], row):
        return None
    rule = _RULES.get(entry["field"])
    canonical = _typed(entry["field"], values["doaj"])
    for source in set(values) - {"doaj"}:
        fresh = _fresh_source_value(row.issn_l, entry["field"], records, source)
        if fresh is None or _cell(_norm(entry["field"], fresh)) != _cell(
            _norm(entry["field"], values[source])
        ):
            return None
        if rule is not None and rule.compare is not None:
            level = rule.compare([canonical, _typed(entry["field"], fresh)])
        else:
            level = (
                ConflictLevel.NONE
                if canonical == _typed(entry["field"], fresh)
                else ConflictLevel.CONFLICT
            )
        if level is ConflictLevel.NONE:
            return None
    recorded = (
        f"the DOAJ journal list of {row.doaj_harvested_at:%Y-%m-%d}"
        if row.doaj_harvested_at is not None
        else "an earlier DOAJ journal list"
    )
    as_of = f" (data as of {dump_at:%Y-%m-%d})" if dump_at is not None else ""
    return RowVerificationOut(
        status="confirmed_absent",
        evidence=(
            f"Checked against {recorded}{as_of}, which lists this journal with"
            " the kept value. The full DOAJ record is not stored."
        ),
        missing=["doaj"],
    )


def _verify_row(
    entry: dict[str, Any],
    venue: Any,
    fresh_entries: dict[str, dict[str, Any]],
    missing: set[str],
    row: Any,
    records: dict[str, Any],
    dump_at: datetime | None,
) -> RowVerificationOut:
    """One listed disagreement against the re-derived fusion."""
    field = entry["field"]
    if venue is None:
        return _absent_outcome(entry, row, records, dump_at) or RowVerificationOut(
            status="payload_missing",
            reasons=["the stored payloads no longer fuse this journal"],
            missing=sorted(missing),
        )
    named = set(entry["values"]) | set(entry.get("rejected") or {})
    if missing & named:
        return RowVerificationOut(
            status="payload_missing",
            reasons=["payload absent or unreadable for a named source"],
            missing=sorted(missing & named),
        )
    fresh = _fresh_cross_field(venue) if field == APC_CROSS_FIELD else fresh_entries.get(field)
    if fresh is None:
        reason = (
            "the payloads no longer fuse into the contradiction"
            if field == APC_CROSS_FIELD
            else f"the payloads no longer derive {field}"
        )
        return RowVerificationOut(status="mismatched", reasons=[reason])
    reasons: list[str] = []
    for source, value in entry["values"].items():
        if source not in fresh["values"]:
            reasons.append(f"{source}'s value is no longer derived from its payload")
        elif _cell(fresh["values"][source]) != _cell(value):
            reasons.append(f"{source}'s payload now yields a different value")
    for source in fresh["values"]:
        if source not in entry["values"]:
            reasons.append(f"{source} now carries a value the listing does not show")
    if _cell(entry.get("rejected") or {}) != _cell(fresh.get("rejected") or {}):
        reasons.append("the values that fail the field's check changed")
    if sorted(entry["chosen"]) != sorted(fresh["chosen"]):
        reasons.append("the kept sources changed")
    if sorted(entry["dissent"]) != sorted(fresh["dissent"]):
        reasons.append("the dissenting sources changed")
    if entry["conflict"] != fresh["conflict"]:
        reasons.append(
            f"the comparator now classifies this as {fresh['conflict']}, not {entry['conflict']}"
        )
    if not reasons:
        reasons.extend(_dissent_comparator_reasons(field, venue, fresh))
    return (
        RowVerificationOut(status="mismatched", reasons=reasons)
        if reasons
        else RowVerificationOut(status="confirmed")
    )


def _records_for(
    row: Any,
    payload_maps: dict[str, dict[str, Any]],
    jct_map: dict[str, tuple[dict[str, Any], Any]],
) -> tuple[dict[str, Any], set[str]]:
    """The source records of one journal, exactly the way the fusion pass
    reads them, plus the fusion's sources whose payload is absent or
    unreadable. JCT's record rebuilds from deal_journals, not
    source_records, so it reads its own map."""
    records: dict[str, Any] = {}
    missing: set[str] = set()
    for source, (_entity_type, adapter) in _PAYLOAD_SOURCES.items():
        if source == "doaj" and row.doaj_in_doaj is not True:
            continue  # the pass reads DOAJ only for journals DOAJ lists
        key = row.openalex_id if source == "openalex" else row.issn_l
        stored = payload_maps[source].get(key)
        if stored is None:
            missing.add(source)
            continue
        record = adapter(stored[0], stored[1])
        if record is None:
            missing.add(source)
        else:
            records[source] = record
    stored = jct_map.get(row.issn_l)
    if stored is None:
        missing.add("jct")
    else:
        record = jct_record(*stored)
        if record is None:
            missing.add("jct")
        else:
            records["jct"] = record
    return records, missing


def _fuse(row: Any, records: dict[str, Any], links: Mapping[str, LinkState]) -> Any:
    """The fusion pass's own journal build over the re-derived records;
    None like the pass leaves it when a listed journal's DOAJ record
    never landed."""
    if row.doaj_in_doaj is True and "doaj" not in records:
        return None
    return fuse_journal(
        row.issn_l,
        records.get("doaj"),
        records.get("openalex"),
        records.get("crossref_journals"),
        records.get("wikidata"),
        records.get("issn_portal"),
        jufo=records.get("jufo"),
        jct=records.get("jct"),
        links=links,
    )


async def _verify(session: AsyncSession, *, dry_run: bool) -> DiscrepancyVerificationOut:
    rows = (await session.execute(DISAGREEMENTS_SQL)).all()
    listed: dict[str, dict[str, Any]] = {}
    for issn_l, title, openalex_id, entry in rows:
        journal = listed.setdefault(
            issn_l, {"title": title, "openalex_id": openalex_id, "entries": []}
        )
        journal["entries"].append(entry)

    dump_at = (
        await session.execute(
            text("SELECT max(harvested_at) FROM source_records WHERE source = 'doaj'")
        )
    ).scalar_one_or_none()
    verified: list[VerifiedDiscrepancyOut] = []
    by_field: dict[str, VerificationCounts] = {}
    by_source: dict[str, VerificationCounts] = {}
    unlisted_new = 0
    examples: dict[str, list[str]] = {}
    conn = await session.connection()
    for chunk in batched(sorted(listed), CHUNK):
        journal_rows = (
            await session.execute(
                select(
                    Journal.issn_l,
                    Journal.doaj_in_doaj,
                    Journal.openalex_id,
                    Journal.doaj_harvested_at,
                    Journal.doaj_boai,
                    Journal.doaj_has_apc,
                    Journal.doaj_apc_max,
                    Journal.doaj_apc_currency,
                ).where(Journal.issn_l.in_(chunk))
            )
        ).all()
        by_issn = {row.issn_l: row for row in journal_rows}
        payload_maps: dict[str, dict[str, Any]] = {}
        for source, (entity_type, _adapter) in _PAYLOAD_SOURCES.items():
            keys = [
                key
                for issn_l in chunk
                if not (source == "doaj" and by_issn[issn_l].doaj_in_doaj is not True)
                and (key := row_key(by_issn[issn_l], source)) is not None
            ]
            payload_maps[source] = await conn.run_sync(stored_payloads, source, entity_type, keys)
        jct_map = await conn.run_sync(jct_payloads, list(chunk))
        built = {issn_l: _records_for(by_issn[issn_l], payload_maps, jct_map) for issn_l in chunk}
        links = await conn.run_sync(
            link_states,
            [record for records, _missing in built.values() for record in records.values()],
        )
        for issn_l in chunk:
            row = by_issn[issn_l]
            records, missing = built[issn_l]
            venue = _fuse(row, records, links)
            fresh_entries = (
                {entry["field"]: entry for entry in venue_provenance(venue)}
                if venue is not None
                else {}
            )
            listed_fields = {entry["field"] for entry in listed[issn_l]["entries"]}
            if venue is not None:
                fresh_fields = {
                    name
                    for name, entry in fresh_entries.items()
                    if entry["conflict"] != ConflictLevel.NONE.value or entry.get("rejected")
                }
                unlisted_new += len(fresh_fields - listed_fields)
                if _fresh_cross_field(venue) is not None and APC_CROSS_FIELD not in listed_fields:
                    unlisted_new += 1
            for entry in listed[issn_l]["entries"]:
                outcome = _verify_row(entry, venue, fresh_entries, missing, row, records, dump_at)
                shown = listed_entry(entry)
                verified.append(
                    VerifiedDiscrepancyOut(
                        issn_l=issn_l,
                        title=listed[issn_l]["title"],
                        openalex_id=listed[issn_l]["openalex_id"],
                        field=entry["field"],
                        chosen=entry["chosen"],
                        verification=outcome,
                        **shown,
                    )
                )
                field_counts = by_field.setdefault(entry["field"], VerificationCounts())
                setattr(field_counts, outcome.status, getattr(field_counts, outcome.status) + 1)
                for source in shown["dissent"] or ["(none)"]:
                    source_counts = by_source.setdefault(source, VerificationCounts())
                    setattr(
                        source_counts, outcome.status, getattr(source_counts, outcome.status) + 1
                    )
                bucket = examples.setdefault(outcome.status, [])
                if outcome.status != "confirmed" and len(bucket) < 5:
                    why = "; ".join(outcome.reasons)
                    if outcome.missing:
                        why += f" (missing payloads: {', '.join(outcome.missing)})"
                    bucket.append(f"{issn_l} {entry['field']} [{outcome.status}]: {why}")

    summary = VerificationSummaryOut(
        generated_at=datetime.now(UTC),
        rows_total=len(verified),
        confirmed=sum(r.verification.status == "confirmed" for r in verified),
        confirmed_absent=sum(r.verification.status == "confirmed_absent" for r in verified),
        mismatched=sum(r.verification.status == "mismatched" for r in verified),
        payload_missing=sum(r.verification.status == "payload_missing" for r in verified),
        by_field=dict(sorted(by_field.items())),
        by_source=dict(sorted(by_source.items())),
        unlisted_new=unlisted_new,
    )
    report_dir = Path(get_settings().landing_dir) / "verification"
    report_dir.mkdir(parents=True, exist_ok=True)
    _write_csv(report_dir / "discrepancies_report.csv", verified, summary)
    for status in ("confirmed_absent", "mismatched", "payload_missing"):
        for line in examples.get(status, []):
            logger.info("%s example: %s", status, line)
    result = DiscrepancyVerificationOut(summary=summary, rows=verified)
    if dry_run:
        logger.info(
            "verification (dry run, report only): %d rows, %d confirmed, %d confirmed absent, "
            "%d mismatched, %d payload missing, %d unlisted new",
            summary.rows_total,
            summary.confirmed,
            summary.confirmed_absent,
            summary.mismatched,
            summary.payload_missing,
            summary.unlisted_new,
        )
        return result
    artifact = report_dir / "discrepancies_verification.json"
    tmp = artifact.with_suffix(".tmp")
    tmp.write_text(result.model_dump_json(), encoding="utf-8")
    tmp.replace(artifact)
    logger.info(
        "verification complete: %d rows, %d confirmed, %d confirmed absent, %d mismatched, "
        "%d payload missing, %d unlisted new; artifact %s",
        summary.rows_total,
        summary.confirmed,
        summary.confirmed_absent,
        summary.mismatched,
        summary.payload_missing,
        summary.unlisted_new,
        artifact,
    )
    return result


def row_key(row: Any, source: str) -> str | None:
    """The key each source's payload is stored under: the OpenAlex id for
    the sweep payloads, the ISSN-L for the rest."""
    return row.openalex_id or None if source == "openalex" else row.issn_l


def _write_csv(
    path: Path, verified: list[VerifiedDiscrepancyOut], summary: VerificationSummaryOut
) -> None:
    """Counts per field, source, and level, one line per combination."""
    counts: Counter[tuple[str, str, str, str]] = Counter()
    for row in verified:
        for source in row.dissent or ["(none)"]:
            counts[(row.field, source, row.level, row.verification.status)] += 1
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["field", "source", "level", "status", "rows"])
        for (field, source, level, status), n in sorted(counts.items()):
            writer.writerow([field, source, level, status, n])
        writer.writerow([])
        writer.writerow(["total", "confirmed", summary.confirmed])
        writer.writerow(["total", "confirmed_absent", summary.confirmed_absent])
        writer.writerow(["total", "mismatched", summary.mismatched])
        writer.writerow(["total", "payload_missing", summary.payload_missing])
        writer.writerow(["total", "rows", summary.rows_total])
        writer.writerow(["total", "unlisted_new", summary.unlisted_new])


async def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="write only the CSV report, not the serving artifact",
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with maker() as session:
            await _verify(session, dry_run=args.dry_run)
    finally:
        await engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
