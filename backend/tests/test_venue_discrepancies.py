"""Source disagreements on journals (services/venue_discrepancies.py):
the stored venue-fusion provenance read as bibliocanon discrepancies, with
agreement rates and the correction text for each dissenting source."""

import pytest
from sqlalchemy import select

from conftest import journal_factory, requires_db
from journal_browser.models import Journal
from journal_browser.queries import bump_cache_epoch
from journal_browser.schemas import VenueDiscrepancyPageOut
from journal_browser.services.venue_discrepancies import (
    APC_CROSS_FIELD,
    correction_drafts,
    venue_discrepancies,
)

#: Provenance entries as harvest/venue_fusion.py stores them: DOAJ and
#: OpenAlex both say the journal is open; DOAJ lists it and OpenAlex does
#: not; DOAJ declares 1200 EUR and OpenAlex lists 1490 USD.
_LISTED = [
    {
        "field": "open_access",
        "strategy": "authority",
        "chosen": ["doaj"],
        "values": {"doaj": True, "openalex": True},
        "dissent": [],
        "conflict": "none",
        "pinned": False,
    },
    {
        "field": "in_doaj",
        "strategy": "any_true",
        "chosen": ["doaj"],
        "values": {"doaj": True, "openalex": False},
        "dissent": ["openalex"],
        "conflict": "conflict",
        "pinned": False,
    },
    {
        "field": "apc",
        "strategy": "authority",
        "chosen": ["doaj"],
        "values": {
            "doaj": {"value": 1200.0, "currency": "EUR"},
            "openalex": {"value": 2400.0, "currency": "EUR"},
        },
        "dissent": ["openalex"],
        "conflict": "conflict",
        "pinned": False,
    },
]


def _apc(level: str) -> dict:
    other = {"none": 1200.0, "minor": 1210.0}.get(level, 2400.0)
    return {
        "field": "apc",
        "strategy": "authority",
        "chosen": ["doaj"],
        "values": {
            "doaj": {"value": 1200.0, "currency": "EUR"},
            "openalex": {"value": other, "currency": "EUR"},
        },
        "dissent": ["openalex"],
        "conflict": level,
        "pinned": False,
    }


def _has_apc(value: bool) -> dict:
    return {
        "field": "has_apc",
        "strategy": "authority",
        "chosen": ["doaj"],
        "values": {"doaj": value},
        "dissent": [],
        "conflict": "none",
        "pinned": False,
    }


def _prices(value: float = 1490.0) -> dict:
    return {
        "field": "apc_prices",
        "strategy": "union",
        "chosen": ["openalex"],
        "values": {"openalex": [{"value": value, "currency": "USD"}]},
        "dissent": [],
        "conflict": "none",
        "pinned": False,
    }


@requires_db
async def test_discrepancies_group_by_source_and_count_agreement(db):
    db.add(journal_factory("1234-5679", openalex_id="S123456789", fused_provenance=_LISTED))
    db.add(journal_factory("2345-6781", openalex_id="S234567890", fused_provenance=[_apc("minor")]))
    db.add(journal_factory("3456-7892", openalex_id="S345678901", fused_provenance=[_apc("none")]))
    await db.commit()

    page = await venue_discrepancies(db)
    assert isinstance(page, VenueDiscrepancyPageOut)
    assert page.total == 2
    assert [(item.issn_l, item.field) for item in page.items] == [
        ("1234-5679", "apc"),
        ("1234-5679", "in_doaj"),
    ]
    assert [(g.source, g.field, g.level, g.count) for g in page.groups] == [
        ("openalex", "apc", "conflict", 1),
        ("openalex", "in_doaj", "conflict", 1),
    ]
    apc = next(row for row in page.agreement if row.field == "apc")
    assert (apc.left, apc.right, apc.compared, apc.agreed, apc.minor, apc.conflicted) == (
        "doaj",
        "openalex",
        3,
        1,
        1,
        1,
    )
    assert apc.rate == pytest.approx(1 / 3)
    open_access = next(row for row in page.agreement if row.field == "open_access")
    assert (open_access.compared, open_access.agreed, open_access.rate) == (1, 1, 1.0)

    item = page.items[0]
    assert item.title == "Journal 1234-5679" and item.openalex_id == "S123456789"
    assert item.chosen == ["doaj"] and item.dissent == ["openalex"]
    assert item.values["openalex"] == {"value": 2400.0, "currency": "EUR"}
    assert item.fix_at["openalex"].url == "https://help.openalex.org/access/fixing-errors/works"
    assert item.fix_at["openalex"].format == "openalex"


@requires_db
async def test_discrepancies_filter_and_page(db):
    db.add(journal_factory("1234-5679", fused_provenance=_LISTED))
    db.add(journal_factory("2345-6781", fused_provenance=[_apc("minor")]))
    await db.commit()

    assert (await venue_discrepancies(db, field="in_doaj")).total == 1
    assert (await venue_discrepancies(db, source="doaj")).total == 0
    minor = await venue_discrepancies(db, include_minor=True)
    assert minor.total == 3
    assert [(g.source, g.field, g.level, g.count) for g in minor.groups] == [
        ("openalex", "apc", "conflict", 1),
        ("openalex", "apc", "minor", 1),
        ("openalex", "in_doaj", "conflict", 1),
    ]
    first = await venue_discrepancies(db, include_minor=True, limit=2)
    rest = await venue_discrepancies(db, include_minor=True, limit=2, offset=2)
    assert [item.issn_l for item in first.items + rest.items] == [
        "1234-5679",
        "1234-5679",
        "2345-6781",
    ]


@requires_db
async def test_correction_drafts_name_the_record_and_the_values(db):
    db.add(journal_factory("1234-5679", openalex_id="S123456789", fused_provenance=_LISTED))
    await db.commit()

    drafts = await correction_drafts(db, "1234-5679", "in_doaj")
    assert drafts is not None
    assert list(drafts) == ["openalex"]
    assert "Where: https://openalex.org/S123456789" in drafts["openalex"]
    assert "OpenAlex says no; DOAJ says yes." in drafts["openalex"]
    assert "What it should be: yes, according to DOAJ." in drafts["openalex"]
    # A field both sources agree on, and an unknown journal, have no draft.
    assert await correction_drafts(db, "1234-5679", "open_access") is None
    assert await correction_drafts(db, "9999-999X", "apc") is None


@requires_db
async def test_rejected_value_lists_at_conflict_level_with_its_reason(db):
    """A value that fails the field's check (the ISSN Portal's II for
    0001-6764) dissents at conflict level even when no other source
    disagrees, and the report text names the reason."""
    entry = {
        "field": "country",
        "strategy": "authority",
        "chosen": ["openalex"],
        "values": {"openalex": "AR"},
        "dissent": [],
        "conflict": "none",
        "pinned": False,
        "rejected": {"issn": {"value": "II", "reason": "II is not an ISO 3166-1 country code."}},
    }
    db.add(journal_factory("0001-6764", fused_provenance=[entry]))
    await db.commit()

    page = await venue_discrepancies(db)
    assert [(row.field, row.level, row.dissent) for row in page.items] == [
        ("country", "conflict", ["issn"])
    ]
    assert page.items[0].values == {"openalex": "AR", "issn": "II"}
    assert page.items[0].rejected == {"issn": "II is not an ISO 3166-1 country code."}
    drafts = await correction_drafts(db, "0001-6764", "country")
    assert drafts is not None
    assert "II is not an ISO 3166-1 country code." in drafts["issn"]


@requires_db
async def test_discrepancies_follow_a_new_fusion(db):
    """The index is built per cache epoch: a fusion that stamps new
    provenance and bumps the epoch changes the listing."""
    db.add(journal_factory("1234-5679", fused_provenance=_LISTED))
    await db.commit()
    assert (await venue_discrepancies(db)).total == 2

    row = (await db.scalars(select(Journal).where(Journal.issn_l == "1234-5679"))).one()
    row.fused_provenance = [_apc("none")]
    await bump_cache_epoch(db)
    await db.commit()
    assert (await venue_discrepancies(db)).total == 0


@requires_db
async def test_apc_cross_field_contradiction(db):
    """A fused has_apc false beside a listed price is bibliocanon's
    cross-field discrepancy (APC_CROSS_FIELD, unreleased): the no-fee
    winner stays chosen, the price-listing source dissents, and the
    agreement table counts only stored fields."""
    db.add(
        journal_factory(
            "1234-5679", openalex_id="S123456789", fused_provenance=[_has_apc(False), _prices()]
        )
    )
    db.add(journal_factory("2345-6781", fused_provenance=[_has_apc(False)]))
    # OpenAlex lists "no APC" as a 0.0 price, which agrees with DOAJ.
    db.add(journal_factory("3456-7892", fused_provenance=[_has_apc(False), _prices(0.0)]))
    await db.commit()

    page = await venue_discrepancies(db)
    assert isinstance(page, VenueDiscrepancyPageOut)
    assert [(item.issn_l, item.field) for item in page.items] == [
        ("1234-5679", "has_apc.apc_prices")
    ]
    item = page.items[0]
    assert item.level == "conflict"
    assert item.chosen == ["doaj"] and item.dissent == ["openalex"]
    assert item.values == {"doaj": False, "openalex": [{"value": 1490.0, "currency": "USD"}]}
    assert item.fix_at["openalex"].format == "openalex"
    assert [(g.source, g.field, g.level, g.count) for g in page.groups] == [
        ("openalex", "has_apc.apc_prices", "conflict", 1)
    ]
    assert page.agreement == []
    assert (await venue_discrepancies(db, field=APC_CROSS_FIELD)).total == 1
    assert (await venue_discrepancies(db, source="doaj")).total == 0

    drafts = await correction_drafts(db, "1234-5679", APC_CROSS_FIELD)
    assert drafts is not None
    assert list(drafts) == ["openalex"]
    assert "Where: https://openalex.org/S123456789" in drafts["openalex"]
    # The no-fee journal without prices is consistent: no row, no draft.
    assert await correction_drafts(db, "2345-6781", APC_CROSS_FIELD) is None
