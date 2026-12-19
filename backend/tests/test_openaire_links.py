"""The OpenAIRE links sweep: Graph relations -> openaire_work_links."""

import json
from pathlib import Path

import pytest
from bibliofabric.openaire.models.relation import Identifier, Node, Relation, RelType
from sqlalchemy import select, update

from conftest import journal_factory, requires_db
from journal_browser.harvest.openaire_links import harvest_openaire_links
from journal_browser.models import (
    HarvestRun,
    OpenaireWorkFacts,
    OpenaireWorkLink,
    Work,
    WorkIdentity,
)

DOI = "10.9999/links"
FIXTURES = Path(__file__).parent / "fixtures"


def _load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


def _stub_client(relations: list[Relation], seen: list[str] | None = None):
    class StubClient:
        def __init__(self, *, mailto=None):
            self.research_products = self

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return None

        async def iterate_relations(self, filters, *, limit=None, **kw):
            if seen is not None:
                seen.append(filters.source_pid)
            for rel in relations:
                yield rel

    return StubClient


def _relation(target_ids: list[Identifier], rel_name: str = "isSupplementTo") -> Relation:
    # Relation validates by alias only (no populate_by_name), so the
    # rel type goes under its wire spelling.
    return Relation(
        **{
            "source": Node(identifiers=[Identifier(id=f"doi:{DOI}")]),
            "target": Node(type="publication", identifiers=target_ids),
            "relType": RelType(name=rel_name),
        }
    )


async def _seed(db, institution_factory):
    inst = await institution_factory(code="ut")
    db.add(journal_factory("1234-5678"))
    run = HarvestRun(source="pure", entity_type="works", config_fingerprint="t")
    db.add(run)
    await db.flush()
    db.add(
        Work(
            institution_id=inst.id,
            pure_uuid="pw1",
            doi_normalized=DOI,
            title="Linked work",
            norm_title="linked work",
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
            work_id="pw1",
            matched_by="doi",
            confidence=1.0,
            status="confirmed",
        )
    )
    db.add(
        OpenaireWorkFacts(
            institution_id=inst.id,
            pure_uuid="pw1",
            source_pk="oa-1",
            diamond=False,
        )
    )
    await db.commit()
    return inst


@requires_db
async def test_links_upsert_serve_freshness_and_prune(db, institution_factory, client, monkeypatch):
    inst = await _seed(db, institution_factory)
    relations = [
        _relation(
            [
                Identifier(**{"id": "10.1111/other", "idScheme": "doi"}),
                Identifier(id="123456"),
            ]
        )
    ]
    monkeypatch.setattr(
        "journal_browser.harvest.openaire_links.OpenAireClient", _stub_client(relations)
    )

    stats = await harvest_openaire_links(db, inst)
    await db.commit()
    assert stats["works_eligible"] == 1
    assert stats["works_attempted"] == 1
    # Two identifiers on one relation target -> two rows.
    assert stats["rows_upserted"] == 2
    rows = (await db.scalars(select(OpenaireWorkLink))).all()
    keys = {(r.relation, r.target_key) for r in rows}
    assert keys == {("isSupplementTo", "doi:10.1111/other"), ("isSupplementTo", "123456")}
    assert all(r.source_pk == "oa-1" and r.target_type == "publication" for r in rows)

    # The served work item counts the rows.
    r = await client.get("/api/v1/ut/journals/1234-5678/works")
    assert r.status_code == 200
    item = r.json()["items"][0]
    assert item["openaire"] is not None
    assert item["openaire"]["links"] == 2

    # Fresh rows skip the work on the next run.
    stats = await harvest_openaire_links(db, inst)
    await db.commit()
    assert stats["works_eligible"] == 0 and stats["rows_upserted"] == 0

    # An unconfirmed identity prunes the work's rows.
    await db.execute(update(WorkIdentity).values(status="missing"))
    await db.commit()
    stats = await harvest_openaire_links(db, inst)
    await db.commit()
    assert stats["pruned"] == 2
    assert (await db.scalars(select(OpenaireWorkLink))).all() == []


@requires_db
async def test_links_load_fixture_payload(db, institution_factory, client):
    """The facts fixture's payload answers with usage; the works endpoint
    still serves the openaire block with a zero link count before the
    sweep first runs."""
    from journal_browser.ingest import content_hash
    from journal_browser.models import SourceRecord

    inst = await _seed(db, institution_factory)
    payload = _load("openaire_work_payload.json")
    oa_run = HarvestRun(
        source="openaire", entity_type="work", config_fingerprint="t", institution_id=inst.id
    )
    db.add(oa_run)
    await db.flush()
    db.add(
        SourceRecord(
            source="openaire",
            entity_type="work",
            source_pk="oa-1",
            payload=payload,
            content_hash=content_hash(payload),
            harvest_run_id=oa_run.id,
        )
    )
    await db.commit()
    r = await client.get("/api/v1/ut/journals/1234-5678/works")
    assert r.status_code == 200
    assert r.json()["items"][0]["openaire"]["links"] == 0


@requires_db
async def test_links_stamp_works_without_relations(db, institution_factory, monkeypatch):
    """A work the Graph lists no relations for is fetched once per TTL, by
    its bare DOI (the route answers nothing for "doi:<doi>"), and once
    even when the work holds two confirmed identities."""
    inst = await _seed(db, institution_factory)
    db.add(
        WorkIdentity(
            institution_id=inst.id,
            source="openaire",
            source_pk="oa-2",
            work_id="pw1",
            matched_by="doi",
            confidence=1.0,
            status="confirmed",
        )
    )
    await db.commit()
    seen: list[str] = []
    monkeypatch.setattr(
        "journal_browser.harvest.openaire_links.OpenAireClient", _stub_client([], seen)
    )

    stats = await harvest_openaire_links(db, inst)
    await db.commit()
    assert seen == [DOI]
    assert stats["works_attempted"] == 1 and stats["rows_upserted"] == 0
    facts = await db.scalar(select(OpenaireWorkFacts))
    assert facts is not None and facts.links_fetched_at is not None

    stats = await harvest_openaire_links(db, inst)
    await db.commit()
    assert stats["works_eligible"] == 0
    assert seen == [DOI]


@requires_db
async def test_links_run_fails_when_most_fetches_error(db, institution_factory, monkeypatch):
    """A broken token answers every fetch with an error: the run closes as
    failed and raises, instead of finishing "completed" with warnings."""
    inst = await _seed(db, institution_factory)

    class FailingClient:
        def __init__(self, *, mailto=None):
            self.research_products = self

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return None

        async def iterate_relations(self, filters, *, limit=None, **kw):
            raise PermissionError("401 invalid token")
            yield  # an async generator, like the client's

    monkeypatch.setattr("journal_browser.harvest.openaire_links.OpenAireClient", FailingClient)

    with pytest.raises(RuntimeError, match="1 of 1 fetches errored; last: PermissionError"):
        await harvest_openaire_links(db, inst)
    run = await db.scalar(select(HarvestRun).where(HarvestRun.entity_type == "links"))
    assert run is not None and run.status == "failed"
    facts = await db.scalar(select(OpenaireWorkFacts))
    assert facts is not None and facts.links_fetched_at is None
