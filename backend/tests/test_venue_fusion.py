"""Venue fusion (harvest/venue_fusion.py): bibliocanon decides the OA
model from the stored DOAJ record and the stored OpenAlex payload, and
DOAJ's no-fee declaration beats an OpenAlex list price."""

from datetime import UTC, datetime
from types import SimpleNamespace

from conftest import journal_factory, requires_db
from journal_browser.harvest.venue_fusion import (
    doaj_record,
    fuse_journal,
    fuse_venues,
    openalex_record,
    venue_provenance,
)
from journal_browser.ingest import content_hash
from journal_browser.models import HarvestRun
from journal_browser.models import SourceRecord as LandedPayload

NOW = datetime.now(UTC)

PAYLOAD = {
    "id": "https://openalex.org/S123456789",
    "display_name": "Journal of Fusion Testing",
    "issn": ["2345-6788"],
    "issn_l": "1234-5679",
    "is_oa": True,
    "is_in_doaj": False,
    "apc_usd": 1490,
    "apc_prices": [{"price": 1490, "currency": "USD"}],
    "type": "journal",
}


def _doaj(**kw):
    """A DOAJ-listed row (SimpleNamespace, the shape the batch query
    returns); defaults to the diamond declaration."""
    row = SimpleNamespace(
        issn_l="1234-5679",
        issns=["2345-6788"],
        doaj_in_doaj=True,
        doaj_has_apc=False,
        doaj_apc_max=None,
        doaj_apc_currency=None,
        doaj_harvested_at=None,
    )
    for key, value in kw.items():
        setattr(row, key, value)
    return row


def _openalex(payload=PAYLOAD):
    return openalex_record(payload, NOW)


def test_doaj_no_fee_beats_openalex_price():
    """The trial's policy case (1433-8351 and 1867-4828): DOAJ declares the
    venue free, OpenAlex still lists a price. bibliocanon picks DOAJ, so
    the model is diamond with has_apc False."""
    venue = fuse_journal("1234-5679", doaj_record(_doaj()), _openalex())
    assert venue is not None
    assert (venue.has_apc, venue.oa_model) == (False, "diamond")


def test_doaj_charge_declaration_gives_gold():
    row = _doaj(doaj_has_apc=True, doaj_apc_max=1200, doaj_apc_currency="EUR")
    venue = fuse_journal("1234-5679", doaj_record(row), None)
    assert venue is not None
    assert (venue.has_apc, venue.oa_model) == (True, "gold")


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


def test_unlisted_journal_fuses_nothing():
    assert doaj_record(_doaj(doaj_in_doaj=False)) is None
    assert fuse_journal("1234-5679", None, None) is None


def test_rekeyed_payload_is_dropped():
    """When the journal re-keyed upstream, the stored payload no longer
    carries the ISSN-L; fusion must not join it into a second venue."""
    payload = dict(PAYLOAD, issn_l="9999-999X")
    venue = fuse_journal("1234-5679", doaj_record(_doaj()), _openalex(payload))
    assert venue is not None
    assert venue.oa_model == "diamond"


def test_provenance_names_the_sources():
    venue = fuse_journal("1234-5679", doaj_record(_doaj()), _openalex())
    assert venue is not None
    entries = {entry["field"]: entry for entry in venue_provenance(venue)}
    assert entries["has_apc"]["chosen"] == ["doaj"]
    assert entries["has_apc"]["values"] == {"doaj": False}
    assert entries["apc"]["chosen"] == ["openalex"]
    # OpenAlex still says the venue is not in DOAJ; bibliocanon carries
    # the disagreement on in_doaj.
    assert entries["in_doaj"]["conflict"] == "conflict"
    assert entries["in_doaj"]["dissent"] == ["openalex"]


@requires_db
async def test_fuse_venues_stamps_and_skips_unchanged(db, institution_factory):
    """The batch job stamps the fused columns, a second pass over unchanged
    rows fuses nothing, and a bumped input stamp triggers a re-fuse."""
    await institution_factory(code="ut")
    db.add(
        journal_factory(
            "1234-5679",
            openalex_id="S123456789",
            issns=["2345-6788"],
            doaj_in_doaj=True,
            doaj_has_apc=False,
        )
    )
    db.add(journal_factory("2345-6781"))  # no openalex payload, no DOAJ row
    run = HarvestRun(source="openalex", entity_type="sources", config_fingerprint="test")
    db.add(run)
    await db.flush()
    db.add(
        LandedPayload(
            source="openalex",
            entity_type="sources",
            source_pk="S123456789",
            payload=PAYLOAD,
            content_hash=content_hash(PAYLOAD),
            harvest_run_id=run.id,
        )
    )
    await db.commit()

    from sqlalchemy import select, update

    from journal_browser.models import Journal

    stats, cursor = await db.run_sync(lambda conn: fuse_venues(conn))
    await db.commit()
    assert stats["fused"] == 1
    assert cursor is None
    row = (await db.scalars(select(Journal).where(Journal.issn_l == "1234-5679"))).one()
    assert (row.fused_has_apc, row.fused_oa_model) == (False, "diamond")
    fields = {entry["field"] for entry in row.fused_provenance}
    assert {"has_apc", "apc", "in_doaj", "open_access"} <= fields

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
