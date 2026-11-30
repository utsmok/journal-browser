"""Work-signal slice: citation formatting, Crossref notice extraction,
the works-tab signal fields, and the copy-citation endpoint cache."""

from datetime import UTC, datetime
from types import SimpleNamespace

from sqlalchemy import select

from conftest import requires_db
from journal_browser.harvest.work_retractions import agreement_of, notice_doi_of
from journal_browser.models import (
    HarvestRun,
    Journal,
    OpenalexWork,
    Work,
    WorkCitationCount,
    WorkFullText,
    WorkRetraction,
)
from journal_browser.services import citation_format
from journal_browser.services.citation_format import format_apa, format_bibtex
from journal_browser.services.detail_enrichment import (
    institution_metrics,
    list_works,
)

ISSN = "3344-5566"

FULL_CSL = {
    "id": "https://doi.org/10.5/full",
    "type": "article-journal",
    "DOI": "10.5/full",
    "title": "A Study of Things",
    "container-title": "Journal of Things",
    "volume": "12",
    "issue": "3",
    "page": "100-110",
    "publisher": "Thing Press",
    "issued": {"date-parts": [[2021]]},
    "author": [
        {"family": "Jansen", "given": "Anna B."},
        {"family": "de Vries", "given": "Kees"},
        {"literal": "Thing Collective"},
    ],
}

MINIMAL_CSL = {"DOI": "10.5/bare", "type": "article-journal"}


def test_format_apa_full():
    text = format_apa(FULL_CSL, "10.5/full")
    assert text == (
        "Jansen, A. B., de Vries, K. & Thing Collective (2021). "
        "A Study of Things. Journal of Things, 12, (3), 100-110. "
        "https://doi.org/10.5/full"
    )


def test_format_apa_skips_missing_fields():
    assert format_apa(MINIMAL_CSL, "10.5/bare") == "https://doi.org/10.5/bare"


def test_format_apa_handles_missing_year_and_authors():
    csl = dict(MINIMAL_CSL, title="Lone Title")
    assert format_apa(csl, "10.5/bare") == ("Lone Title. https://doi.org/10.5/bare")


def test_format_bibtex_article():
    text = format_bibtex(FULL_CSL, "10.5/full")
    assert text.startswith("@article{jansen2021astudyoft,")
    assert "author = {Jansen, Anna B. and de Vries, Kees and Thing Collective}" in text
    assert "journal = {Journal of Things}" in text
    assert "number = {3}" in text
    assert "doi = {10.5/full}" in text


def test_format_bibtex_minimal_still_renders():
    text = format_bibtex(MINIMAL_CSL, "10.5/bare")
    assert text.startswith("@article{unknown,")
    assert "doi = {10.5/bare}" in text


def test_notice_doi_prefers_the_publisher_entry():
    publisher = SimpleNamespace(doi="10.1000/notice", source="crossmark")
    watch = SimpleNamespace(doi="10.1000/watch", source="retraction-watch")
    assert notice_doi_of(SimpleNamespace(retractions=[watch, publisher])) == "10.1000/notice"
    assert notice_doi_of(SimpleNamespace(retractions=[watch])) == "10.1000/watch"
    assert notice_doi_of(SimpleNamespace(retractions=[])) is None


def test_agreement_of_maps_crossref_answers():
    assert agreement_of(True) == "confirmed"
    assert agreement_of(False) == "openalex_only"
    assert agreement_of(None) == "crossref_missing"


async def _seed(db, institution_factory):
    ut = await institution_factory(code="ut")
    run = HarvestRun(source="pure", entity_type="works", status="completed", config_fingerprint="t")
    db.add(run)
    await db.flush()
    db.add(Journal(issn_l=ISSN, title=f"Journal {ISSN}", search_text=f"Journal {ISSN}"))
    db.add_all(
        [
            # In the OpenAlex store: its OpenAlex count serves untouched.
            Work(
                institution_id=ut.id,
                pure_uuid="w-store",
                title="Stored Work",
                norm_title="stored work",
                year=2022,
                work_type="article",
                doi_normalized="10.9/stored",
                journal_issn_l=ISSN,
                first_seen_run=run.id,
                last_seen_run=run.id,
            ),
            # No store row: the OpenCitations count must serve, labeled.
            Work(
                institution_id=ut.id,
                pure_uuid="w-miss",
                title="Missed Work",
                norm_title="missed work",
                year=2023,
                work_type="article",
                doi_normalized="10.9/missed",
                journal_issn_l=ISSN,
                first_seen_run=run.id,
                last_seen_run=run.id,
            ),
            OpenalexWork(
                institution_id=ut.id,
                w_id="W1",
                doi_normalized="10.9/stored",
                title="Stored Work",
                year=2022,
                work_type="article",
                venue_issn_l=ISSN,
                venue_name="Widget Press Journal",
                cited_by_count=7,
                is_retracted=True,
                source="works_stats",
            ),
        ]
    )
    db.add_all(
        [
            WorkCitationCount(doi="10.9/missed", citation_count=5),
            WorkRetraction(
                doi="10.9/stored",
                openalex_is_retracted=True,
                crossref_is_retracted=True,
                notice_doi="10.9/notice",
                agreement="confirmed",
            ),
            WorkFullText(doi="10.9/missed", pmcid="PMC9", in_epmc=True),
            WorkFullText(doi="10.9/unheld", pmcid="PMC8", in_epmc=False),
        ]
    )
    await db.commit()
    return ut


@requires_db
async def test_list_works_carries_signals(db, institution_factory):
    """Store rows keep their OpenAlex count labeled openalex; rows the
    store misses serve the OpenCitations count, the Europe PMC link, and
    never blend the two; retraction notices ride the flagged rows."""
    ut = await _seed(db, institution_factory)
    page = await list_works(db, ISSN, ut, page=1, page_size=50)
    items = {i["title"]: i for i in page["items"]}
    stored = items["Stored Work"]
    assert stored["cited_by_count"] == 7
    assert stored["citation_count_source"] == "openalex"
    assert stored["citation_count_opencitations"] is None
    assert stored["retraction_notice_doi"] == "10.9/notice"
    assert stored["retraction_crossref"] is True
    assert stored["pmcid"] is None
    missed = items["Missed Work"]
    assert missed["cited_by_count"] == 5
    assert missed["citation_count_source"] == "opencitations"
    assert missed["citation_count_opencitations"] == 5
    assert missed["pmcid"] == "PMC9"
    assert missed["in_openalex"] is False


@requires_db
async def test_metrics_count_crossref_confirmed_retractions(db, institution_factory):
    ut = await _seed(db, institution_factory)
    metrics = await institution_metrics(db, ISSN, ut)
    assert metrics["retracted"] == 1
    assert metrics["retracted_crossref"] == 1


@requires_db
async def test_work_fulltext_misses_stay_hidden(db, institution_factory):
    """A row with in_epmc false (Europe PMC holds no copy) never yields
    a PMCID, even when one is present."""
    ut = await _seed(db, institution_factory)
    row = await db.scalar(select(WorkFullText).where(WorkFullText.doi == "10.9/unheld"))
    assert row is not None and row.in_epmc is False
    page = await list_works(db, ISSN, ut, page=1, page_size=50)
    assert all(i["pmcid"] != "PMC8" for i in page["items"])


@requires_db
async def test_citation_endpoint_caches(client, db, institution_factory, monkeypatch):
    """The endpoint serves unknown DOIs 404, renders through the cached
    service (one fake doi.org fetch), and answers again from the cache
    without a second fetch."""
    await _seed(db, institution_factory)
    calls = {"n": 0}

    async def fake_citation_for_doi(session, doi, style, *, ttl_days=90):
        if doi == "10.9/unknown":
            return None
        calls["n"] += 1
        rendered = "Jansen, A. (2021). X. https://doi.org/10.9/stored"
        from journal_browser.models import WorkCitationFormat

        db.add(
            WorkCitationFormat(
                doi=doi,
                style=style,
                citation=rendered,
                csl={"DOI": doi},
                fetched_at=datetime.now(UTC),
            )
        )
        await db.commit()
        return rendered

    monkeypatch.setattr(citation_format, "citation_for_doi", fake_citation_for_doi)

    r = await client.get("/api/v1/ut/works/citation", params={"doi": "10.9/stored"})
    assert r.status_code == 200
    body = r.json()
    assert body["citation"].startswith("Jansen")
    assert body["source"] == "doi.org"
    assert body["style"] == "apa"

    r = await client.get(
        "/api/v1/ut/works/citation", params={"doi": "10.9/stored", "style": "bibtex"}
    )
    assert r.status_code == 200
    assert calls["n"] == 2

    # Unknown to doi.org: the service answers None -> 404.
    r = await client.get("/api/v1/ut/works/citation", params={"doi": "10.9/unknown"})
    assert r.status_code == 404

    # A DOI outside the institution's works and store: 404, no fetch.
    r = await client.get("/api/v1/ut/works/citation", params={"doi": "10.9/foreign"})
    assert r.status_code == 404
    assert calls["n"] == 2


@requires_db
async def test_citation_cache_answers_fresh_rows(client, db, institution_factory):
    """A fresh work_citation_cache row answers without touching doi.org."""
    await _seed(db, institution_factory)
    from journal_browser.models import WorkCitationFormat

    db.add(
        WorkCitationFormat(
            doi="10.9/stored",
            style="apa",
            citation="Cached line.",
            csl={"DOI": "10.9/stored"},
            fetched_at=datetime.now(UTC),
        )
    )
    await db.commit()
    r = await client.get("/api/v1/ut/works/citation", params={"doi": "10.9/stored"})
    assert r.status_code == 200
    assert r.json()["citation"] == "Cached line."
