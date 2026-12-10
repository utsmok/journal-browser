"""Journal OA type: the SQL case behind every list and the Python mirror
behind the detail page classify a flagged venue the same way."""

import pytest
from sqlalchemy import select

from conftest import journal_factory, requires_db
from journal_browser.models import Journal, JournalFlags
from journal_browser.services.search.classify import oa_type_case, oa_type_value

PRICE = [{"currency": "EUR", "price": 5000}]

#: For a venue with journal_flags.openaire_diamond set: the journal columns,
#: the journal_flags columns, and the OA type they must give. The detail
#: endpoint passes the same facts to the Python mirror.
FLAGGED = [
    # The live Lecture notes in computer science row of 2026-12-10: no
    # open access evidence, a list price, one flagged publication.
    ({"apc_prices": PRICE, "oa_status_observed": "green"}, {}, "subscription"),
    # An observed hybrid color and a deal reach their own rules again.
    ({"apc_prices": PRICE, "oa_status_observed": "hybrid"}, {}, "hybrid"),
    ({}, {"deal_covered": True}, "hybrid"),
    # The intended use: an OA venue whose model DOAJ did not judge.
    ({"is_oa": True, "doaj_in_doaj": False}, {}, "diamond"),
    # Charge evidence still wins.
    ({"is_oa": True, "doaj_in_doaj": False, "apc_prices": PRICE}, {}, "gold"),
]


@pytest.mark.parametrize(("journal", "flags", "expected"), FLAGGED)
def test_openaire_diamond_flag_needs_oa_evidence(journal, flags, expected):
    """Feedback 2026-12-10: Lecture notes in computer science read diamond
    through one publication that OpenAIRE filed under a diamond journal.
    The flag is fee evidence, so it only counts for an open access venue."""
    assert (
        oa_type_value(
            is_in_doaj=False,
            is_oa=journal.get("is_oa", False),
            has_charges=bool(journal.get("apc_prices")),
            deal_covered=flags.get("deal_covered", False),
            observed=journal.get("oa_status_observed"),
            doaj_in_doaj=journal.get("doaj_in_doaj"),
            openaire_diamond=True,
        )
        == expected
    )


@requires_db
async def test_sql_case_openaire_diamond_flag_needs_oa_evidence(db, institution_factory):
    """The SQL twin of the rule above, read the way the author, orgunit,
    publisher and search lists read it."""
    ut = await institution_factory(code="ut")
    issns = [f"{n:04d}-2929" for n in range(len(FLAGGED))]
    for issn, (journal, _flags, _expected) in zip(issns, FLAGGED, strict=True):
        db.add(journal_factory(issn, **journal))
    await db.flush()
    db.add_all(
        JournalFlags(institution_id=ut.id, issn_l=issn, openaire_diamond=True, **flags)
        for issn, (_journal, flags, _expected) in zip(issns, FLAGGED, strict=True)
    )
    await db.flush()
    flags = (
        select(JournalFlags.issn_l, JournalFlags.deal_covered, JournalFlags.openaire_diamond)
        .where(JournalFlags.institution_id == ut.id)
        .subquery()
    )
    rows = await db.execute(
        select(Journal.issn_l, oa_type_case(flags.c.deal_covered, flags.c.openaire_diamond)).join(
            flags, flags.c.issn_l == Journal.issn_l
        )
    )
    assert dict(rows.all()) == {
        issn: expected for issn, (_journal, _flags, expected) in zip(issns, FLAGGED, strict=True)
    }
