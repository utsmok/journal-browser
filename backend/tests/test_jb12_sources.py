"""Tests for JB-12: extra venue sources, OAI-PMH parsing, and 3+ source agreement."""

from datetime import UTC, datetime

from conftest import journal_factory, requires_db
from journal_browser.harvest.oai_repositories import parse_identify_xml
from journal_browser.harvest.venue_fusion import fuse_journal
from journal_browser.services.venue_discrepancies import venue_discrepancies
from journal_browser.source_payloads import (
    crossref_record,
    issn_record,
    openalex_record,
    wikidata_record,
)

NOW = datetime(2026, 12, 20, tzinfo=UTC)


def test_crossref_wikidata_and_issn_records_adapt_and_fuse():
    cr = crossref_record(
        {
            "title": "Journal of Multi Source",
            "publisher": "Multi Press",
            "ISSN": ["1234-5679"],
            "issn-type": [{"value": "1234-5679", "type": "print"}],
            "counts": {"total-dois": 250},
        },
        NOW,
    )
    assert cr is not None
    assert cr.source == "crossref"

    wd = wikidata_record(
        {
            "item": {"type": "uri", "value": "http://www.wikidata.org/entity/Q12345"},
            "itemLabel": {"type": "literal", "value": "Journal of Multi Source"},
            "issn": {"type": "literal", "value": "1234-5679"},
            "issnl": {"type": "literal", "value": "1234-5679"},
            "publisherLabel": {"type": "literal", "value": "Multi Press"},
            "cc": {"type": "literal", "value": "NL"},
            "homepage": {"type": "uri", "value": "https://multisource.example"},
            "langCodes": {"type": "literal", "value": "en nl"},
        },
        NOW,
    )
    assert wd is not None
    assert wd.source == "wikidata"

    ip = issn_record(
        {
            "id": "https://portal.issn.org/resource/ISSN/1234-5679",
            "identifier": "1234-5679",
            "name": ["Journal of Multi Source"],
            "url": ["https://multisource.example"],
            "isPartOf": [
                {
                    "id": "http://issn.org/resource/ISSN-L/1234-5679",
                    "identifiedBy": {
                        "#ISSN-L": {
                            "type": "bf:IssnL",
                            "value": "1234-5679",
                            "status": "idStatus:Valid",
                        }
                    },
                }
            ],
        },
        NOW,
    )
    assert ip is not None
    assert ip.source == "issn"

    oa = openalex_record(
        {
            "id": "https://openalex.org/S123456789",
            "display_name": "Journal of Multi Source",
            "issn": ["1234-5679"],
            "issn_l": "1234-5679",
            "is_oa": False,
            "is_in_doaj": False,
            "type": "journal",
        },
        NOW,
    )
    assert oa is not None

    fused = fuse_journal("1234-5679", None, oa, cr, wd, ip)
    assert fused is not None
    assert fused.provenance["publisher"].values["crossref"] == "Multi Press"
    assert fused.provenance["country"].values["wikidata"] == "NL"


def test_issn_record_skips_sentinel_payloads():
    assert issn_record({"portal": "unregistered"}, NOW) is None
    assert issn_record({"portal": "invalid"}, NOW) is None


def test_parse_oai_identify_xml():
    xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/">
      <responseDate>2026-12-20T00:00:00Z</responseDate>
      <Identify>
        <repositoryName>UT Research Information</repositoryName>
        <baseURL>https://research.utwente.nl/ws/oai</baseURL>
        <protocolVersion>2.0</protocolVersion>
        <adminEmail>admin@example.org</adminEmail>
        <description>OpenDOAR: 1234</description>
      </Identify>
    </OAI-PMH>"""
    parsed = parse_identify_xml(xml)
    assert parsed.identify is not None
    assert parsed.identify.repository_name == "UT Research Information"
    assert parsed.identify.admin_emails == ["admin@example.org"]
    assert "OpenDOAR: 1234" in (parsed.identify.model_extra or {}).get("description", "")


@requires_db
async def test_agreement_handles_three_sources_pairwise(db):
    """When 3 sources report a field and 2 agree while 1 dissents,
    agreement() counts the agreeing pair as agreed (NOT conflicted!)."""
    prov = [
        {
            "field": "open_access",
            "strategy": "authority",
            "chosen": ["doaj"],
            "values": {"doaj": True, "openalex": True, "issn": False},
            "dissent": ["issn"],
            "conflict": "conflict",
            "pinned": False,
        }
    ]
    db.add(journal_factory("1234-5679", fused_provenance=prov))
    await db.commit()

    page = await venue_discrepancies(db)
    by_pair = {(a.left, a.right): a for a in page.agreement if a.field == "open_access"}
    assert by_pair[("doaj", "openalex")].agreed == 1
    assert by_pair[("doaj", "openalex")].conflicted == 0
    assert by_pair[("doaj", "issn")].conflicted == 1
    assert by_pair[("issn", "openalex")].conflicted == 1
