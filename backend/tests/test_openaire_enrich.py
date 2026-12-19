"""The per-DOI OpenAIRE enrichment sweep -> openaire_enriched."""

from bibliofabric.openaire.models.research_product import Instance, ResearchProduct
from sqlalchemy import select

from conftest import journal_factory, requires_db
from journal_browser.harvest.openaire_enrich import harvest_openaire_enrich
from journal_browser.models import (
    HarvestRun,
    OpenaireEnriched,
    Work,
    WorkIdentity,
)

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
    from sqlalchemy import func

    from journal_browser.models import SourceRecord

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
