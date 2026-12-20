"""jobs/verify_discrepancies.py: every listed disagreement re-derived
from the stored payloads, with confirmed / mismatched / payload-missing
counts per field and source, and the dry run that publishes nothing."""

from datetime import UTC, datetime
from pathlib import Path

from jobs.verify_discrepancies import main
from sqlalchemy import select

from conftest import journal_factory, requires_db
from journal_browser.config import get_settings
from journal_browser.harvest.venue_fusion import doaj_record, fuse_journal, venue_provenance
from journal_browser.ingest import content_hash
from journal_browser.models import HarvestRun, Journal
from journal_browser.models import SourceRecord as LandedPayload
from journal_browser.schemas import DiscrepancyVerificationOut
from journal_browser.services.venue_discrepancies import APC_CROSS_FIELD
from journal_browser.source_payloads import openalex_record

_NOW = datetime.now(UTC)

#: A DOAJ journal record as harvest/doaj.py stores it, declaring no charge.
DOAJ: dict = {
    "id": "c18cd56717ab4adf8a5d5efa55fa7c27",
    "bibjson": {
        "title": "Journal of Fusion Testing",
        "pissn": "1234-5679",
        "eissn": "2345-6787",
        "boai": True,
        "apc": {"has_apc": False, "max": []},
    },
    "admin": {"in_doaj": True},
}

#: An OpenAlex source payload listing a price, as the sweep stores it.
OPENALEX: dict = {
    "id": "https://openalex.org/S123456789",
    "display_name": "Journal of Fusion Testing",
    "issn": ["2345-6787"],
    "issn_l": "1234-5679",
    "is_oa": True,
    "is_in_doaj": False,
    "apc_usd": 1490,
    "apc_prices": [{"price": 1490, "currency": "USD"}],
    "type": "journal",
}


def _report_dir() -> Path:
    return Path(get_settings().landing_dir) / "verification"


async def _store(db, source: str, entity_type: str, source_pk: str, payload: dict) -> None:
    run = HarvestRun(source=source, entity_type=entity_type, config_fingerprint="test")
    db.add(run)
    await db.flush()
    db.add(
        LandedPayload(
            source=source,
            entity_type=entity_type,
            source_pk=source_pk,
            payload=payload,
            content_hash=content_hash(payload),
            harvest_run_id=run.id,
        )
    )


async def _seed_verified_journal(db, issn_l: str, openalex_id: str) -> list[dict]:
    """One DOAJ-listed journal whose stored provenance is exactly what the
    stored payloads fuse into: DOAJ says no fee and lists it, OpenAlex
    lists a price. Returns the provenance entries for reuse."""
    doaj = dict(DOAJ, bibjson=dict(DOAJ["bibjson"], pissn=issn_l))
    openalex = dict(OPENALEX, id=f"https://openalex.org/{openalex_id}", issn_l=issn_l)
    venue = fuse_journal(issn_l, doaj_record(doaj, _NOW), openalex_record(openalex, _NOW))
    assert venue is not None
    provenance = venue_provenance(venue)
    await _store(db, "doaj", "journal", issn_l, doaj)
    await _store(db, "openalex", "sources", openalex_id, openalex)
    db.add(
        journal_factory(
            issn_l,
            doaj_in_doaj=True,
            openalex_id=openalex_id,
            fused_provenance=provenance,
        )
    )
    await db.commit()
    return provenance


async def _artifact() -> DiscrepancyVerificationOut:
    return DiscrepancyVerificationOut.model_validate_json(
        (_report_dir() / "discrepancies_verification.json").read_bytes()
    )


@requires_db
async def test_verifier_confirms_payload_backed_rows(db):
    """The happy path: a journal whose listing entries reproduce from its
    stored payloads confirms, including the synthesized cross-field row;
    counts land per field and source."""
    await _seed_verified_journal(db, "1234-5679", "S123456789")

    assert await main([]) == 0
    artifact = await _artifact()
    assert artifact.summary.rows_total == 2
    assert artifact.summary.confirmed == 2
    assert artifact.summary.mismatched == 0
    assert artifact.summary.payload_missing == 0
    fields = {row.field: row.verification.status for row in artifact.rows}
    assert fields == {"in_doaj": "confirmed", APC_CROSS_FIELD: "confirmed"}
    assert artifact.summary.by_field["in_doaj"].confirmed == 1
    assert artifact.summary.by_source["openalex"].confirmed == 2
    assert artifact.summary.unlisted_new == 0


@requires_db
async def test_verifier_reports_mismatch_and_missing_payloads(db):
    """A tampered listing entry mismatches, a journal whose payloads never
    landed misses, and the artifact carries both so the public endpoint
    can withhold them."""
    provenance = await _seed_verified_journal(db, "1234-5679", "S123456789")

    row = (await db.scalars(select(Journal).where(Journal.issn_l == "1234-5679"))).one()
    tampered = [dict(entry) for entry in provenance]
    for entry in tampered:
        if entry["field"] == "in_doaj":
            entry["values"] = dict(entry["values"], openalex=True)
    row.fused_provenance = tampered
    # A second journal listing the same disagreement, with no payloads.
    db.add(
        journal_factory(
            "3456-7892",
            doaj_in_doaj=True,
            openalex_id="S345678901",
            fused_provenance=[dict(e) for e in tampered],
        )
    )
    await db.commit()

    assert await main([]) == 0
    artifact = await _artifact()
    assert artifact.summary.rows_total == 4
    assert artifact.summary.confirmed == 1
    assert artifact.summary.mismatched == 1
    assert artifact.summary.payload_missing == 2
    by_row = {(r.issn_l, r.field): r.verification.status for r in artifact.rows}
    assert by_row[("1234-5679", "in_doaj")] == "mismatched"
    assert by_row[("1234-5679", APC_CROSS_FIELD)] == "confirmed"
    assert "openalex's payload now yields a different value" in next(
        r.verification.reasons
        for r in artifact.rows
        if r.issn_l == "1234-5679" and r.field == "in_doaj"
    )
    missing_row = next(r for r in artifact.rows if r.issn_l == "3456-7892")
    assert missing_row.verification.status == "payload_missing"
    assert "doaj" in missing_row.verification.missing
    assert artifact.summary.by_field["in_doaj"].mismatched == 1
    assert artifact.summary.by_field["in_doaj"].payload_missing == 1
    assert artifact.summary.by_source["openalex"].mismatched == 1

    csv_text = (_report_dir() / "discrepancies_report.csv").read_text()
    assert "in_doaj,openalex,conflict,mismatched,1" in csv_text
    assert "in_doaj,openalex,conflict,payload_missing,1" in csv_text
    assert f"{APC_CROSS_FIELD},openalex,conflict,confirmed,1" in csv_text
    assert "total,payload_missing,2" in csv_text


@requires_db
async def test_verifier_confirms_rows_the_doaj_feed_flag_backs(db):
    """A journal DOAJ lists whose stored record never landed: the feed's
    denormalized journal columns give the same answers the provenance
    records, the OpenAlex dissent still re-derives from its payload and
    differs, so the rows confirm as confirmed_absent; the cross-field row
    needs the record itself and stays withheld."""
    doaj = dict(DOAJ, bibjson=dict(DOAJ["bibjson"], pissn="1234-5679"))
    openalex = dict(OPENALEX, issn_l="1234-5679")
    venue = fuse_journal("1234-5679", doaj_record(doaj, _NOW), openalex_record(openalex, _NOW))
    assert venue is not None
    # Another journal's landed DOAJ record stamps the feed the evidence
    # line cites.
    await _store(
        db,
        "doaj",
        "journal",
        "9999-9991",
        dict(DOAJ, bibjson=dict(DOAJ["bibjson"], pissn="9999-9991")),
    )
    await _store(db, "openalex", "sources", "S123456789", openalex)
    db.add(
        journal_factory(
            "1234-5679",
            doaj_in_doaj=True,
            doaj_boai=True,
            doaj_has_apc=False,
            doaj_harvested_at=datetime(2026, 11, 19, tzinfo=UTC),
            openalex_id="S123456789",
            fused_provenance=venue_provenance(venue),
        )
    )
    await db.commit()

    assert await main([]) == 0
    artifact = await _artifact()
    by_row = {(r.issn_l, r.field): r for r in artifact.rows}
    assert by_row[("1234-5679", "in_doaj")].verification.status == "confirmed_absent"
    evidence = by_row[("1234-5679", "in_doaj")].verification.evidence
    assert evidence is not None and "feed data as of" in evidence
    assert evidence is not None and "2026-11-19" in evidence
    assert by_row[("1234-5679", APC_CROSS_FIELD)].verification.status == "payload_missing"
    assert artifact.summary.rows_total == 2
    assert artifact.summary.confirmed == 0
    assert artifact.summary.confirmed_absent == 1
    assert artifact.summary.payload_missing == 1
    assert artifact.summary.by_field["in_doaj"].confirmed_absent == 1
    assert artifact.summary.by_source["openalex"].confirmed_absent == 1
    assert artifact.summary.by_source["openalex"].payload_missing == 1
    csv_text = (_report_dir() / "discrepancies_report.csv").read_text()
    assert "in_doaj,openalex,conflict,confirmed_absent,1" in csv_text
    assert "total,confirmed_absent,1" in csv_text


@requires_db
async def test_verifier_reruns_the_comparator_on_confirmed_rows(db, monkeypatch):
    """A value set that fuses identically still counts as mismatched when
    the comparator would call the dissent equal: the re-check does not
    trust the stored conflict level."""
    await _seed_verified_journal(db, "1234-5679", "S123456789")

    from bibliocanon.fusion import Rule
    from bibliocanon.model import ConflictLevel, Strategy

    monkeypatch.setattr(
        "jobs.verify_discrepancies._RULES",
        {"in_doaj": Rule(strategy=Strategy.ANY_TRUE, compare=lambda values: ConflictLevel.NONE)},
    )
    assert await main([]) == 0
    artifact = await _artifact()
    in_doaj = next(r for r in artifact.rows if r.field == "in_doaj")
    assert in_doaj.verification.status == "mismatched"
    assert "openalex's value compares equal to the kept value" in in_doaj.verification.reasons


@requires_db
async def test_dry_run_writes_the_report_but_not_the_artifact(db):
    await _seed_verified_journal(db, "1234-5679", "S123456789")

    artifact = _report_dir() / "discrepancies_verification.json"
    artifact.unlink(missing_ok=True)
    assert await main(["--dry-run"]) == 0
    assert not artifact.exists()
    assert (_report_dir() / "discrepancies_report.csv").exists()
