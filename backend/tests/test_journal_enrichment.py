"""Journal enrichment harvests: Wikidata gap fill, Crossref journal
records, LTWA abbreviations. The network clients are faked; the tests
pin the parsing, the fill-only-NULL rule, the 404 stamping, and the
recompute behavior."""

from datetime import UTC, datetime
from typing import Any, cast

from bibliofabric.sparql import SparqlBindingValue
from sqlalchemy import Table, select, text

from conftest import journal_factory, requires_db
from journal_browser.harvest.crossref_journals import (
    harvest_crossref_journals,
    pool_query,
)
from journal_browser.harvest.ltwa_abbrevs import harvest_ltwa_abbrevs
from journal_browser.harvest.wikidata_journals import harvest_wikidata_journals, parse_bindings
from journal_browser.models import Journal

ENTRIES = [
    ("journal", "J."),
    ("of", None),
    ("the", None),
    ("physical", "Phys."),
    ("review", "Rev."),
    ("letters", "Lett."),
]


def _binding(issn: str, website: str | None = None, code: str | None = None) -> dict:
    row: dict = {"issn": {"type": "literal", "value": issn}}
    if website:
        row["website"] = {"type": "uri", "value": website}
    if code:
        row["code"] = {"type": "literal", "value": code}
    return row


def test_parse_bindings_dedupes_and_picks_stable_values():
    rows = [
        _binding("1569-8432", "https://b.example", "en"),
        _binding("1569-8432", "https://a.example", "de"),
        _binding("1872-826X", code="toolongcode-not-iso!"),
    ]
    parsed = parse_bindings(rows)
    # Alphabetically first website and code win, so the result is stable
    # across unordered SPARQL answers; the variant ISSN maps to the same
    # journal as its ISSN-L.
    assert parsed["1569-8432"] == ("https://a.example", "de")
    # A code that cannot fit journals.language leaves no entry at all.
    assert parsed.get("1872-826X") is None


# ── Wikidata gap fill ─────────────────────────────────────────────────────


class _FakeSparql:
    def __init__(self, rows):
        self._rows = rows

    async def query(self, query: str, **_kw):
        assert "VALUES ?issn" in query
        # The live client answers with SparqlBindingValue models, not dicts;
        # the harvest must turn them into JSON before storing them.
        bindings = [
            {name: SparqlBindingValue(**term) for name, term in row.items()} for row in self._rows
        ]
        return type("R", (), {"results": type("S", (), {"bindings": bindings})()})()


class _FakeWikidataClient:
    def __init__(self, rows):
        self.sparql = _FakeSparql(rows)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


@requires_db
async def test_wikidata_fills_only_nulls(db, monkeypatch):
    """Homepage and language land only where NULL, provenance stamped;
    an existing OpenAlex value and its NULL source column stay put."""
    db.add_all(
        [
            journal_factory(
                "0001-0001",
                homepage_url=None,
                language=None,
            ),
            journal_factory(
                "0002-0002",
                homepage_url="https://openalex.example",
                language="en",
            ),
        ]
    )
    await db.commit()
    rows = [
        _binding("0001-0001", "https://wikidata.example", "de"),
        _binding("0002-0002", "https://other.example", "nl"),
    ]
    monkeypatch.setattr(
        "bibliofabric.wikidata.WikidataClient",
        lambda *a, **kw: _FakeWikidataClient(rows),
    )
    stats = await harvest_wikidata_journals(db, limit=100)
    assert stats["filled_homepage"] == 1 and stats["filled_language"] == 1
    # Only the NULL-column journal is in the pool.
    assert stats["journals_scanned"] == 1
    rows_db = {j.issn_l: j for j in (await db.execute(select(Journal))).scalars()}
    filled = rows_db["0001-0001"]
    assert filled.homepage_url == "https://wikidata.example"
    assert filled.homepage_url_source == "wikidata"
    assert filled.language == "de"
    assert filled.language_source == "wikidata"
    untouched = rows_db["0002-0002"]
    assert untouched.homepage_url == "https://openalex.example"
    assert untouched.language == "en"
    assert untouched.homepage_url_source is None
    assert untouched.language_source is None


@requires_db
async def test_wikidata_capped_runs_move_on_to_unasked_journals(db, monkeypatch):
    """Journals Wikidata does not know stay NULL, so a capped run must not
    pick them again while other journals wait (the first live run would
    have re-asked the same 3,000 ISSN-sorted journals every week)."""
    db.add_all(
        [
            journal_factory("0003-0003", homepage_url=None, language=None),
            journal_factory("0004-0004", homepage_url=None, language=None),
        ]
    )
    await db.commit()
    asked: list[str] = []

    class _RecordingSparql(_FakeSparql):
        async def query(self, query: str, **kw):
            asked.extend(issn for issn in ("0003-0003", "0004-0004") if f'"{issn}"' in query)
            return await super().query(query, **kw)

    class _RecordingClient(_FakeWikidataClient):
        def __init__(self, rows):
            self.sparql = _RecordingSparql(rows)

    monkeypatch.setattr(
        "bibliofabric.wikidata.WikidataClient", lambda *a, **kw: _RecordingClient([])
    )
    await harvest_wikidata_journals(db, limit=1)
    await harvest_wikidata_journals(db, limit=1)
    assert sorted(asked) == ["0003-0003", "0004-0004"]


@requires_db
async def test_wikidata_timed_out_batch_is_skipped_and_retried_later(db, monkeypatch):
    """One slow WDQS query must not fail the run: the batch is skipped
    without a stamp (so the next run asks again) and later batches land."""
    from bibliofabric.exceptions import TimeoutError as BibliofabricTimeout

    from journal_browser.harvest import wikidata_journals

    db.add_all(
        [
            journal_factory("0005-0005", homepage_url=None, language=None),
            journal_factory("0006-0006", homepage_url=None, language=None),
        ]
    )
    await db.commit()

    class _FlakySparql(_FakeSparql):
        async def query(self, query: str, **kw):
            if '"0005-0005"' in query:
                raise BibliofabricTimeout("Request timed out")
            return await super().query(query, **kw)

    class _FlakyClient(_FakeWikidataClient):
        def __init__(self, rows):
            self.sparql = _FlakySparql(rows)

    monkeypatch.setattr(wikidata_journals, "BATCH_ISSNS", 1)
    monkeypatch.setattr(
        "bibliofabric.wikidata.WikidataClient",
        lambda *a, **kw: _FlakyClient([_binding("0006-0006", code="nl")]),
    )
    stats = await harvest_wikidata_journals(db, limit=10)
    assert stats["failed_batches"] == 1 and stats["filled_language"] == 1
    rows = {j.issn_l: j for j in (await db.execute(select(Journal))).scalars()}
    assert rows["0005-0005"].wikidata_checked_at is None
    assert rows["0006-0006"].wikidata_checked_at is not None
    assert rows["0006-0006"].language == "nl"


# ── Crossref journal records ──────────────────────────────────────────────


class _FakeJournalModel:
    def __init__(self, dois, coverage):
        self.breakdowns = type("B", (), {"dois_by_issued_year": dois})()
        self.coverage = coverage

    def model_dump(self, mode: str):
        return {"dois": dict(self.breakdowns.dois_by_issued_year)}


class _FakeJournals:
    def __init__(self, records, missing):
        self._records = records
        self._missing = missing

    async def get(self, issn: str):
        if issn in self._missing:
            from bibliofabric.exceptions import NotFoundError

            raise NotFoundError("no journal")
        return self._records[issn]


class _FakeCrossrefClient:
    def __init__(self, records, missing):
        self.journals = _FakeJournals(records, missing)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


@requires_db
async def test_crossref_pool_deal_and_vouched(db):
    """The pool takes deal journals plus vouched ones; unvouched journals
    with no works stay out, and least-recently-fetched rows come first."""
    db.add_all(
        [
            journal_factory("1111-1111", listed_in=None),
            journal_factory("2222-2222", listed_in=None, in_scimago=True),
            journal_factory("3333-3333", listed_in=None),
        ]
    )
    from journal_browser.models import Deal, DealJournal

    deal = Deal()
    db.add(deal)
    await db.flush()
    db.add(DealJournal(deal_id=deal.id, issn="3333-3333", issn_l="3333-3333", source="jct"))
    await db.commit()
    pool = set((await db.execute(pool_query().limit(50))).scalars())
    # 1111-1111 carries no curated listing and no deal, so it stays out;
    # the Scimago journal and the deal journal come in.
    assert {"2222-2222", "3333-3333"} <= pool
    assert "1111-1111" not in pool
    await db.execute(
        cast(Table, Journal.__table__)
        .update()
        .where(Journal.__table__.c.issn_l == "2222-2222")
        .values(crossref_harvested_at=datetime.now(UTC))
    )
    await db.commit()
    ordered = list((await db.execute(pool_query().limit(1))).scalars())
    assert ordered != ["2222-2222"]  # harvested last run sorts behind


@requires_db
async def test_crossref_harvest_404_stamps_without_data(db, monkeypatch):
    """A record lands as data + payload; a Crossref 404 stamps the
    timestamp and leaves the data columns NULL."""
    db.add_all([journal_factory("4444-4444"), journal_factory("5555-5555")])
    await db.commit()
    records = {"4444-4444": _FakeJournalModel([(2024, 10), (2025, 12)], {"licenses": 1.0})}
    missing = {"5555-5555"}
    monkeypatch.setattr(
        "bibliofabric.crossref.CrossrefClient",
        lambda *a, **kw: _FakeCrossrefClient(records, missing),
    )
    stats = await harvest_crossref_journals(db, limit=100)
    assert stats["journals"] == 2 and stats["records"] == 1 and stats["not_found"] == 1
    rows = {j.issn_l: j for j in (await db.execute(select(Journal))).scalars()}
    good = rows["4444-4444"]
    assert good.crossref_dois_by_year == {"2024": 10, "2025": 12}
    assert good.crossref_coverage == {"licenses": 1.0}
    assert good.crossref_harvested_at is not None
    unknown = rows["5555-5555"]
    assert unknown.crossref_dois_by_year is None
    assert unknown.crossref_coverage is None
    assert unknown.crossref_harvested_at is not None


# ── LTWA abbreviations ────────────────────────────────────────────────────


@requires_db
async def test_ltwa_recompute_writes_and_clears(db, monkeypatch):
    """A full recompute writes changed short titles, keeps unchanged rows,
    and clears rows whose title no longer abbreviates."""
    db.add_all(
        [
            journal_factory("6666-6666", title="Physical Review Letters"),
            journal_factory("7777-7777", title="of the and", short_title="Old Abbrev"),
            journal_factory(
                "8888-8888",
                title="Journal of Physical Review of Letters",
                short_title="Stale Title",
            ),
            journal_factory("9999-9998", title="Nature"),
        ]
    )
    await db.commit()

    async def _entries() -> list[Any]:
        return ENTRIES

    monkeypatch.setattr("journal_browser.harvest.ltwa_abbrevs.fetch_entries", _entries)
    stats = await harvest_ltwa_abbrevs(db)
    # Phys. Rev. Lett. lands, the stale title recomputes, Nature (one
    # word) fills from None, and the dropped-word title clears.
    assert stats["abbreviated"] == 3 and stats["cleared"] == 1
    rows = {j.issn_l: j for j in (await db.execute(select(Journal))).scalars()}
    assert rows["6666-6666"].short_title == "Phys. Rev. Lett."
    assert rows["8888-8888"].short_title == "J. Phys. Rev. Lett."
    assert rows["7777-7777"].short_title is None
    assert rows["9999-9998"].short_title == "Nature"


@requires_db
async def test_doaj_row_without_lists_stores_sql_null(db):
    """A DOAJ row with no licenses or preservation services stores SQL NULL.
    A JSON null scalar made jsonb_array_length fail in the journal search,
    which answered every request with HTTP 500 on live (2026-11-30)."""
    from journal_browser.harvest.doaj import _BATCH_COLUMNS, _apply_batch, issn_index

    db.add(journal_factory("5555-5555", title="Bare DOAJ Journal"))
    await db.commit()
    fields = {
        "issns": ["5555-5555"],
        "has_apc": False,
        "apc_max": None,
        "apc_currency": None,
        "homepage_url": None,
        "licenses": None,
        "persistence": [],
        "languages": None,
        "subjects": [],
        "oa_start": None,
        "boai": None,
        "review_process": None,
        "principles": None,
    }
    rows = list((await db.execute(select(*_BATCH_COLUMNS))).all())
    assert await _apply_batch(db, issn_index([(fields, {})]), rows) == (1, 0, 1)
    await db.commit()
    types = (
        await db.execute(
            text(
                "SELECT jsonb_typeof(doaj_licenses), jsonb_typeof(doaj_persistence),"
                " jsonb_typeof(doaj_languages), jsonb_typeof(doaj_subjects)"
                " FROM journals WHERE issn_l = '5555-5555'"
            )
        )
    ).one()
    assert tuple(types) == (None, None, None, None)
