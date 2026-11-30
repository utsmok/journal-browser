"""Europe PMC full-text sweep: the batched DOI lookup and the rows it stores."""

import re
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from conftest import requires_db
from journal_browser.harvest import work_fulltext as module
from journal_browser.models import HarvestRun, Journal, Work, WorkFullText

ISSN = "1234-5678"


def _article(doi, pmcid=None, pmid=None, in_epmc=True):
    """A Europe PMC record as the client returns it: attribute access
    plus ``model_dump``. ``doi=None`` is the PMC record that prints no
    DOI (about one hit in eight)."""
    return SimpleNamespace(
        doi=doi,
        pmcid=pmcid,
        pmid=pmid,
        in_epmc=in_epmc,
        is_open_access="Y" if in_epmc else None,
        model_dump=lambda mode="json": {"doi": doi, "pmcid": pmcid},
    )


class FakeArticles:
    """Answers the harvest's query shapes from a record list.

    ``owner`` maps a DOI-less record's PMCID to the DOI it answers, the
    fact only the Europe PMC index knows. ``stray`` records come back
    with every DOI query. ``fail_on`` makes every query that mentions
    one of these DOIs raise. ``total_floor`` inflates ``hitCount`` to cut
    a page short.
    """

    def __init__(self, records, *, owner=None, stray=(), fail_on=(), total_floor=0):
        self.records = records
        self.owner = owner or {}
        self.stray = {id(r) for r in stray}
        self.fail_on = set(fail_on)
        self.total_floor = total_floor
        self.queries: list[str] = []

    def _hit(self, record, dois):
        printed = record.doi.lower() if isinstance(record.doi, str) and record.doi else None
        return printed in dois or self.owner.get(record.pmcid) in dois

    async def search(self, *, query, result_type, page_size=None, **_):
        self.queries.append(query)
        dois = set(re.findall(r'DOI:"([^"]+)"', query))
        if dois & self.fail_on:
            raise ConnectionError("Europe PMC is unreachable")
        pmcid = re.match(r"PMCID:(\S+) AND ", query)
        if pmcid:
            record = next((r for r in self.records if r.pmcid == pmcid.group(1)), None)
            hits = [record] if record and self._hit(record, dois) else []
            return SimpleNamespace(results=hits, total=len(hits))
        hits = [r for r in self.records if self._hit(r, dois)]
        hits += [r for r in self.records if len(dois) > 1 and id(r) in self.stray and r not in hits]
        return SimpleNamespace(results=hits, total=max(len(hits), self.total_floor))


def _client(articles):
    return SimpleNamespace(articles=articles)


async def test_lookup_chunk_maps_records_and_resolves_the_doi_less_one():
    named = _article("10.9/A", pmcid="PMC10", pmid="1")
    unnamed = _article(None, pmcid="PMC20", pmid="2")
    second = _article("10.9/b", pmcid="PMC30", pmid="3")
    articles = FakeArticles([named, unnamed, second], owner={"PMC20": "10.9/quiet"})
    chunk = ["10.9/a", "10.9/b", "10.9/quiet", "10.9/miss"]

    found = await module._lookup_chunk(_client(articles), chunk)

    assert set(found) == {"10.9/a", "10.9/b", "10.9/quiet"}
    assert found["10.9/quiet"] is unnamed and found["10.9/a"] is named
    # One batched search, then the halving over the two DOIs without a
    # record: one split and one confirmation.
    assert len(articles.queries) == 3
    assert articles.queries[0].startswith('DOI:"10.9/a" OR DOI:"10.9/b"')


async def test_lookup_chunk_asks_one_by_one_when_the_batch_cannot_be_mapped():
    foreign = _article("10.9/other", pmcid="PMC1")
    named = _article("10.9/a", pmcid="PMC2")
    articles = FakeArticles([foreign, named], stray=[foreign])
    found = await module._lookup_chunk(_client(articles), ["10.9/a", "10.9/miss"])

    assert set(found) == {"10.9/a"}
    assert len(articles.queries) == 3  # the batch, then each DOI on its own


async def test_lookup_chunk_asks_one_by_one_when_the_page_is_cut_off():
    articles = FakeArticles([_article("10.9/a", pmcid="PMC2")], total_floor=500)

    found = await module._lookup_chunk(_client(articles), ["10.9/a", "10.9/miss"])

    assert set(found) == {"10.9/a"}
    assert len(articles.queries) == 3


async def test_lookup_chunk_ignores_a_doi_less_record_of_another_doi():
    """A record that answers none of the asked DOIs is left out; every
    asked DOI keeps the answer its own search would give."""
    unrelated = _article(None, pmcid="PMC9")
    articles = FakeArticles([unrelated], owner={"PMC9": "10.9/elsewhere"}, stray=[unrelated])

    found = await module._lookup_chunk(_client(articles), ["10.9/a", "10.9/b"])

    assert found == {}
    assert len(articles.queries) == 3


async def _seed_works(db, institution_factory, dois):
    ut = await institution_factory(code="ut")
    run = HarvestRun(source="pure", entity_type="works", status="completed", config_fingerprint="t")
    db.add(run)
    await db.flush()
    db.add(Journal(issn_l=ISSN, title="Journal", search_text="journal"))
    for n, doi in enumerate(dois):
        db.add(
            Work(
                institution_id=ut.id,
                pure_uuid=f"w-{n}",
                title=f"Work {n}",
                norm_title=f"work {n}",
                year=2024,
                work_type="article",
                doi_normalized=doi,
                journal_issn_l=ISSN,
                first_seen_run=run.id,
                last_seen_run=run.id,
            )
        )
    await db.commit()
    return ut


def _patch_client(monkeypatch, articles):
    client = SimpleNamespace(articles=articles)

    class FakeEuropePmcClient:
        def __init__(self, **_):
            pass

        async def __aenter__(self):
            return client

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr(module, "EuropePmcClient", FakeEuropePmcClient)
    monkeypatch.setattr(module, "get_settings", lambda: SimpleNamespace(contact_email=None))


@requires_db
async def test_harvest_stores_hits_misses_and_leaves_a_failed_chunk_unstamped(
    db, institution_factory, monkeypatch
):
    dois = ["10.9/ahit", "10.9/miss", "10.9/quiet", "10.9/zdown"]
    await _seed_works(db, institution_factory, dois)
    records = [
        _article("10.9/ahit", pmcid="PMC1", pmid="11"),
        _article(None, pmcid="PMC2", pmid="22"),
    ]
    # The eligible DOIs come sorted, so "zdown" is alone in the second
    # chunk of three, and its request fails.
    articles = FakeArticles(records, owner={"PMC2": "10.9/quiet"}, fail_on={"10.9/zdown"})
    _patch_client(monkeypatch, articles)
    monkeypatch.setattr(module, "SEARCH_CHUNK", 3)

    stats = await module.harvest_work_fulltext(db, limit=10)
    await db.commit()

    rows = {r.doi: r for r in (await db.scalars(select(WorkFullText))).all()}
    assert set(rows) == {"10.9/ahit", "10.9/quiet", "10.9/miss"}
    assert (rows["10.9/ahit"].pmcid, rows["10.9/ahit"].in_epmc) == ("PMC1", True)
    assert (rows["10.9/quiet"].pmcid, rows["10.9/quiet"].in_epmc) == ("PMC2", True)
    assert (rows["10.9/miss"].pmcid, rows["10.9/miss"].in_epmc) == (None, False)
    assert (stats["dois_eligible"], stats["hits"], stats["fetch_errors"]) == (4, 2, 1)
    assert stats["dois_attempted"] == 3


@requires_db
async def test_harvest_resumes_where_the_last_run_stopped(db, institution_factory, monkeypatch):
    """A second run asks only for the DOIs without a fresh row."""
    dois = ["10.9/hit", "10.9/miss"]
    await _seed_works(db, institution_factory, dois)
    articles = FakeArticles([_article("10.9/hit", pmcid="PMC1", pmid="11")])
    _patch_client(monkeypatch, articles)
    await module.harvest_work_fulltext(db, limit=10)
    await db.commit()
    articles.queries.clear()

    stats = await module.harvest_work_fulltext(db, limit=10)
    await db.commit()

    assert stats["dois_eligible"] == 0 and stats["dois_attempted"] == 0
    assert articles.queries == []


@pytest.mark.parametrize("printed", [None, "", 123])
def test_printed_doi_only_trusts_a_string(printed):
    assert module._printed_doi(SimpleNamespace(doi=printed)) is None
    assert module._printed_doi(SimpleNamespace(doi="10.9/X")) == "10.9/x"
