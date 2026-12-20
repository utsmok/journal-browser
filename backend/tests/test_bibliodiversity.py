"""Bibliodiversity indicators: the diversity math, the publisher-type
mapping, and the portfolio endpoint as served."""

import math
from datetime import UTC, date, datetime

import pytest

from conftest import journal_factory, requires_db
from journal_browser.models import (
    HarvestRun,
    JiscPublication,
    JournalFlags,
    Publisher,
    SourceRecord,
    Work,
)
from journal_browser.services import bibliodiversity as bib

DIA = "1111-1111"
GOLD = "2222-2222"
SUB = "3333-3333"
TOPICS = [
    {"display_name": "A", "count": 3, "subfield": "Physics"},
    {"display_name": "B", "count": 1, "subfield": None},
]
SHANNON_DIA = 0.5623351446188083  # -(0.75 ln 0.75 + 0.25 ln 0.25)


# ── Publisher-type mapping ──────────────────────────────────────────────────


@pytest.mark.parametrize(
    "types,expected",
    [
        (["education"], "university_press"),
        (["Education", "funder"], "university_press"),
        (["company"], "commercial"),
        (["nonprofit"], "society_nonprofit"),
        (["facility"], "society_nonprofit"),
        (["other"], "society_nonprofit"),
        # What an organisation is outranks how it trades.
        (["nonprofit", "company"], "commercial"),
        # Report categories do not cover these; unknown stays unknown.
        (["healthcare"], None),
        (["government"], None),
        (["funder"], None),
        ([], None),
        (None, None),
    ],
)
def test_publisher_type_mapping(types, expected):
    assert bib.publisher_type(types) == expected


# ── Host-organisation typing ────────────────────────────────────────────────


@pytest.mark.parametrize(
    "ror_types,wikidata_class,expected",
    [
        # IEEE-like: ROR types the duplicate record education (with a
        # funder role first); the Wikidata learned-society class wins.
        (["education", "funder"], "learned_society", "society_nonprofit"),
        # AoM-like: professional association over an education record.
        (["education"], "professional_association", "society_nonprofit"),
        (["company"], "scholarly_society", "society_nonprofit"),
        # MIT Press-like: a Wikidata publishing house never demotes the
        # education-typed ROR record from university_press.
        (["education", "nonprofit"], "publisher", "university_press"),
        # Springer-like: publishing house confirms the company reading.
        (["company"], "publisher", "commercial"),
        # A Wikidata university press wins outright.
        ([], "university_press", "university_press"),
        # Thin or absent classes fall back to the ROR types.
        (["company"], None, "commercial"),
        (["company"], "organization", "commercial"),
        (None, "learned_society", "society_nonprofit"),
        (None, None, None),
    ],
)
def test_host_publisher_type(ror_types, wikidata_class, expected):
    assert bib.host_publisher_type(ror_types, wikidata_class) == expected


@requires_db
async def test_journal_indicators_host_typing_precedence(db):
    """Jisc first, then the host typing, then the publisher row."""
    publisher = Publisher(name="P", ror_types=["company"])
    db.add(publisher)
    await db.flush()
    journal = journal_factory(
        "5555-5555",
        publisher_id=publisher.id,
        host_ror_id="https://ror.org/01n002310",
        host_ror_types=["education", "funder"],
        host_wikidata_class="learned_society",
    )
    db.add(journal)
    await db.flush()

    # The IEEE case: host typing overrides the publisher row (and its own
    # education-typed ROR record).
    ind = bib.journal_indicators(journal, publisher, "gold")
    assert ind["publisher_type"] == "society_nonprofit"
    # The MIT Press case: publishing house defers to the education record.
    journal.host_wikidata_class = "publisher"
    assert bib.journal_indicators(journal, publisher, "gold")["publisher_type"] == (
        "university_press"
    )
    # A Jisc label outranks both.
    assert (
        bib.journal_indicators(journal, publisher, "gold", jisc_type="commercial")["publisher_type"]
        == "commercial"
    )
    # No Jisc, no host columns: the publisher row decides.
    journal.host_ror_id = journal.host_ror_types = journal.host_wikidata_class = None
    assert bib.journal_indicators(journal, publisher, "gold")["publisher_type"] == "commercial"


def test_journal_country_prefers_the_fused_venue_country():
    """The fused country (JISA, 1867-4828: DOAJ says BR while OpenAlex
    names Springer and GB) outranks the publisher's ROR country."""
    publisher = Publisher(name="Springer", ror_country_code="DE", ror_country_name="Germany")
    journal = journal_factory("1867-4828", country_code="GB")
    journal.fused_provenance = [
        {"field": "country", "chosen": ["doaj"], "values": {"doaj": "BR", "openalex": "GB"}}
    ]
    ind = bib.journal_indicators(journal, publisher, "diamond")
    assert (ind["publisher_country_code"], ind["publisher_country_source"]) == ("BR", "doaj")
    journal.fused_provenance = None
    ind = bib.journal_indicators(journal, publisher, "diamond")
    assert (ind["publisher_country_code"], ind["publisher_country_source"]) == ("DE", "publisher")


# ── Diversity math ──────────────────────────────────────────────────────────


def test_diversity_known_values():
    # Two equal groups: ln 2 and 0.5.
    shannon, simpson = bib.diversity({"a": 0.5, "b": 0.5})
    assert shannon == pytest.approx(math.log(2))
    assert simpson == pytest.approx(0.5)
    # One group: zero diversity.
    assert bib.diversity({"a": 1.0}) == (0.0, 0.0)
    # 3:1 split.
    shannon, simpson = bib.diversity({"a": 3, "b": 1})
    assert shannon == pytest.approx(math.log(4) - 0.75 * math.log(3))
    assert simpson == pytest.approx(1 - (0.75**2 + 0.25**2))


def test_diversity_unknown_when_empty():
    assert bib.diversity(None) == (None, None)
    assert bib.diversity({}) == (None, None)


def test_topic_shares_labels_and_fallback():
    shares = bib.topic_shares(TOPICS)
    assert shares == {"Physics": 0.75, "B": 0.25}
    # Raw source payloads keep the subfield object; the label still wins.
    raw = bib.topic_shares([{"display_name": "A", "count": 1, "subfield": {"display_name": "S"}}])
    assert raw == {"S": 1.0}
    # No counts: everything on the primary topic.
    assert bib.topic_shares([{"display_name": "A", "count": None}]) == {"A": 1.0}
    assert bib.topic_shares(None) is None


def test_topic_diversity_of_a_journal():
    shannon, simpson, n = bib.topic_diversity(TOPICS)
    assert (shannon, n) == pytest.approx((SHANNON_DIA, 2))
    assert simpson == pytest.approx(0.375)
    assert bib.topic_diversity(None) == (None, None, 0)


# ── Portfolio endpoint as served ────────────────────────────────────────────


def _work(inst_id, run_id, uuid, year, issn=None, work_type="article", retired=False):
    return Work(
        institution_id=inst_id,
        pure_uuid=uuid,
        title=f"W {uuid}",
        norm_title=f"w {uuid}",
        year=year,
        work_type=work_type,
        journal_issn_l=issn,
        first_seen_run=run_id,
        last_seen_run=run_id,
        retired_at=datetime.now(UTC) if retired else None,
    )


@pytest.fixture
async def biblio_api(client, db, institution_factory, monkeypatch):
    """ut: a diamond journal at a small society publisher, a gold journal
    at a two-journal commercial publisher (threshold monkeypatched to 2),
    a deal-covered subscription journal without a publisher or language
    but with a Jisc record, plus out-of-window, retired, non-journal and
    unmatched Pure works."""
    monkeypatch.setattr(bib, "SMALL_PUBLISHER_JOURNALS", 2)
    inst = await institution_factory(code="ut")
    last = date.today().year - 1

    society = Publisher(name="Society P", ror_types=["nonprofit"], ror_country_code="NL")
    big = Publisher(name="Big P", ror_types=["company"])
    run = HarvestRun(
        source="pure",
        entity_type="works",
        status="completed",
        institution_id=inst.id,
        config_fingerprint="t",
    )
    db.add_all([society, big, run])
    await db.flush()

    db.add_all(
        [
            journal_factory(
                DIA,
                fused_oa_model="diamond",
                language="nl",
                country_code=None,
                topics=TOPICS,
                publisher_id=society.id,
                publisher_name="Society P",
            ),
            journal_factory(
                GOLD,
                fused_oa_model="gold",
                language="en",
                country_code="US",
                publisher_id=big.id,
                publisher_name="Big P",
            ),
            journal_factory(SUB),
            # Second Big P journal: makes that publisher big at the
            # monkeypatched threshold of 2.
            journal_factory("4444-4444", publisher_id=big.id, publisher_name="Big P"),
        ]
    )
    db.add(JournalFlags(institution_id=inst.id, issn_l=SUB, deal_covered=True, works_count=4))
    # Jisc types the publisher-less journal; the first relationship that
    # maps wins (an imprint entry names no kind of publisher).
    db.add(JiscPublication(id=77, issn_l=SUB))
    db.add(
        SourceRecord(
            source="jisc_opf",
            entity_type="publication",
            source_pk="77",
            payload={
                "publishers": [
                    {"relationship_type": "imprint"},
                    {"relationship_type": "independent_journal"},
                ]
            },
            content_hash="h",
            harvest_run_id=run.id,
        )
    )
    await db.flush()
    r = run.id
    db.add_all(
        [
            # Diamond journal: 4 works, one of this year (excluded).
            *(_work(inst.id, r, f"WD{i}", last, DIA) for i in range(4)),
            _work(inst.id, r, "WD-now", date.today().year, DIA),
            # Gold journal: 2 in-window works plus one far outside, one
            # retired and one preprint (both excluded).
            *(_work(inst.id, r, f"WG{i}", last, GOLD) for i in range(2)),
            _work(inst.id, r, "WG-old", last - 10, GOLD),
            _work(inst.id, r, "WG-retired", last, GOLD, retired=True),
            _work(inst.id, r, "WG-pre", last, GOLD, work_type="preprint"),
            # Subscription journal without a publisher or language.
            *(_work(inst.id, r, f"WS{i}", last, SUB) for i in range(4)),
            # Two works without a matched journal.
            _work(inst.id, r, "WO", last),
            _work(inst.id, r, "WN", last),
        ]
    )
    await db.commit()
    return client


@requires_db
async def test_portfolio_shares_served(biblio_api):
    r = await biblio_api.get("/api/v1/ut/bibliodiversity")
    assert r.status_code == 200
    body = r.json()
    assert body["small_publisher_journals"] == 2
    # 12 works in the window; 10 of them sit on a store journal (including the
    # publisher-less subscription journal whose 4 works have a Jisc type).
    assert body["works"] == 12
    assert body["venue_works"] == 10
    assert body["diamond_share"] == pytest.approx(4 / 10)
    assert body["non_english_share"] == pytest.approx(4 / 10)
    assert body["unknown_language_share"] == pytest.approx(4 / 10)
    assert body["small_publisher_share"] == pytest.approx(4 / 10)
    types = {row["value"]: row["share"] for row in body["publisher_types"]}
    assert types == {
        "society_nonprofit": pytest.approx(4 / 10),
        "independent": pytest.approx(4 / 10),
        "commercial": pytest.approx(2 / 10),
    }
    assert sum(types.values()) == pytest.approx(1.0)
    countries = {row["value"]: row["share"] for row in body["publisher_countries"]}
    assert countries["NL"] == pytest.approx(4 / 10)
    assert countries["US"] == pytest.approx(2 / 10)
    assert countries["unknown"] == pytest.approx(4 / 10)
    assert sum(countries.values()) == pytest.approx(1.0)
    div = body["subject_diversity"]
    assert div["subfields"] == 2
    assert div["shannon"] == pytest.approx(SHANNON_DIA)
    assert div["simpson"] == pytest.approx(0.375)


@requires_db
async def test_portfolio_window_param(biblio_api):
    r = await biblio_api.get("/api/v1/ut/bibliodiversity", params={"years": 1})
    assert r.status_code == 200
    body = r.json()
    assert body["window_end"] == date.today().year - 1
    assert body["window_start"] == max(date.today().year - 1, 2020)
    # Out-of-range values are rejected by validation.
    assert (
        await biblio_api.get("/api/v1/ut/bibliodiversity", params={"years": 0})
    ).status_code == 422


@requires_db
async def test_detail_bibliodiversity_block(biblio_api):
    """The per-journal indicators ride the detail response."""
    r = await biblio_api.get(f"/api/v1/ut/journals/{DIA}")
    assert r.status_code == 200
    block = r.json()["bibliodiversity"]
    assert block == {
        "language": "nl",
        "language_source": None,
        "publisher_country_code": "NL",
        "publisher_country_name": None,
        "publisher_country_source": "publisher",
        "publisher_type": "society_nonprofit",
        "oa_model": "diamond",
        "topic_diversity": {
            "shannon": SHANNON_DIA,
            "simpson": 0.375,
            "subfields": 2,
        },
    }
