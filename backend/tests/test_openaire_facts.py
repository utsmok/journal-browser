"""OpenAIRE work facts: abstract extraction and the served derive."""

import json
from pathlib import Path
from typing import cast

from sqlalchemy import Table, func, select

from conftest import journal_factory, requires_db
from journal_browser.harvest.openaire_facts import derive_openaire_facts
from journal_browser.ingest import SourceRecord, content_hash
from journal_browser.models import HarvestRun, OpenaireWorkFacts, Work, WorkIdentity

FIXTURES = Path(__file__).parent / "fixtures"


def _load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


async def _run(db, source, entity_type, inst=None, **kw):
    kw.setdefault("config_fingerprint", "test")
    run = HarvestRun(
        source=source, entity_type=entity_type, institution_id=inst.id if inst else None, **kw
    )
    db.add(run)
    await db.flush()
    return run


def _mk_work(db, inst, uuid, run, *, doi=None, issn=None, title=None, year=2021, **kw):
    title = title or f"T {uuid}"
    work = Work(
        institution_id=inst.id,
        pure_uuid=uuid,
        doi_normalized=doi,
        title=title,
        norm_title=title.lower(),
        year=year,
        journal_issn_l=issn,
        first_seen_run=run.id,
        last_seen_run=run.id,
        **kw,
    )
    db.add(work)
    return work


async def _land(db, run, source, entity_type, pk, payload, *, harvested_at=None):
    db.add(
        SourceRecord(
            source=source,
            entity_type=entity_type,
            source_pk=str(pk),
            payload=payload,
            content_hash=content_hash(payload),
            harvest_run_id=run.id,
            **({"harvested_at": harvested_at} if harvested_at else {}),
        )
    )


def test_abstract_extraction():
    """The longest usable description wins; markup strips, placeholders and
    short labels drop."""
    from journal_browser.harvest.openaire_facts import _abstract

    real = (
        "Long-standing open questions in catalysis remain unsolved. This study answers two of them."
    )
    payload = {
        "descriptions": [
            "Sin resumen",
            "<jats:p>Catalysis answers.</jats:p>",
            real,
            "N/A",
            "Dendrochronological research project",
        ]
    }
    assert _abstract(payload) == real
    assert _abstract({"descriptions": ["N/A", ":unav", "No description provided"]}) is None
    assert _abstract({}) is None
    assert _abstract({"descriptions": [123]}) is None


@requires_db
async def test_openaire_facts_derive_idempotent_and_served(db, institution_factory, client):
    payload = _load("openaire_work_payload.json")
    inst = await institution_factory(code="tu")
    db.add(journal_factory("1234-5678"))
    run = await _run(db, "test", "works", inst)
    _mk_work(db, inst, "pw1", run, doi="10.1/w1", issn="1234-5678", work_type="article")
    oa_run = await _run(db, "openaire", "work", inst)
    await _land(db, oa_run, "openaire", "work", "oa-1", payload)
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
    await db.commit()

    stats = await derive_openaire_facts(db, inst)
    await db.commit()
    assert (
        stats["upserted"] == 1
        and stats["diamond"] == 1
        and stats["with_usage"] == 1
        and stats["with_abstract"] == 1
    )
    r = await client.get("/api/v1/tu/journals/1234-5678/works")
    assert r.status_code == 200
    item = next(i for i in r.json()["items"] if i["title"] == "T pw1")
    assert item["openaire"] == {
        "views": 12,
        "downloads": 3,
        "openaire_id": "oa-1",
        "oa_url": "https://example.org/final.pdf",
        "license": "cc-by-4.0",
        "abstract": (
            "Long-standing open questions in catalysis remain unsolved. This work "
            "demonstrates a new route to layered perovskites that survives humidity cycles."
        ),
        "oa_color": "gold",
        "diamond": True,
        "embargo_end": "2027-03-15",
        "fos": ["0101 mathematics", "0102 computer and information sciences"],
        "links": 0,
        "projects": [
            {"id": "nwo_________::a1", "funder": "NWO", "code": "13544", "acronym": "COPD"},
            {"id": "ec_________::a2", "funder": "EC", "code": None, "acronym": None},
        ],
    }

    stats = await derive_openaire_facts(db, inst)
    await db.commit()
    assert stats["upserted"] == 1 and stats["pruned"] == 0
    assert await db.scalar(select(func.count()).select_from(OpenaireWorkFacts)) == 1
    # An unconfirmed identity prunes the derived row on the next refresh.
    await db.execute(
        cast(Table, WorkIdentity.__table__)
        .update()
        .where(WorkIdentity.source_pk == "oa-1")
        .values(status="missing")
    )
    await db.commit()
    assert (await derive_openaire_facts(db, inst))["pruned"] == 1
