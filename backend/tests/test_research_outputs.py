"""Outcome tests for the research-outputs slice:

- enrich_datacite: the agency split (DataCite fetch vs missing stamp),
  the type/publisher gap fill, and rerun idempotency.
- preprints: the arXiv title gate (real pg_trgm similarity) accepting a
  true match as a candidate and rejecting a near miss, plus the rxiv
  published-article pass.
- research_outputs: the exact creator-ORCID join for DataCite and Zenodo
  records, the Scholix link sweep, and the author profile section.
"""

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from bibliofabric.exceptions import APIError
from jobs import harvest_scholix as scholix_job
from sqlalchemy import select

from conftest import requires_db
from journal_browser.harvest.enrich_datacite import enrich_datacite
from journal_browser.harvest.preprints import backfill_preprints
from journal_browser.harvest.research_outputs import (
    KEPT_ITEM_TYPES,
    _entity_doi,
    _item_type_zenodo,
    _zenodo_creators,
    harvest_research_outputs,
    harvest_scholix_links,
)
from journal_browser.models import (
    Author,
    HarvestRun,
    ResearchOutput,
    ResearchOutputAuthor,
    Work,
    WorkIdentity,
    WorkResearchLink,
)
from journal_browser.services.research_outputs import author_research_outputs


def _run(ut) -> HarvestRun:
    return HarvestRun(
        source="pure", entity_type="works", status="completed", config_fingerprint="t"
    )


def _work(ut, run, pure_uuid: str, **kw) -> Work:
    title = kw.pop("title", f"Work {pure_uuid}")
    return Work(
        institution_id=ut.id,
        pure_uuid=pure_uuid,
        title=title,
        norm_title=title.lower(),
        year=2021,
        work_type=kw.pop("work_type", "info:eu-repo/semantics/article"),
        first_seen_run=run.id,
        last_seen_run=run.id,
        **kw,
    )


async def _identity_rows(db, ut) -> dict[str, WorkIdentity]:
    return {
        row.source_pk: row
        for row in (await db.execute(select(WorkIdentity).where(WorkIdentity.source != "openalex")))
        .scalars()
        .all()
    }


def _fake_datacite_record(doi: str, title: str, type_general: str, publisher):
    record = SimpleNamespace(
        doi=doi,
        title=title,
        resource_type=type_general,
        publisher=publisher,
        publicationYear=2022,
        url=f"https://example.org/{doi}",
        creators=[],
    )
    record.model_dump = lambda mode="json": {"doi": doi, "title": title}
    return record


class _FakeDois:
    def __init__(self, records: dict[str, object]):
        self._records = records
        self.fetched: list[str] = []

    async def get(self, doi: str):
        self.fetched.append(doi)
        return self._records[doi]


class _FakeDataCiteClient:
    def __init__(self, records, mailto=None):
        self.dois = _FakeDois(records)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _FakeDoiClient:
    def __init__(self, agencies: dict[str, str | None], statuses=None, mailto=None):
        self._agencies = agencies
        self._statuses = statuses or {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def agencies(self, dois):
        return [
            SimpleNamespace(
                doi=doi,
                agency=self._agencies.get(doi),
                status=self._statuses.get(doi),
            )
            for doi in dois
        ]


@requires_db
async def test_enrich_datacite_splits_agencies_and_is_idempotent(
    db, institution_factory, monkeypatch
):
    ut = await institution_factory(code="ut")
    run = HarvestRun(source="pure", entity_type="works", status="completed", config_fingerprint="t")
    db.add(run)
    await db.flush()
    works = [
        _work(ut, run, "w-ds", title="A repository dataset", work_type=None),
        _work(ut, run, "w-cr", title="A crossref paper"),
        _work(ut, run, "w-none", title="A deregistered doi"),
        _work(ut, run, "w-bad", title="A malformed doi"),
    ]
    works[0].doi_normalized = "10.1234/ds-1"
    works[1].doi_normalized = "10.1234/cr-1"
    works[2].doi_normalized = "10.1234/gone-1"
    works[3].doi_normalized = "not-a-doi"
    db.add_all(works)
    await db.flush()

    datacite_record = _fake_datacite_record(
        "10.1234/ds-1", "A repository dataset", "Dataset", SimpleNamespace(name="4TU")
    )
    monkeypatch.setattr(
        "bibliofabric.doi.DoiClient",
        lambda mailto=None: _FakeDoiClient(
            agencies={
                "10.1234/ds-1": "DataCite",
                "10.1234/cr-1": "Crossref",
                "10.1234/gone-1": None,
            },
            statuses={"10.1234/gone-1": "DOI does not exist"},
        ),
    )
    monkeypatch.setattr(
        "bibliofabric.datacite.DataCiteClient",
        lambda mailto=None: _FakeDataCiteClient({"10.1234/ds-1": datacite_record}),
    )

    stats = await enrich_datacite(db, ut.id)
    await db.commit()

    assert stats["datacite_hits"] == 1
    assert stats["other_agency"] == 1
    assert stats["unknown_doi"] == 1
    assert stats["dois_rejected"] == 1

    rows = await _identity_rows(db, ut)
    hit = rows["doi:10.1234/ds-1"]
    assert (hit.status, hit.matched_by, hit.confidence) == ("confirmed", "doi", 1.0)
    crossref = rows["doi:10.1234/cr-1"]
    assert (crossref.status, crossref.note) == ("missing", "agency=Crossref")
    gone = rows["doi:10.1234/gone-1"]
    assert gone.status == "missing" and gone.note is not None and "DOI does not exist" in gone.note
    bad = rows["doi:not-a-doi"]
    assert bad.status == "missing" and bad.note == "malformed DOI"

    # Gap fill: Pure left type and publisher NULL, so DataCite fills both.
    await db.refresh(works[0])
    assert works[0].work_type == "dataset"
    assert works[0].publisher == "4TU"

    # A second run selects nothing: every DOI is stamped now.
    stats2 = await enrich_datacite(db, ut.id)
    assert stats2["works"] == 0


@requires_db
async def test_enrich_datacite_closes_a_run_when_nothing_needs_asking(db, institution_factory):
    """A pass that has no DOI left to ask still closes a completed run:
    the freshness table dates the source by its last completed run (the
    `work` part of `datacite` read as overdue, 2026-12-23)."""
    ut = await institution_factory(code="ut")

    stats = await enrich_datacite(db, ut.id)
    await db.commit()

    assert stats["works"] == 0
    runs = (await db.execute(select(HarvestRun).where(HarvestRun.source == "datacite"))).scalars()
    assert [(run.entity_type, run.institution_id, run.status) for run in runs] == [
        ("work", ut.id, "completed")
    ]


def _near_titles():
    return (
        # A true match: arXiv re-typesets the stored title.
        (
            "Lite-Mono: A Lightweight Model for Monocular Depth Estimation",
            "Lite-Mono: A Lightweight Model for Monocular Depth Estimation",
        ),
        # A near miss: same first words, different paper.
        (
            "Lite-Mono: A Lightweight Backbone for Monocular Depth Completion",
            "Lite-Mono: A Lightweight Model for Monocular Depth Estimation",
        ),
    )


@requires_db
async def test_preprints_arxiv_gate_accepts_true_match_rejects_near_miss(
    db, institution_factory, monkeypatch
):
    conn = await db.connection()
    await conn.exec_driver_sql("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    ut = await institution_factory(code="ut")
    run = HarvestRun(source="pure", entity_type="works", status="completed", config_fingerprint="t")
    db.add(run)
    await db.flush()
    exact_title = _near_titles()[0][0]
    works = [
        _work(ut, run, "w-exact", title=exact_title),
        _work(
            ut, run, "w-near", title=exact_title.replace("A Lightweight", "A Very")
        ),  # near miss target
    ]
    for work in works:
        work.work_type = "article"
    db.add_all(works)
    await db.flush()

    class _FakeArxivClient:
        def __init__(self, entry):
            self.query = _FakeQuery(entry)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    class _FakeQuery:
        def __init__(self, entry):
            self._entry = entry

        async def search(self, query=None, page_size=None, **kw):
            # Both searches return the same arXiv entry; only the
            # exact-title work may pass the gate.
            return [self._entry]

    entry = SimpleNamespace(
        title=exact_title,
        doi="10.48550/arxiv.2601.00001",
        arxiv_id="2601.00001",
        journal_ref=None,
    )
    entry.model_dump = lambda mode="json": {"title": exact_title}

    import bibliofabric.arxiv as _arx

    monkeypatch.setattr(_arx, "ArxivClient", lambda mailto=None: _FakeArxivClient(entry))

    stats = await backfill_preprints(db, ut.id)
    await db.commit()

    assert stats["arxiv"]["matched"] == 1
    assert stats["arxiv"]["no_match"] == 1

    rows = {
        row.work_id: row
        for row in (await db.execute(select(WorkIdentity).where(WorkIdentity.source == "arxiv")))
        .scalars()
        .all()
    }
    hit = rows["w-exact"]
    assert (hit.status, hit.matched_by) == ("candidate", "trgm:0.80")
    assert hit.confidence is not None and hit.confidence >= 0.8
    assert hit.note == "published_doi=10.48550/arxiv.2601.00001"
    miss = rows["w-near"]
    assert (miss.status, miss.source_pk) == ("missing", "none:w-near")
    assert "best" in miss.note and miss.confidence is None


@requires_db
async def test_preprints_rxiv_confirms_preprint_and_notes_article(
    db, institution_factory, monkeypatch
):
    ut = await institution_factory(code="ut")
    run = HarvestRun(source="pure", entity_type="works", status="completed", config_fingerprint="t")
    db.add(run)
    await db.flush()
    works = [
        _work(ut, run, "w-pre", title="A biorxiv preprint"),
        _work(ut, run, "w-non", title="An unpublished preprint"),
    ]
    works[0].doi_normalized = "10.1101/2024.01.01.000001"
    works[1].doi_normalized = "10.1101/2024.01.01.000002"
    db.add_all(works)
    await db.flush()

    link = SimpleNamespace(
        preprint="10.1101/2024.01.01.000001",
        published_doi="10.1111/journal.12345",
        published_journal="Journal of Tests",
        published_date="2024-06-01",
    )
    link.model_dump = lambda mode="json": {"preprint": link.preprint}

    class _FakePublished:
        async def by_doi(self, doi, server=None):
            if doi.endswith("000001"):
                if server == "medrxiv":
                    raise RuntimeError("should stay on biorxiv")
                return [link]
            from bibliofabric.exceptions import NotFoundError

            raise NotFoundError(f"no link for {doi}")

    class _FakeRxivClient:
        def __init__(self, *a, **kw):
            self.published = _FakePublished()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr("bibliofabric.rxiv.RxivClient", _FakeRxivClient)

    stats = await backfill_preprints(db, ut.id)
    await db.commit()

    assert stats["rxiv"]["confirmed"] == 1
    assert stats["rxiv"]["unpublished"] == 1
    rows = {
        row.work_id: row
        for row in (await db.execute(select(WorkIdentity).where(WorkIdentity.source == "rxiv")))
        .scalars()
        .all()
    }
    hit = rows["w-pre"]
    assert (hit.status, hit.matched_by, hit.confidence) == ("confirmed", "doi", 1.0)
    assert "published_doi=10.1111/journal.12345" in hit.note
    assert rows["w-non"].status == "missing"


async def _rxiv_with_rejections(db, institution_factory, monkeypatch, errors: dict[str, str]):
    """Works with the DOIs in ``errors`` and a bioRxiv client whose API
    rejects each of them with the given message."""
    ut = await institution_factory(code="ut")
    run = HarvestRun(source="pure", entity_type="works", status="completed", config_fingerprint="t")
    db.add(run)
    await db.flush()
    db.add_all(
        [
            _work(ut, run, f"w-{n}", title=f"Preprint {n}", doi_normalized=doi)
            for n, doi in enumerate(errors, start=1)
        ]
    )
    await db.flush()

    class _FakePublished:
        async def by_doi(self, doi, server=None):
            raise APIError(f"The bioRxiv API rejected the request: '{errors[doi]}'.")

    class _FakeRxivClient:
        def __init__(self):
            self.published = _FakePublished()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr("bibliofabric.rxiv.RxivClient", _FakeRxivClient)
    return ut


@requires_db
async def test_preprints_rxiv_stamps_a_doi_the_api_cannot_read(
    db, institution_factory, monkeypatch
):
    """The API answers 200 with "DOI ... not recognizable" for a DOI its
    database does not know. That is a miss to stamp, so the work is never
    asked again."""
    legacy = "10.1101/lm.054101.125"
    ut = await _rxiv_with_rejections(
        db, institution_factory, monkeypatch, {legacy: f"DOI {legacy} not recognizable"}
    )

    stats = await backfill_preprints(db, ut.id)
    await db.commit()

    assert stats["rxiv"]["unpublished"] == 1
    row = (await db.execute(select(WorkIdentity).where(WorkIdentity.source == "rxiv"))).scalar_one()
    assert (row.status, row.source_pk, row.note) == (
        "missing",
        f"doi:{legacy}",
        "bioRxiv API: DOI not recognizable",
    )


@requires_db
async def test_preprints_rxiv_fails_on_any_other_rejected_request(
    db, institution_factory, monkeypatch
):
    ut = await _rxiv_with_rejections(
        db, institution_factory, monkeypatch, {"10.1101/2024.01.01.000001": "server busy"}
    )

    with pytest.raises(APIError, match="server busy"):
        await backfill_preprints(db, ut.id)


@requires_db
async def test_preprints_two_records_of_one_paper_link_the_preprint_once(
    db, institution_factory, monkeypatch
):
    """Two DOI-less Pure works can be one paper with the same title. The
    preprint keeps one identity row (the unique key on institution, source
    and source_pk), so the second work counts in already_linked instead
    of failing the run."""
    conn = await db.connection()
    await conn.exec_driver_sql("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    ut = await institution_factory(code="ut")
    run = HarvestRun(source="pure", entity_type="works", status="completed", config_fingerprint="t")
    db.add(run)
    await db.flush()
    title = "Lite-Mono: A Lightweight Model for Monocular Depth Estimation"
    db.add_all(
        [
            _work(ut, run, "w-copy-1", title=title, work_type="article"),
            _work(ut, run, "w-copy-2", title=title, work_type="article"),
        ]
    )
    await db.flush()

    entry = SimpleNamespace(title=title, doi="10.48550/arxiv.2601.00001", arxiv_id="2601.00001")
    entry.model_dump = lambda mode="json": {"arxiv_id": entry.arxiv_id}

    class _FakeArxivClient:
        def __init__(self):
            class _Query:
                async def search(self, query=None, page_size=None, **kw):
                    return [entry]

            self.query = _Query()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    import bibliofabric.arxiv as _arx

    monkeypatch.setattr(_arx, "ArxivClient", lambda mailto=None: _FakeArxivClient())

    stats = await backfill_preprints(db, ut.id)
    await db.commit()

    assert (stats["arxiv"]["matched"], stats["arxiv"]["already_linked"]) == (1, 1)
    matched = (
        (await db.execute(select(WorkIdentity.source_pk).where(WorkIdentity.status != "missing")))
        .scalars()
        .all()
    )
    assert matched == ["arxiv:2601.00001"]
    sentinels = (
        (await db.execute(select(WorkIdentity.source_pk).where(WorkIdentity.status == "missing")))
        .scalars()
        .all()
    )
    assert sentinels == ["none:w-copy-2"]


def _async_iter(items):
    async def _gen():
        for item in items:
            yield item

    return _gen()


def test_zenodo_creators_read_real_records():
    """Real Zenodo records (fixtures captured 2026-11-30): most creators
    carry no orcid key, so the model exposes no such attribute; the
    extractor must read it as None instead of crashing the pass."""
    import json
    from pathlib import Path

    from bibliofabric.zenodo import ZenodoRecord

    path = Path(__file__).parent / "fixtures" / "zenodo_records_page.json"
    with open(path) as fh:
        raw_records = json.load(fh)
    records = [ZenodoRecord.model_validate(raw) for raw in raw_records]
    assert len(records) == 25
    flat = [creator for record in records for creator in _zenodo_creators(record)]
    assert len(flat) >= 40
    assert all(set(creator) == {"name", "orcid"} for creator in flat)
    assert any(creator["orcid"] is None for creator in flat)


def test_zenodo_item_type_reads_the_type_field_of_real_records():
    """The legacy Zenodo API sets resource_type.type and leaves id null;
    reading id typed every live record "other", datasets and software
    included, and let papers into the datasets-and-software section."""
    import json
    from collections import Counter
    from pathlib import Path

    from bibliofabric.zenodo import ZenodoRecord

    path = Path(__file__).parent / "fixtures" / "zenodo_records_page.json"
    with open(path) as fh:
        records = [ZenodoRecord.model_validate(raw) for raw in json.load(fh)]
    types = Counter(_item_type_zenodo(record) for record in records)
    assert types == Counter({"other": 21, "software": 3, "dataset": 1})
    assert {"dataset", "software"} == KEPT_ITEM_TYPES


@requires_db
async def test_research_outputs_orcid_join_keeps_only_matching_creators(
    db, institution_factory, monkeypatch
):
    ut = await institution_factory(code="ut", name="Test University of ORCID")
    db.add(
        Author(
            institution_id=ut.id,
            pure_uuid="p-1",
            name="Test Author",
            orcid="0000-0002-1825-0097",
        )
    )
    await db.flush()

    def _creator(orcid_url):
        return SimpleNamespace(
            name="Test Author",
            nameIdentifiers=[
                SimpleNamespace(
                    nameIdentifier=orcid_url, nameIdentifierScheme="ORCID", schemeUri=None
                )
            ],
        )

    datacite_records = [
        _fake_datacite_record(
            "10.5438/match-1", "Matched dataset", "Dataset", SimpleNamespace(name="Zenodo")
        ),
        _fake_datacite_record(
            "10.5438/other-1", "Someone else's dataset", "Dataset", SimpleNamespace(name="Zenodo")
        ),
    ]
    datacite_records[0].creators = [_creator("https://orcid.org/0000-0002-1825-0097")]
    datacite_records[1].creators = [_creator("https://orcid.org/0000-0001-9999-9999")]

    class _FakeDataCiteClient:
        def __init__(self, mailto=None):
            self.dois = SimpleNamespace(iterate=lambda *a, **kw: _async_iter(datacite_records))

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    zenodo_record = SimpleNamespace(
        doi="10.5281/zenodo.100",
        title="Matched zenodo dataset",
        metadata=SimpleNamespace(
            doi=None,
            title="Matched zenodo dataset",
            publication_date="2023-05-01",
            resource_type=SimpleNamespace(id="dataset", title="Dataset", type=None),
            creators=[
                # Real Zenodo records: most creators carry no orcid key,
                # so the model exposes no orcid attribute for them.
                SimpleNamespace(name="No Orcid Colleague", affiliation=None),
                SimpleNamespace(name="Test Author", affiliation=None, orcid="0000-0002-1825-0097"),
            ],
        ),
        links={"self_html": "https://zenodo.org/records/100"},
    )
    zenodo_record.model_dump = lambda mode="json": {"id": 100}

    class _FakeZenodoClient:
        def __init__(self, *a, **kw):
            self.records = SimpleNamespace(iterate=lambda *a, **kw: _async_iter([zenodo_record]))

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr("bibliofabric.datacite.DataCiteClient", _FakeDataCiteClient)
    monkeypatch.setattr("bibliofabric.zenodo.ZenodoClient", _FakeZenodoClient)

    stats = await harvest_research_outputs(db, ut.id, ut.name)
    await db.commit()

    print("RO STATS", stats)
    from journal_browser.models import HarvestRun as _HR

    runs = (await db.execute(select(_HR))).scalars().all()
    print("RUNS", [(r.source, r.entity_type, r.status, r.stats) for r in runs])
    assert stats["datacite"]["kept"] == 1
    assert stats["zenodo"]["kept"] == 1
    outputs = {row.doi: row for row in (await db.execute(select(ResearchOutput))).scalars().all()}
    assert set(outputs) == {"10.5438/match-1", "10.5281/zenodo.100"}
    assert outputs["10.5438/match-1"].source == "datacite"
    assert outputs["10.5438/match-1"].item_type == "dataset"
    assert outputs["10.5281/zenodo.100"].source == "zenodo"
    assert outputs["10.5281/zenodo.100"].publication_year == 2023
    edges = (await db.execute(select(ResearchOutputAuthor))).scalars().all()
    assert len(edges) == 2
    assert all(edge.author_pure_uuid == "p-1" for edge in edges)


def test_entity_doi_normalizes_resolver_urls_and_prefixes():
    from bibliofabric.openaire.models import ScholixEntity

    entity = ScholixEntity.model_validate(
        {
            "Identifier": [
                {"ID": "https://doi.org/10.1234/DSX.9", "IDScheme": "doi"},
            ],
            "Title": "T",
        }
    )
    assert _entity_doi(entity) == "10.1234/dsx.9"
    entity2 = ScholixEntity.model_validate(
        {"Identifier": [{"ID": "doi:10.1234/Y.2", "IDScheme": "doi"}], "Title": "T"}
    )
    assert _entity_doi(entity2) == "10.1234/y.2"
    entity3 = ScholixEntity.model_validate(
        {"Identifier": [{"ID": "https://zenodo.org/record/1", "IDScheme": "url"}], "Title": "T"}
    )
    assert _entity_doi(entity3) is None


@requires_db
async def test_scholix_links_store_datasets_and_stamp_works(db, institution_factory, monkeypatch):
    ut = await institution_factory(code="ut")
    run = HarvestRun(source="pure", entity_type="works", status="completed", config_fingerprint="t")
    db.add(run)
    await db.flush()
    work = _work(ut, run, "w-1", title="A paper with data")
    work.doi_normalized = "10.1000/w-1"
    db.add(work)
    await db.flush()

    # Build real ScholixEntity objects so _entity_doi reads
    # ScholixIdentifier fields, and a resolver-URL ID on the dataset to
    # prove the normalizer runs.
    from bibliofabric.openaire.models import ScholixEntity

    def _entity(type_: str, doi: str | None):
        identifiers = [{"ID": doi, "IDScheme": "doi"}] if doi else []
        return ScholixEntity.model_validate(
            {
                "Identifier": identifiers,
                "Type": type_,
                "Title": "Linked dataset",
                "PublicationDate": "2022-01-01",
                "Publisher": [{"Name": "Dataverse"}],
                "Creator": [],
            }
        )

    def _link(target: ScholixEntity, relation: str):
        link = SimpleNamespace(target=target, relationship_type=SimpleNamespace(name=relation))
        link.model_dump = lambda mode="json": {"target": target.type}
        return link

    # The live API answers lower-case types and filters by targetType; the
    # first live run matched nothing because the code compared "Dataset".
    links = [
        _link(_entity("dataset", "https://doi.org/10.1234/DS-1"), "IsSupplementTo"),
        _link(_entity("publication", "10.1234/pub-1"), "References"),
        _link(_entity("software", None), "IsSupplementTo"),
    ]
    asked_types: list[str] = []

    class _FakeScholix:
        def iterate(self, filters=None, limit=None, **kw):
            assert filters is not None and filters.source_pid == "10.1000/w-1"  # bare DOI only
            wanted = (filters.target_type or "").lower()
            asked_types.append(wanted)
            return _async_iter([link for link in links if link.target.type == wanted])

    class _FakeOpenAireClient:
        def __init__(self, *a, **kw):
            self.scholix = _FakeScholix()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr("bibliofabric.openaire.OpenAireClient", _FakeOpenAireClient)

    stats = await harvest_scholix_links(db, ut.id)
    await db.commit()

    assert stats["links"] == 1
    assert stats["targets"] == 1
    assert stats["without_doi_target"] == 1
    output = (
        await db.execute(select(ResearchOutput).where(ResearchOutput.doi == "10.1234/ds-1"))
    ).scalar_one()
    assert (output.source, output.item_type) == ("scholix", "dataset")
    assert output.publisher == "Dataverse"
    edge = (await db.execute(select(WorkResearchLink))).scalar_one()
    assert (edge.work_pure_uuid, edge.relation) == ("w-1", "IsSupplementTo")
    await db.refresh(work)
    assert work.scholix_checked_at is not None

    # Idempotent: the stamp keeps the DOI out of the next run.
    stats2 = await harvest_scholix_links(db, ut.id)
    assert stats2["works"] == 0


@requires_db
async def test_scholix_target_joins_its_confirmed_creator_to_the_author_section(
    db, institution_factory, monkeypatch
):
    ut = await institution_factory(code="ut")
    run = _run(ut)
    db.add(run)
    await db.flush()
    confirmed = Author(
        institution_id=ut.id,
        pure_uuid="p-confirmed",
        name="Confirmed Creator",
        orcid="https://orcid.org/0000-0002-1825-0097",
    )
    inferred_only = Author(
        institution_id=ut.id,
        pure_uuid="p-inferred",
        name="Inferred Creator",
        orcid="0000-0002-1825-0098",
    )
    work = _work(ut, run, "w-1", title="A paper with data")
    work.doi_normalized = "10.1000/w-1"
    db.add_all([confirmed, inferred_only, work])
    await db.flush()

    from bibliofabric.openaire.models import ScholixEntity

    target = ScholixEntity.model_validate(
        {
            "Identifier": [{"ID": "10.1234/ds-1", "IDScheme": "doi"}],
            "Type": "dataset",
            "Title": "Linked dataset",
            "PublicationDate": "2022-01-01",
            "Publisher": [],
            # OpenAIRE marks an ORCID it inferred from co-authorship as
            # orcid_pending; only a confirmed one may match an author.
            "Creator": [
                {
                    "Name": "Confirmed Creator",
                    "Identifier": [
                        {"ID": "https://orcid.org/0000-0002-1825-0097", "IDScheme": "orcid"}
                    ],
                },
                {
                    "Name": "Inferred Creator",
                    "Identifier": [{"ID": "0000-0002-1825-0098", "IDScheme": "orcid_pending"}],
                },
            ],
        }
    )
    link = SimpleNamespace(target=target, relationship_type=SimpleNamespace(name="IsSupplementTo"))
    link.model_dump = lambda mode="json": {"target": "dataset"}

    class _FakeScholix:
        def iterate(self, filters=None, limit=None, **kw):
            assert filters is not None
            wanted = (filters.target_type or "").lower()
            return _async_iter([link] if wanted == "dataset" else [])

    class _FakeOpenAireClient:
        def __init__(self, *a, **kw):
            self.scholix = _FakeScholix()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr("bibliofabric.openaire.OpenAireClient", _FakeOpenAireClient)

    stats = await harvest_scholix_links(db, ut.id)
    await db.commit()

    assert stats["author_edges"] == 1
    output = (
        await db.execute(select(ResearchOutput).where(ResearchOutput.doi == "10.1234/ds-1"))
    ).scalar_one()
    assert [creator["orcid"] for creator in output.creators] == [
        "https://orcid.org/0000-0002-1825-0097",
        None,
    ]
    edges = (await db.execute(select(ResearchOutputAuthor))).scalars().all()
    assert [(edge.author_pure_uuid, edge.orcid) for edge in edges] == [
        ("p-confirmed", "0000-0002-1825-0097")
    ]

    # The author's section lists the record with the work it belongs to;
    # the author whose ORCID OpenAIRE only inferred gets nothing.
    section = await author_research_outputs(db, ut, "p-confirmed")
    assert [(row["doi"], [w["pure_uuid"] for w in row["works"]]) for row in section] == [
        ("10.1234/ds-1", ["w-1"])
    ]
    assert await author_research_outputs(db, ut, "p-inferred") == []


@requires_db
async def test_scholix_job_without_institution_sweeps_every_hosted_institution(
    db, institution_factory, capsys, monkeypatch
):
    """The nightly wave runs jobs/harvest_scholix.py without --institution.
    That default once fell back to the env home institution, so the second
    hosted institution was never asked."""
    await institution_factory(code="ut")
    await institution_factory(code="rug")
    await db.commit()

    asked: list[int] = []

    async def _record(session, institution_id, limit=None):
        asked.append(institution_id)
        return {"works": 0}

    monkeypatch.setattr(scholix_job, "harvest_scholix_links", _record)
    await scholix_job.main()

    assert len(set(asked)) == 2
    assert set(json.loads(capsys.readouterr().out)) == {"ut", "rug"}


@requires_db
async def test_scholix_rechecks_works_whose_check_is_older_than_the_ttl(
    db, institution_factory, monkeypatch
):
    ut = await institution_factory(code="ut")
    run = _run(ut)
    db.add(run)
    await db.flush()
    never = _work(ut, run, "w-never", title="Never asked")
    never.doi_normalized = "10.1000/never"
    older = _work(ut, run, "w-older", title="Asked three years ago")
    older.doi_normalized = "10.1000/older"
    older.scholix_checked_at = datetime.now(UTC) - timedelta(days=3 * 365)
    old = _work(ut, run, "w-old", title="Asked two years ago")
    old.doi_normalized = "10.1000/old"
    old.scholix_checked_at = datetime.now(UTC) - timedelta(days=2 * 365)
    recent = _work(ut, run, "w-recent", title="Asked last week")
    recent.doi_normalized = "10.1000/recent"
    recent.scholix_checked_at = datetime.now(UTC) - timedelta(days=7)
    no_doi = _work(ut, run, "w-no-doi", title="No DOI, asked two years ago")
    no_doi.scholix_checked_at = datetime.now(UTC) - timedelta(days=2 * 365)
    db.add_all([never, older, old, recent, no_doi])
    await db.flush()
    recent_stamp = recent.scholix_checked_at

    asked: list[str] = []

    class _FakeScholix:
        def iterate(self, filters=None, limit=None, **kw):
            assert filters is not None
            # One request per target type; count each work once.
            if not asked or asked[-1] != filters.source_pid:
                asked.append(filters.source_pid)
            return _async_iter([])

    class _FakeOpenAireClient:
        def __init__(self, *a, **kw):
            self.scholix = _FakeScholix()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr("bibliofabric.openaire.OpenAireClient", _FakeOpenAireClient)

    # A capped run spends its budget on never-checked works first, then on
    # the oldest check.
    stats = await harvest_scholix_links(db, ut.id, limit=2)
    await db.commit()
    assert (stats["works"], asked) == (2, ["10.1000/never", "10.1000/older"])

    # The two stamped works are out; the two-year-old check is still due.
    # A week-old stamp and a work without a DOI stay out.
    stats = await harvest_scholix_links(db, ut.id)
    await db.commit()
    assert (stats["works"], asked) == (1, ["10.1000/never", "10.1000/older", "10.1000/old"])
    await db.refresh(recent)
    assert recent.scholix_checked_at == recent_stamp


@requires_db
async def test_author_profile_carries_research_outputs_section(db, client, institution_factory):
    ut = await institution_factory(code="ut")
    run = HarvestRun(source="pure", entity_type="works", status="completed", config_fingerprint="t")
    db.add(run)
    await db.flush()
    db.add(
        Author(
            institution_id=ut.id,
            pure_uuid="p-1",
            name="Test Author",
            orcid="0000-0002-1825-0097",
        )
    )
    db.add(
        ResearchOutput(
            doi="10.1234/ds-9",
            source="datacite",
            item_type="dataset",
            title="Profile dataset",
            publisher="4TU",
            publication_year=2022,
        )
    )
    db.add(
        ResearchOutputAuthor(
            institution_id=ut.id,
            output_doi="10.1234/ds-9",
            author_pure_uuid="p-1",
            orcid="0000-0002-1825-0097",
        )
    )
    work = _work(ut, run, "w-9", title="The paper using it")
    work.doi_normalized = "10.1000/w-9"
    db.add(work)
    await db.flush()
    db.add(
        WorkResearchLink(
            institution_id=ut.id,
            work_pure_uuid="w-9",
            output_doi="10.1234/ds-9",
            relation="IsSupplementTo",
        )
    )
    await db.commit()

    r = await client.get("/api/v1/ut/authors/p-1")
    assert r.status_code == 200, r.text
    section = r.json()["research_outputs"]
    assert len(section) == 1
    row = section[0]
    assert (row["doi"], row["source"], row["item_type"]) == ("10.1234/ds-9", "datacite", "dataset")
    assert [w["pure_uuid"] for w in row["works"]] == ["w-9"]
