"""Host-organisation typing harvest (jobs/harvest_journal_host_types.py):
pool selection, host resolution and storage, with the bibliofabric
clients stubbed."""

from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select

from conftest import journal_factory, requires_db
from journal_browser.harvest import journal_host_types as jht
from journal_browser.models import (
    HarvestRun,
    JiscPublication,
    Journal,
    Publisher,
    SourceRecord,
    Work,
)
from journal_browser.publisher_types import WIKIDATA_CLASS_LABEL, host_publisher_type

BACKEND_DIR = Path(__file__).resolve().parents[1]

GAP = "6666-6666"
TYPED_BY_PUBLISHER = "7777-7777"
TYPED_BY_JISC = "8888-8888"
NO_HOST = "1212-1212"
LNCS = "1313-1313"
IEEE_J = "1414-1414"
MIT_J = "1515-1515"
IHOST_J = "1616-1616"

IEEE = "https://ror.org/01n002310"
SPRINGER = "https://ror.org/02xmb1508"
MIT = "https://ror.org/01adcd554"
UTRECHT = "https://ror.org/008xxew50"


def _work(inst_id: int, run_id: int, uuid: str, issn: str) -> Work:
    return Work(
        institution_id=inst_id,
        pure_uuid=uuid,
        title=f"W {uuid}",
        norm_title=f"w {uuid}",
        year=date.today().year - 1,
        work_type="article",
        journal_issn_l=issn,
        first_seen_run=run_id,
        last_seen_run=run_id,
    )


def _publisher_entity(pk: str, ids: dict[str, Any] | None, lineage: list[str]) -> Any:
    return SimpleNamespace(
        id=f"https://openalex.org/{pk}",
        ids=None if ids is None else SimpleNamespace(**ids),
        lineage=[f"https://openalex.org/{p}" for p in lineage],
    )


def _institution_entity(pk: str, ror: str | None, type_: str) -> Any:
    return SimpleNamespace(
        id=f"https://openalex.org/{pk}",
        ror=ror,
        type=type_,
        ids=SimpleNamespace(wikidata=None, ror=ror),
    )


class _FakeRor:
    def __init__(self, records: dict[str, SimpleNamespace]) -> None:
        self.records = records
        self.calls: list[str] = []

    async def get(self, url: str) -> Any:
        self.calls.append(url)
        return self.records[url]


class _FakeResource:
    def __init__(self, entities: dict[str, Any]) -> None:
        self.entities = entities
        self.calls: list[list[str]] = []

    async def batch_get(self, ids: list[str], select: list[str] | None = None) -> dict[str, Any]:
        self.calls.append(list(ids))
        return {id_: self.entities[id_] for id_ in ids if id_ in self.entities}


class _FakeSparql:
    def __init__(self, labels: dict[str, list[str]]) -> None:
        self.labels = labels

    async def query(self, query: str) -> Any:
        qids = [token for token in query.split() if token.startswith("wd:")]
        rows = [
            {
                "item": {"value": f"http://www.wikidata.org/entity/{qid[3:]}"},
                "classLabel": {"value": label},
            }
            for qid in qids
            for label in self.labels.get(qid[3:], [])
        ]
        return SimpleNamespace(results=SimpleNamespace(bindings=rows))


class _Fakes:
    def __init__(
        self,
        publishers: dict[str, Any],
        ror: dict[str, SimpleNamespace],
        wikidata: dict[str, list[str]],
        institutions: dict[str, Any],
    ) -> None:
        self.publishers = _FakeResource(publishers)
        self.institutions = _FakeResource(institutions)
        self.ror = _FakeRor(ror)
        self.sparql = _FakeSparql(wikidata)
        self.organizations = SimpleNamespace(get=self.ror.get)

    async def __aenter__(self) -> "_Fakes":
        return self

    async def __aexit__(self, *exc: Any) -> None:
        return None


@pytest.fixture
def fake_upstream(monkeypatch):
    """Patch the harvest module's bibliofabric clients with in-memory
    fakes; returns the fakes so tests load data and count calls."""

    def install(
        publishers: dict[str, Any] | None = None,
        ror: dict[str, dict[str, Any]] | None = None,
        wikidata: dict[str, list[str]] | None = None,
        institutions: dict[str, Any] | None = None,
    ) -> _Fakes:
        fakes = _Fakes(
            publishers or {},
            {url: SimpleNamespace(**record) for url, record in (ror or {}).items()},
            wikidata or {},
            institutions or {},
        )
        monkeypatch.setattr(jht, "OpenAlexClient", lambda **kw: fakes)
        monkeypatch.setattr(jht, "RorClient", lambda **kw: fakes)
        monkeypatch.setattr(jht, "WikidataClient", lambda *a, **kw: fakes)
        monkeypatch.setattr(jht, "WikidataSettings", lambda **kw: kw)
        return fakes

    return install


async def _seed(
    db,
    run_id: int,
    issn: str,
    host: str | None,
    *,
    openalex_id: str | None = None,
    **journal_kw: Any,
) -> Journal:
    journal = journal_factory(
        issn, openalex_id=openalex_id or f"https://openalex.org/S{issn[:4]}", **journal_kw
    )
    db.add(journal)
    await db.flush()
    db.add(_source_record(run_id, journal, host))
    return journal


def _source_record(run_id: int, journal: Journal, host: str | None) -> SourceRecord:
    return SourceRecord(
        source="openalex",
        entity_type="sources",
        source_pk=journal.openalex_id,
        payload={"id": journal.openalex_id, "host_organization": host},
        content_hash=f"h-{journal.issn_l}",
        harvest_run_id=run_id,
    )


@requires_db
async def test_harvest_selects_untyped_journals_and_resolves_hosts(
    db, institution_factory, fake_upstream
):
    """The pool keeps only works-referenced journals without a Jisc or
    publisher label and without stored host columns; the P host resolves
    through its own ROR id."""
    inst = await institution_factory(code="ut")
    run = HarvestRun(
        source="pure",
        entity_type="works",
        status="completed",
        institution_id=inst.id,
        config_fingerprint="t",
    )
    db.add(run)
    await db.flush()

    fake_upstream(
        publishers={"Pspringer": _publisher_entity("Pspringer", {"ror": SPRINGER}, ["Pspringer"])},
        ror={SPRINGER: {"id": SPRINGER, "types": ["company"]}},
    )

    await _seed(db, run.id, GAP, "https://openalex.org/Pspringer")
    big = Publisher(name="Big", ror_types=["company"])
    db.add(big)
    await db.flush()
    await _seed(
        db,
        run.id,
        TYPED_BY_PUBLISHER,
        "https://openalex.org/Pspringer",
        publisher_id=big.id,
    )
    await _seed(db, run.id, TYPED_BY_JISC, "https://openalex.org/Pspringer")
    db.add(JiscPublication(id=91, issn_l=TYPED_BY_JISC))
    db.add(
        SourceRecord(
            source="jisc_opf",
            entity_type="publication",
            source_pk="91",
            payload={"publishers": [{"relationship_type": "commercial_publisher"}]},
            content_hash="h-j",
            harvest_run_id=run.id,
        )
    )
    await _seed(db, run.id, NO_HOST, None)
    for journal_issn in (GAP, TYPED_BY_PUBLISHER, TYPED_BY_JISC, NO_HOST):
        db.add(_work(inst.id, run.id, f"w-{journal_issn}", journal_issn))
    await db.commit()

    stats = await jht.harvest_journal_host_types(db)

    # The publisher-typed and Jisc-typed journals never enter the pool;
    # the journal without a host payload stays selected but resolves
    # nothing.
    assert stats["selected"] == 2
    assert stats["with_host"] == 1
    assert stats["updated"] == 1
    assert stats["typed"] == 1
    assert stats["ror_resolved"] == 1
    db.expire_all()
    resolved = (await db.execute(select(Journal).where(Journal.issn_l == GAP))).scalar_one()
    assert resolved.host_ror_id == SPRINGER
    assert resolved.host_ror_types == ["company"]
    assert resolved.host_wikidata_class is None


@requires_db
async def test_resolved_pool_makes_no_upstream_calls(db, institution_factory, fake_upstream):
    """A second run after resolution re-asks only journals that still
    have nothing stored, and makes no upstream calls for them."""
    inst = await institution_factory(code="ut")
    run = HarvestRun(
        source="pure",
        entity_type="works",
        status="completed",
        institution_id=inst.id,
        config_fingerprint="t",
    )
    db.add(run)
    await db.flush()

    fakes = fake_upstream(
        publishers={"Pspringer": _publisher_entity("Pspringer", {"ror": SPRINGER}, ["Pspringer"])},
        ror={SPRINGER: {"id": SPRINGER, "types": ["company"]}},
    )
    await _seed(db, run.id, GAP, "https://openalex.org/Pspringer")
    await _seed(db, run.id, NO_HOST, None)
    db.add(_work(inst.id, run.id, "w-gap", GAP))
    db.add(_work(inst.id, run.id, "w-nohost", NO_HOST))
    await db.commit()

    await jht.harvest_journal_host_types(db)
    db.expire_all()
    fakes.publishers.calls.clear()
    fakes.ror.calls.clear()

    stats = await jht.harvest_journal_host_types(db)

    # GAP holds host columns now; NO_HOST has no payload to read.
    assert stats["selected"] == 1
    assert stats["with_host"] == 0
    assert fakes.publishers.calls == []
    assert fakes.ror.calls == []


@requires_db
async def test_lineage_root_institution_and_wikidata_precedence(
    db, institution_factory, fake_upstream
):
    """The lineage root fills in when the host itself has no ROR id; the
    Wikidata society class overrides a wrong ROR education reading (the
    IEEE duplicate record) while a publishing house defers to it (MIT
    Press); an I host resolves through the institution record."""
    inst = await institution_factory(code="ut")
    run = HarvestRun(
        source="pure",
        entity_type="works",
        status="completed",
        institution_id=inst.id,
        config_fingerprint="t",
    )
    db.add(run)
    await db.flush()

    fake_upstream(
        publishers={
            "Plncs": _publisher_entity("Plncs", None, ["Plncs", "Pspringer"]),
            "Pspringer": _publisher_entity("Pspringer", {"ror": SPRINGER}, ["Pspringer"]),
            "Pieee": _publisher_entity(
                "Pieee",
                {"ror": IEEE, "wikidata": "https://www.wikidata.org/wiki/Q509464"},
                ["Pieee"],
            ),
            "Pmit": _publisher_entity(
                "Pmit",
                {"ror": MIT, "wikidata": "https://www.wikidata.org/wiki/Q1550459"},
                ["Pmit"],
            ),
        },
        ror={
            SPRINGER: {"id": SPRINGER, "types": ["company"]},
            IEEE: {"id": IEEE, "types": ["education", "funder"]},
            MIT: {"id": MIT, "types": ["education"]},
            UTRECHT: {"id": UTRECHT, "types": ["education"]},
        },
        wikidata={
            "Q509464": ["learned society", "standards organization"],
            "Q1550459": ["publishing house"],
        },
        institutions={
            "Iuuuu": _institution_entity("Iuuuu", UTRECHT, "education"),
        },
    )

    lncs = await _seed(db, run.id, LNCS, "https://openalex.org/Plncs")
    ieee = await _seed(db, run.id, IEEE_J, "https://openalex.org/Pieee")
    mit = await _seed(db, run.id, MIT_J, "https://openalex.org/Pmit")
    ihost = await _seed(db, run.id, IHOST_J, "https://openalex.org/Iuuuu")
    for journal in (lncs, ieee, mit, ihost):
        db.add(_work(inst.id, run.id, f"w-{journal.issn_l}", journal.issn_l))
    await db.commit()

    stats = await jht.harvest_journal_host_types(db)

    assert stats["updated"] == 4
    assert stats["lineage_roots"] == 1
    assert stats["i_hosts"] == 1
    assert stats["wikidata_classes"] == {"learned_society": 1, "publisher": 1}
    db.expire_all()
    by_issn = {
        j.issn_l: j
        for j in (
            await db.execute(
                select(Journal).where(Journal.issn_l.in_([LNCS, IEEE_J, MIT_J, IHOST_J]))
            )
        ).scalars()
    }
    lncs, ieee, mit, ihost = (by_issn[k] for k in (LNCS, IEEE_J, MIT_J, IHOST_J))
    # Springer LNCS: no ROR id of its own, the lineage root decides.
    assert (lncs.host_ror_id, lncs.host_ror_types) == (SPRINGER, ["company"])
    # IEEE: the education-typed record is stored verbatim, and the
    # Wikidata learned-society class rides along for the override.
    assert (ieee.host_ror_id, ieee.host_ror_types, ieee.host_wikidata_class) == (
        IEEE,
        ["education", "funder"],
        "learned_society",
    )
    assert host_publisher_type(ieee.host_ror_types, ieee.host_wikidata_class) == (
        "society_nonprofit"
    )
    # MIT Press: publishing house defers to the education record.
    assert (mit.host_ror_id, mit.host_wikidata_class) == (MIT, "publisher")
    assert host_publisher_type(mit.host_ror_types, mit.host_wikidata_class) == ("university_press")
    # An institution host: ROR record types, no class.
    assert (ihost.host_ror_id, ihost.host_ror_types, ihost.host_wikidata_class) == (
        UTRECHT,
        ["education"],
        None,
    )


def test_wikidata_class_mapping():
    assert jht.wikidata_class(["Learned Society", "publisher"]) == "learned_society"
    assert jht.wikidata_class(["publishing house", "organization"]) == "publisher"
    assert jht.wikidata_class(["professional association"]) == "professional_association"
    assert jht.wikidata_class(["university press"]) == "university_press"
    assert jht.wikidata_class(["organization"]) is None
    assert jht.wikidata_class([]) is None
    assert jht.wikidata_class(None) is None


def test_label_map_stores_only_servable_classes():
    """Every class the harvest may store is either served by the
    precedence map or the informational publisher class."""
    for class_ in jht.WD_LABEL_CLASS.values():
        assert class_ in WIKIDATA_CLASS_LABEL or class_ == "publisher"
    # The migration's CheckConstraint allows every storeable class.
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "mig_0036",
        BACKEND_DIR / "alembic/versions/0036_journal_host_types.py",
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert set(jht.WD_LABEL_CLASS.values()) <= set(module.HOST_WIKIDATA_CLASSES)


def test_entity_helpers_read_models_and_dicts():
    ids = SimpleNamespace(wikidata="https://www.wikidata.org/wiki/Q509464", ror=IEEE)
    assert jht.entity_qid(SimpleNamespace(ids=ids)) == "Q509464"
    assert jht.entity_ror(SimpleNamespace(ids=ids)) == IEEE
    assert (
        jht.entity_qid(
            SimpleNamespace(ids={"wikidata": "https://www.wikidata.org/wiki/Q1", "ror": None})
        )
        == "Q1"
    )
    assert jht.entity_qid(SimpleNamespace(ids=None)) is None
    assert jht.entity_qid(SimpleNamespace(ids=SimpleNamespace(wikidata=None, ror=None))) is None
    # A malformed QID never reaches the SPARQL VALUES clause.
    assert jht.entity_qid(SimpleNamespace(ids={"wikidata": "not-a-qid"})) is None
