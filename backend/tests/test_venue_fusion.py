"""Venue fusion (harvest/venue_fusion.py): bibliocanon decides the OA
model from the stored DOAJ record and the stored OpenAlex payload, and
DOAJ's no-fee declaration beats an OpenAlex list price."""

from datetime import UTC, datetime, timedelta
from typing import Any

from bibliocanon.curation import compare_fusions
from bibliocanon.venue import VenueFacts
from sqlalchemy import select, update

from conftest import journal_factory, requires_db
from journal_browser.harvest.doaj import journal_fields, journal_payload
from journal_browser.harvest.venue_fusion import (
    doaj_record,
    fuse_journal,
    fuse_venues,
    preview_pin,
    venue_provenance,
)
from journal_browser.ingest import content_hash
from journal_browser.models import HarvestRun, Journal
from journal_browser.models import SourceRecord as LandedPayload
from journal_browser.source_payloads import jct_record, jufo_record, openalex_record

NOW = datetime.now(UTC)

PAYLOAD = {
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

#: A DOAJ journal record as harvest/doaj.py stores it, declaring no charge.
DOAJ: dict[str, Any] = {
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


def _doaj(**bibjson):
    return doaj_record(
        {"bibjson": {"pissn": "1234-5679", "eissn": "2345-6787", "boai": True, **bibjson}}, NOW
    )


def _openalex(payload=PAYLOAD):
    return openalex_record(payload, NOW)


def test_stored_doaj_record_goes_through_bibliocanons_adapter():
    """journal_payload rebuilds the record DOAJ's API serves from a CSV
    row, and bibliocanon's own DOAJ adapter reads it: every declared
    price, the licenses, and the LCC subjects with their codes."""
    row = {
        "Journal title": "Journal of Fusion Testing",
        "Journal URL": "https://example.org/jft",
        "URL in DOAJ": "https://doaj.org/toc/c18cd56717ab4adf8a5d5efa55fa7c27",
        "Journal ISSN (print version)": "1234-5679",
        "Journal EISSN (online version)": "2345-6787",
        "Publisher": "Fusion Press",
        "Country of publisher": "Netherlands",
        "APC": "Yes",
        "APC amount": "1200 EUR; 1300 USD",
        "Journal license": "CC BY, CC BY-NC",
        "Languages in which the journal accepts manuscripts": "English, German",
        "Preservation Services": "CLOCKSS, Portico",
        "Preservation Service: national library": "",
        "Subjects": "Science: Earth sciences | Geography. Anthropology. Recreation: Environmental sciences",  # noqa: E501
        "LCC Codes": "QE1-350|G1-922",
        "Keywords": "remote sensing, land cover",
        "When did the journal start to publish all content using an open license?": "2005",
        "Does the journal comply to DOAJ's definition of open access?": "Yes",
        "Review process": "Editorial review, Double anonymous peer review",
    }

    fields = journal_fields(row)
    assert fields is not None
    payload = journal_payload(row, fields)
    record = doaj_record(payload, NOW)
    assert record is not None
    facts = record.facts
    assert isinstance(facts, VenueFacts)
    assert facts.name == "Journal of Fusion Testing"
    assert facts.publisher == "Fusion Press"
    assert facts.country is None  # the CSV names the country; the adapter takes ISO codes
    assert (facts.open_access, facts.in_doaj) == (True, True)
    assert [(price.value, price.currency) for price in facts.apc_prices or []] == [
        (1200.0, "EUR"),
        (1300.0, "USD"),
    ]
    assert facts.apc is not None
    assert (facts.apc.value, facts.apc.currency) == (1200.0, "EUR")
    assert [license.raw for license in facts.licenses or []] == ["CC BY", "CC BY-NC"]
    assert [(topic.name, topic.id) for topic in facts.topics or []] == [
        ("Science: Earth sciences", "QE1-350"),
        ("Geography. Anthropology. Recreation: Environmental sciences", "G1-922"),
    ]
    assert facts.keywords == ["remote sensing", "land cover"]
    assert facts.preservation == ["CLOCKSS", "Portico"]
    assert facts.review_process == ["Editorial review", "Double anonymous peer review"]
    assert [(link.pid.scheme, link.pid.value) for link in record.links] == [
        ("issn", "1234-5679"),
        ("issn", "2345-6787"),
        ("doaj", "c18cd56717ab4adf8a5d5efa55fa7c27"),
    ]


def test_doaj_no_fee_beats_openalex_price():
    """The trial's policy case (1433-8351 and 1867-4828): DOAJ declares the
    venue free, OpenAlex still lists a price. bibliocanon picks DOAJ, so
    the model is diamond with has_apc False."""
    venue = fuse_journal("1234-5679", doaj_record(DOAJ, NOW), _openalex())
    assert venue is not None
    assert (venue.has_apc, venue.oa_model) == (False, "diamond")


def test_doaj_charge_declaration_gives_gold():
    charged = _doaj(apc={"has_apc": True, "max": [{"price": 1200, "currency": "EUR"}]})
    venue = fuse_journal("1234-5679", charged, None)
    assert venue is not None
    assert (venue.has_apc, venue.oa_model) == (True, "gold")
    assert venue.apc is not None
    assert (venue.apc.value, venue.apc.currency) == (1200.0, "EUR")
    entries = {entry["field"]: entry for entry in venue_provenance(venue)}
    assert entries["apc"]["chosen"] == ["doaj"]


def test_openalex_only_open_without_price():
    payload = {k: v for k, v in PAYLOAD.items() if k not in ("apc_usd", "apc_prices")}
    venue = fuse_journal("1234-5679", None, _openalex(payload))
    assert venue is not None
    assert venue.oa_model == "open"
    assert venue.has_apc is None


def test_openalex_only_price_gives_gold():
    venue = fuse_journal("1234-5679", None, _openalex())
    assert venue is not None
    assert venue.oa_model == "gold"


def test_missing_or_unreadable_doaj_record_is_none():
    assert doaj_record(None, NOW) is None
    assert doaj_record({"bibjson": {"title": "No ISSN", "apc": "free"}}, NOW) is None
    assert fuse_journal("1234-5679", None, None) is None


def test_rekeyed_payload_is_dropped():
    """When the journal re-keyed upstream, the stored payload no longer
    carries the ISSN-L; fusion must not join it into a second venue."""
    payload = dict(PAYLOAD, issn_l="9999-999X")
    venue = fuse_journal("1234-5679", doaj_record(DOAJ, NOW), _openalex(payload))
    assert venue is not None
    assert venue.oa_model == "diamond"


def test_provenance_names_the_sources():
    venue = fuse_journal("1234-5679", doaj_record(DOAJ, NOW), _openalex())
    assert venue is not None
    entries = {entry["field"]: entry for entry in venue_provenance(venue)}
    assert entries["has_apc"]["chosen"] == ["doaj"]
    assert entries["has_apc"]["values"] == {"doaj": False}
    # OpenAlex's listed price stays on record as its own claim; the charge
    # answer (has_apc) follows DOAJ.
    assert entries["apc"]["chosen"] == ["openalex"]
    # OpenAlex still says the venue is not in DOAJ; bibliocanon carries
    # the disagreement on in_doaj.
    assert entries["in_doaj"]["conflict"] == "conflict"
    assert entries["in_doaj"]["dissent"] == ["openalex"]
    # open_access is DOAJ's own BOAI answer, not a constant.
    assert entries["open_access"]["values"] == {"doaj": True, "openalex": True}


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


@requires_db
async def test_fuse_venues_stamps_and_skips_unchanged(db, institution_factory):
    """The batch job stamps the fused columns from the stored DOAJ record
    and the stored OpenAlex payload, a second pass over unchanged rows
    fuses nothing, and a bumped input stamp triggers a re-fuse."""
    await institution_factory(code="ut")
    db.add(
        journal_factory(
            "1234-5679",
            openalex_id="S123456789",
            issns=["2345-6787"],
            doaj_in_doaj=True,
            doaj_has_apc=False,
        )
    )
    db.add(journal_factory("2345-6781"))  # no openalex payload, no DOAJ row
    await _store(db, "openalex", "sources", "S123456789", PAYLOAD)
    await _store(db, "doaj", "journal", "1234-5679", DOAJ)
    await db.commit()

    stats, cursor = await db.run_sync(lambda conn: fuse_venues(conn))
    await db.commit()
    assert stats["fused"] == 1
    assert stats["skipped_without_doaj_record"] == 0
    assert cursor is None
    row = (await db.scalars(select(Journal).where(Journal.issn_l == "1234-5679"))).one()
    assert (row.fused_has_apc, row.fused_oa_model) == (False, "diamond")
    fields = {entry["field"] for entry in row.fused_provenance}
    assert {"has_apc", "in_doaj", "open_access"} <= fields

    stats, _ = await db.run_sync(lambda conn: fuse_venues(conn))
    await db.commit()
    assert stats["fused"] == 0

    await db.execute(
        update(LandedPayload)
        .where(LandedPayload.source_pk == "S123456789")
        .values(harvested_at=datetime.now(UTC))
    )
    await db.execute(
        update(Journal).where(Journal.issn_l == "1234-5679").values(harvested_at=datetime.now(UTC))
    )
    await db.commit()
    stats, _ = await db.run_sync(lambda conn: fuse_venues(conn))
    await db.commit()
    assert stats["fused"] == 1


@requires_db
async def test_fuse_venues_skips_listed_journal_without_stored_record(db, institution_factory):
    """A journal DOAJ lists whose record was never stored (matched before
    the harvest kept records) keeps its last fusion: OpenAlex alone would
    turn DOAJ's no-fee answer into OpenAlex's price."""
    await institution_factory(code="ut")
    db.add(
        journal_factory(
            "1234-5679",
            openalex_id="S123456789",
            issns=["2345-6787"],
            doaj_in_doaj=True,
            doaj_has_apc=False,
            fused_has_apc=False,
            fused_oa_model="diamond",
        )
    )
    await _store(db, "openalex", "sources", "S123456789", PAYLOAD)
    await db.commit()

    stats, cursor = await db.run_sync(lambda conn: fuse_venues(conn))
    await db.commit()
    assert (stats["fused"], stats["skipped_without_doaj_record"]) == (0, 1)
    assert cursor is None
    row = (await db.scalars(select(Journal).where(Journal.issn_l == "1234-5679"))).one()
    assert (row.fused_has_apc, row.fused_oa_model, row.fused_at) == (False, "diamond", None)


@requires_db
async def test_preview_pin_fuses_the_stored_records_again(db):
    """The preview builds the venue from the stored records again and pins
    one field to a source's value; the OA model follows the pinned fields."""
    db.add(journal_factory("1234-5679", openalex_id="S123456789", doaj_in_doaj=True))
    await _store(db, "doaj", "journal", "1234-5679", DOAJ)
    await _store(db, "openalex", "sources", "S123456789", PAYLOAD)
    await db.commit()

    preview = await preview_pin(db, "1234-5679", "in_doaj", "openalex")
    assert preview is not None
    venue, pinned = preview
    changes = compare_fusions([venue], [pinned])
    assert [(c.field, c.before, c.after, c.after_sources) for c in changes] == [
        ("in_doaj", True, False, ["openalex"])
    ]
    # OpenAlex gives no charge answer, so pinning has_apc to it changes nothing.
    preview = await preview_pin(db, "1234-5679", "has_apc", "openalex")
    assert preview is not None
    venue, pinned = preview
    assert compare_fusions([venue], [pinned]) == []

    # A pin can move the OA model: DOAJ says the journal is OA without
    # charges, OpenAlex that it is not OA, so OpenAlex's answer removes it.
    db.add(journal_factory("3456-7895", openalex_id="S345678901", doaj_in_doaj=True))
    relisted = {**DOAJ, "bibjson": {**DOAJ["bibjson"], "pissn": "3456-7895"}}
    await _store(db, "doaj", "journal", "3456-7895", relisted)
    await _store(
        db,
        "openalex",
        "sources",
        "S345678901",
        {
            **PAYLOAD,
            "id": "https://openalex.org/S345678901",
            "issn_l": "3456-7895",
            "is_oa": False,
        },
    )
    await db.commit()
    preview = await preview_pin(db, "3456-7895", "open_access", "openalex")
    assert preview is not None
    venue, pinned = preview
    assert (venue.oa_model, pinned.oa_model) == ("diamond", None)

    # A source pin on a structured field: the APC becomes OpenAlex's amount.
    db.add(journal_factory("4567-8901", openalex_id="S456789012", doaj_in_doaj=True))
    priced = {
        **DOAJ,
        "bibjson": {
            **DOAJ["bibjson"],
            "pissn": "4567-8901",
            "apc": {"has_apc": True, "max": [{"price": 1200, "currency": "EUR"}]},
        },
    }
    await _store(db, "doaj", "journal", "4567-8901", priced)
    await _store(
        db,
        "openalex",
        "sources",
        "S456789012",
        {**PAYLOAD, "id": "https://openalex.org/S456789012", "issn_l": "4567-8901"},
    )
    await db.commit()
    preview = await preview_pin(db, "4567-8901", "apc", "openalex")
    assert preview is not None
    venue, pinned = preview
    changes = compare_fusions([venue], [pinned])
    assert [(c.before, c.after) for c in changes] == [
        ({"value": 1200.0, "currency": "EUR"}, {"value": 1490.0, "currency": "USD"})
    ]
    assert (venue.oa_model, pinned.oa_model) == ("gold", "gold")

    # Like the fusion pass: a DOAJ listing without its stored record keeps
    # its last fusion, so there is nothing to preview.
    db.add(journal_factory("5678-9009", openalex_id="S567890123", doaj_in_doaj=True))
    await _store(
        db,
        "openalex",
        "sources",
        "S567890123",
        {**PAYLOAD, "id": "https://openalex.org/S567890123", "issn_l": "5678-9009"},
    )
    await db.commit()
    assert await preview_pin(db, "5678-9009", "open_access", "openalex") is None
    assert await preview_pin(db, "9999-999X", "apc", "openalex") is None


JUFO_PAYLOAD = {
    "jufo_id": "5678",
    "level": 2,
    "name": "Journal of Fusion Testing",
    "type": "journal",
    "issnl": "1234-5679",
    "issn_print": "1234-5678",
    "country": "FI",
}


def test_jct_record_joins_by_issn_and_enters_title_provenance():
    """The JCT deal payload rebuilds into a record whose journal name joins
    the fusion's other names and shows as a minor dissent when it differs."""
    jct = jct_record({"Journal Name": "J. Fusion Testing", "ISSN (Print)": "2345-6787"}, NOW)
    venue = fuse_journal(
        "1234-5679",
        doaj_record(DOAJ, NOW),
        _openalex(),
        jct=jct,
    )
    entries = {entry["field"]: entry for entry in venue_provenance(venue)}
    assert entries["name"]["values"]["jct"] == "J. Fusion Testing"
    assert entries["name"]["conflict"] == "minor"
    assert "jct" in entries["name"]["dissent"]


def test_jufo_record_roundtrip_and_facts():
    """The stored JUFO channel payload rebuilds into the record with the
    register's journal facts."""
    jufo = jufo_record(JUFO_PAYLOAD, NOW)
    venue = fuse_journal("1234-5679", doaj_record(DOAJ, NOW), None, jufo=jufo)
    entries = {entry["field"]: entry for entry in venue_provenance(venue)}
    assert entries["name"]["values"]["jufo"] == "Journal of Fusion Testing"
    assert "jufo" not in entries["name"]["dissent"]  # agrees with DOAJ's name
    assert entries["country"]["values"]["jufo"] == "FI"


@requires_db
async def test_fuse_venues_reads_the_optin_payloads(db, institution_factory):
    """Stored OpenAPC and JUFO payloads join the fusion pass: OpenAPC's
    paid-in-USD answer dissents with DOAJ's on has_apc/apc, JUFO's agreeing
    name adds provenance without a new disagreement. The pass runs on the
    new stamps and stays incremental afterwards."""
    await institution_factory(code="ut")
    db.add(
        journal_factory(
            "1234-5679",
            title="Journal of Fusion Testing",
            search_text="Journal of Fusion Testing",
            openalex_id="S123456789",
            issns=["2345-6787"],
            doaj_in_doaj=True,
            doaj_has_apc=False,
        )
    )
    await db.flush()
    await _store(db, "openalex", "sources", "S123456789", PAYLOAD)
    await _store(db, "doaj", "journal", "1234-5679", DOAJ)
    await _store(
        db,
        "openapc",
        "journal",
        "1234-5679",
        {"issn_l": "1234-5679", "period": 2024, "euro": 2150.0},
    )
    await _store(db, "jufo", "journal", "1234-5679", JUFO_PAYLOAD)
    await db.commit()

    stats, cursor = await db.run_sync(lambda conn: fuse_venues(conn))
    await db.commit()
    assert stats["fused"] == 1
    assert cursor is None
    journal = (await db.scalars(select(Journal).where(Journal.issn_l == "1234-5679"))).one()
    entries = {entry["field"]: entry for entry in journal.fused_provenance}
    assert entries["has_apc"]["chosen"] == ["doaj"]
    assert entries["has_apc"]["values"]["openapc"] is True
    assert entries["apc"]["values"]["openapc"] == {"value": 2150.0, "currency": "EUR"}
    assert "openapc" in entries["apc"]["dissent"]
    assert entries["name"]["values"]["jufo"] == "Journal of Fusion Testing"

    # With every stamp in the past nothing re-fuses: the OpenAPC/JUFO
    # branch of the freshness predicate stays quiet.
    await db.execute(update(LandedPayload).values(harvested_at=NOW - timedelta(days=1)))
    await db.commit()
    stats, _rows = await db.run_sync(lambda conn: fuse_venues(conn))
    await db.commit()
    assert stats["fused"] == 0

    # A payload landed after the last pass re-fuses the journal.
    await db.execute(
        update(LandedPayload)
        .values(harvested_at=NOW + timedelta(days=1))
        .where(LandedPayload.source == "openapc")
    )
    await db.commit()
    stats, _rows = await db.run_sync(lambda conn: fuse_venues(conn))
    await db.commit()
    assert stats["fused"] == 1
