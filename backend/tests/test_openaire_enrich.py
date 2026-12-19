"""The per-DOI OpenAIRE enrichment sweep -> openaire_enriched."""

from datetime import UTC, datetime, timedelta

from bibliofabric.openaire.models.research_product import Instance, ResearchProduct
from sqlalchemy import func, select, update

from conftest import journal_factory, requires_db
from journal_browser.harvest.openaire_enrich import _upsert, harvest_openaire_enrich
from journal_browser.models import (
    HarvestRun,
    OpenaireEnriched,
    SourceRecord,
    Work,
    WorkIdentity,
)
from journal_browser.services.detail_enrichment import _enriched_block, _enriched_by_doi

ABSTRACT = (
    "A long enough abstract describing the enrichment test work nicely, well "
    "beyond the forty-character floor."
)


def _stub_client(products: dict[str, ResearchProduct]):
    seen: list[list[str]] = []

    class StubClient:
        def __init__(self, *, mailto=None):
            self.research_products = self

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return None

        async def batch_get_by_doi(self, dois, **kw):
            seen.append(list(dois))
            return {doi: p for doi, p in products.items() if doi in dois}

    return StubClient, seen


def _product(doi: str) -> ResearchProduct:
    return ResearchProduct(
        **{
            "id": "oa-enrich-1",
            "mainTitle": "Enriched work",
            "descriptions": ["Sin resumen", ABSTRACT],
            "instances": [Instance(**{"license": "cc-by-4.0"})],
            "pids": [],
        }
    )


async def _seed(db, institution_factory):
    inst = await institution_factory(code="ut")
    db.add(journal_factory("1234-5678"))
    run = HarvestRun(source="pure", entity_type="works", config_fingerprint="t")
    db.add(run)
    await db.flush()
    for uuid, doi in (("pw1", "10.9999/enrich"), ("pw2", "10.9999/confirmed")):
        db.add(
            Work(
                institution_id=inst.id,
                pure_uuid=uuid,
                doi_normalized=doi,
                title=f"Work {uuid}",
                norm_title=f"work {uuid}",
                year=2021,
                journal_issn_l="1234-5678",
                first_seen_run=run.id,
                last_seen_run=run.id,
            )
        )
    await db.flush()
    db.add(
        WorkIdentity(
            institution_id=inst.id,
            source="openaire",
            source_pk="oa-1",
            work_id="pw2",
            matched_by="doi",
            confidence=1.0,
            status="confirmed",
        )
    )
    await db.commit()
    return inst


@requires_db
async def test_enrich_upsert_and_served(db, institution_factory, client, monkeypatch):
    inst = await _seed(db, institution_factory)
    products = {"10.9999/enrich": _product("10.9999/enrich")}
    stub, seen = _stub_client(products)
    monkeypatch.setattr("journal_browser.harvest.openaire_enrich.OpenAireClient", stub)

    stats = await harvest_openaire_enrich(db, inst)
    await db.commit()
    # Only the unconfirmed-identity DOI goes out.
    assert stats["dois_eligible"] == 1 and seen == [["10.9999/enrich"]]
    assert stats["rows_upserted"] == 1 and stats["abstracts"] == 1
    row = (await db.scalars(select(OpenaireEnriched))).one()
    assert row.doi == "10.9999/enrich"
    assert row.source_pk == "oa-enrich-1"
    assert row.abstract == ABSTRACT
    assert row.license == "cc-by-4.0"

    # The verbatim payload landed in source_records.
    n = (
        await db.execute(
            select(func.count()).where(
                SourceRecord.source == "openaire",
                SourceRecord.entity_type == "work",
                SourceRecord.source_pk == "oa-enrich-1",
            )
        )
    ).scalar_one()
    assert n == 1

    # The unconfirmed work serves the enrichment block; the confirmed one
    # has no facts row and serves none.
    r = await client.get("/api/v1/ut/journals/1234-5678/works")
    assert r.status_code == 200
    blocks = {i["title"]: i["openaire"] for i in r.json()["items"]}
    assert blocks["Work pw1"]["abstract"] == ABSTRACT
    assert blocks["Work pw1"]["license"] == "cc-by-4.0"
    assert blocks["Work pw2"] is None

    # Fresh rows skip the DOI on the next run.
    stats = await harvest_openaire_enrich(db, inst)
    await db.commit()
    assert stats["dois_eligible"] == 0


@requires_db
async def test_enrich_upsert_empty_batch_is_noop(db):
    assert await _upsert(db, []) == 0


@requires_db
async def test_enrich_miss_sentinel_rests_upgrades_and_is_hidden(
    db, institution_factory, client, monkeypatch
):
    inst = await _seed(db, institution_factory)
    db.add(
        Work(
            institution_id=inst.id,
            pure_uuid="pw3",
            doi_normalized="10.9999/miss",
            title="Work pw3",
            norm_title="work pw3",
            year=2021,
            journal_issn_l="1234-5678",
            first_seen_run=(await db.scalars(select(HarvestRun))).one().id,
            last_seen_run=(await db.scalars(select(HarvestRun))).one().id,
        )
    )
    await db.commit()

    # First run: one hit, one miss.
    stub_miss, seen_miss = _stub_client({"10.9999/enrich": _product("10.9999/enrich")})
    monkeypatch.setattr("journal_browser.harvest.openaire_enrich.OpenAireClient", stub_miss)
    stats = await harvest_openaire_enrich(db, inst)
    await db.commit()
    assert stats["dois_eligible"] == 2
    assert stats["dois_attempted"] == 2
    assert stats["rows_upserted"] == 2
    assert stats["missing"] == 1
    assert seen_miss == [["10.9999/enrich", "10.9999/miss"]]

    rows = {r.doi: r for r in (await db.scalars(select(OpenaireEnriched))).all()}
    assert rows["10.9999/miss"].source_pk is None
    assert rows["10.9999/miss"].abstract is None
    assert rows["10.9999/miss"].license is None

    # No source_records row written for the miss.
    sr_count = (
        await db.execute(
            select(func.count()).where(
                SourceRecord.source == "openaire",
                SourceRecord.entity_type == "work",
            )
        )
    ).scalar_one()
    assert sr_count == 1

    # Detail enrichment hides the miss sentinel (returns None, not an empty block).
    assert _enriched_block(rows["10.9999/miss"]) is None
    enriched = await _enriched_by_doi(
        db, ["https://doi.org/10.9999/enrich", "https://doi.org/10.9999/miss"]
    )
    assert set(enriched.keys()) == {"https://doi.org/10.9999/enrich"}

    r = await client.get("/api/v1/ut/journals/1234-5678/works")
    assert r.status_code == 200
    blocks = {i["title"]: i["openaire"] for i in r.json()["items"]}
    assert blocks["Work pw1"]["abstract"] == ABSTRACT
    assert blocks["Work pw2"] is None
    assert blocks["Work pw3"] is None

    # Immediate rerun rests the missed DOI (does not re-fetch it).
    stub_noop, seen_noop = _stub_client({})
    monkeypatch.setattr("journal_browser.harvest.openaire_enrich.OpenAireClient", stub_noop)
    stats = await harvest_openaire_enrich(db, inst)
    await db.commit()
    assert stats["dois_eligible"] == 0
    assert seen_noop == []

    # After TTL expires, a later match upgrades the miss sentinel cleanly.
    stale = datetime.now(UTC) - timedelta(days=91)
    await db.execute(
        update(OpenaireEnriched)
        .where(OpenaireEnriched.doi == "10.9999/miss")
        .values(fetched_at=stale)
    )
    await db.commit()

    later_product = ResearchProduct(
        **{
            "id": "oa-enrich-miss-now-hit",
            "mainTitle": "Recovered work",
            "descriptions": [ABSTRACT],
            "instances": [Instance(**{"license": "cc0"})],
            "pids": [],
        }
    )
    stub_hit, seen_hit = _stub_client({"10.9999/miss": later_product})
    monkeypatch.setattr("journal_browser.harvest.openaire_enrich.OpenAireClient", stub_hit)
    stats = await harvest_openaire_enrich(db, inst)
    await db.commit()
    assert stats["dois_eligible"] == 1
    assert stats["dois_attempted"] == 1
    assert stats["missing"] == 0
    assert seen_hit == [["10.9999/miss"]]

    upgraded = await db.get(OpenaireEnriched, "10.9999/miss", populate_existing=True)
    assert upgraded is not None
    assert upgraded.source_pk == "oa-enrich-miss-now-hit"
    assert upgraded.abstract == ABSTRACT
    assert upgraded.license == "cc0"

    r = await client.get("/api/v1/ut/journals/1234-5678/works")
    assert r.status_code == 200
    blocks = {i["title"]: i["openaire"] for i in r.json()["items"]}
    assert blocks["Work pw3"]["abstract"] == ABSTRACT
    assert blocks["Work pw3"]["license"] == "cc0"
