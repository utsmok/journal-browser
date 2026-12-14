"""Journal OA type: the SQL case behind every list and the Python mirror
behind the detail page classify a flagged venue the same way."""

import pytest
from sqlalchemy import select

from conftest import journal_factory, requires_db
from journal_browser.models import Journal, JournalApcAggregate, JournalFlags
from journal_browser.services.search.classify import (
    has_positive_openalex_price,
    oa_type_case,
    oa_type_value,
)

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
    # bibliocanon venue fusion (adopted 2026-12-11): DOAJ's no-fee declaration
    # beats the OpenAlex list price, so the venue reads diamond.
    (
        {
            "is_oa": True,
            "doaj_in_doaj": False,
            "apc_prices": PRICE,
            "fused_has_apc": False,
            "fused_oa_model": "diamond",
        },
        {},
        "diamond",
    ),
    # The fused model decides gold on its own (DOAJ declares charges).
    ({"is_oa": True, "fused_has_apc": True, "fused_oa_model": "gold"}, {}, "gold"),
    # Pre-fusion fallback: the raw DOAJ columns still classify a listed
    # no-fee venue as diamond.
    ({"doaj_in_doaj": True, "doaj_has_apc": False}, {}, "diamond"),
    # Pre-fusion, an OpenAlex price beside an un-fused DOAJ no-fee row
    # still reads gold: the fused answer only exists once the job ran.
    (
        {"is_oa": True, "doaj_in_doaj": True, "doaj_has_apc": False, "apc_prices": PRICE},
        {},
        "gold",
    ),
    (
        {
            "fused_has_apc": True,
            "fused_oa_model": "gold",
        },
        {},
        "gold",
    ),
    # OpenAPC payments stay local (bibliocanon has no OpenAPC channel) and
    # still override a DOAJ no-fee claim (owner decision, the APC docs).
    (
        {
            "is_oa": True,
            "doaj_in_doaj": True,
            "doaj_has_apc": False,
            "apc_prices": PRICE,
            "fused_has_apc": False,
            "fused_oa_model": "diamond",
            "latest_apc_euro": 850,
        },
        {},
        "gold",
    ),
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
            openapc_charges=bool(journal.get("latest_apc_euro")),
            has_openalex_price=bool(journal.get("apc_prices")),
            deal_covered=flags.get("deal_covered", False),
            observed=journal.get("oa_status_observed"),
            doaj_in_doaj=journal.get("doaj_in_doaj"),
            doaj_has_apc=journal.get("doaj_has_apc"),
            openaire_diamond=True,
            fused_oa_model=journal.get("fused_oa_model"),
            fused_has_apc=journal.get("fused_has_apc"),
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


def test_has_positive_openalex_price():
    assert not has_positive_openalex_price(None)
    assert not has_positive_openalex_price([])
    assert not has_positive_openalex_price([{"price": 0, "currency": "EUR"}])
    assert not has_positive_openalex_price([{"price": None, "currency": "USD"}])
    assert not has_positive_openalex_price([{"price": True, "currency": "USD"}])
    assert has_positive_openalex_price([{"price": 0, "currency": "EUR"}, {"price": 1200}])


@requires_db
async def test_zero_price_apc_and_unpaid_openapc_stay_diamond(db, institution_factory):
    """Feedback #11 (1240-1307) & zero-price OpenAlex entries: OpenAPC rows
    with paid_count=0 and OpenAlex apc_prices=[{price: 0}] must not force
    a diamond journal to gold in either SQL or Python."""
    ut = await institution_factory(code="ut")
    j_unpaid = journal_factory(
        "1240-1307",
        is_oa=True,
        is_in_doaj=True,
        doaj_in_doaj=True,
        doaj_has_apc=False,
        fused_oa_model="diamond",
        fused_has_apc=False,
        apc_prices=[{"price": 0, "currency": "EUR"}],
    )
    j_zero_oa = journal_factory(
        "2631-4444",
        is_oa=True,
        doaj_in_doaj=False,
        fused_oa_model="diamond",
        fused_has_apc=None,
        apc_prices=[{"price": 0, "currency": "USD"}],
    )
    j_paid = journal_factory(
        "9999-0001",
        is_oa=True,
        doaj_in_doaj=True,
        doaj_has_apc=False,
        fused_oa_model="diamond",
        fused_has_apc=False,
    )
    db.add_all([j_unpaid, j_zero_oa, j_paid])
    await db.flush()
    db.add_all(
        [
            JournalApcAggregate(
                issn_l="1240-1307",
                period=2017,
                article_count=16,
                paid_count=0,
                zero_count=0,
                euro_mean=None,
            ),
            JournalApcAggregate(
                issn_l="9999-0001",
                period=2023,
                article_count=5,
                paid_count=5,
                zero_count=0,
                euro_mean=1200,
            ),
            JournalFlags(institution_id=ut.id, issn_l="1240-1307"),
            JournalFlags(institution_id=ut.id, issn_l="2631-4444"),
            JournalFlags(institution_id=ut.id, issn_l="9999-0001"),
        ]
    )
    await db.flush()
    flags = (
        select(JournalFlags.issn_l, JournalFlags.deal_covered, JournalFlags.openaire_diamond)
        .where(JournalFlags.institution_id == ut.id)
        .subquery()
    )
    sql_rows = dict(
        (
            await db.execute(
                select(
                    Journal.issn_l,
                    oa_type_case(flags.c.deal_covered, flags.c.openaire_diamond),
                ).join(flags, flags.c.issn_l == Journal.issn_l)
            )
        ).all()
    )
    assert sql_rows == {
        "1240-1307": "diamond",
        "2631-4444": "diamond",
        "9999-0001": "gold",
    }
    assert (
        oa_type_value(
            j_unpaid.is_in_doaj,
            j_unpaid.is_oa,
            False,
            has_positive_openalex_price(j_unpaid.apc_prices),
            False,
            doaj_in_doaj=j_unpaid.doaj_in_doaj,
            doaj_has_apc=j_unpaid.doaj_has_apc,
            fused_oa_model=j_unpaid.fused_oa_model,
            fused_has_apc=j_unpaid.fused_has_apc,
        )
        == "diamond"
    )
    assert (
        oa_type_value(
            j_zero_oa.is_in_doaj,
            j_zero_oa.is_oa,
            False,
            has_positive_openalex_price(j_zero_oa.apc_prices),
            False,
            doaj_in_doaj=j_zero_oa.doaj_in_doaj,
            doaj_has_apc=j_zero_oa.doaj_has_apc,
            fused_oa_model=j_zero_oa.fused_oa_model,
            fused_has_apc=j_zero_oa.fused_has_apc,
        )
        == "diamond"
    )
