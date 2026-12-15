"""Seed import and reference matching (services + HTTP surface)."""

import types

import pytest

from journal_browser.models import MapperProject, MapperProjectPaper
from journal_browser.services.mapper import requestlog, works
from journal_browser.services.mapper import seeds as seeds_service

from .helpers import FakeCanon, fused_work, make_canon_factory, oa_work


@pytest.fixture(autouse=True)
def _clean_log():
    requestlog.reset()
    yield
    requestlog.reset()


async def _project(db, name="Seeds") -> MapperProject:
    project = MapperProject(id="p-seeds", name=name)
    db.add(project)
    await db.commit()
    return project


async def test_import_ids_marks_core_and_reports_unmatched(db, monkeypatch) -> None:
    await _project(db)
    fake = FakeCanon([fused_work()])
    monkeypatch.setattr(works, "make_canon", make_canon_factory(fake))
    report = await seeds_service.import_ids(
        db,
        await db.get(MapperProject, "p-seeds"),
        [
            "10.1234/mapper-test",
            "W1234567890",
            "not-an-id",
        ],
    )
    # Both id forms hit the same fused work; the junk id is reported, not stored.
    assert {row["requested"] for row in report["imported"]} == {
        "10.1234/mapper-test",
        "W1234567890",
    }
    assert report["unmatched"] == ["not-an-id"]
    paper = await db.get(MapperProjectPaper, ("p-seeds", report["imported"][0]["work_id"]))
    assert paper.state == "core"
    assert paper.provenance[0]["via"] == "seed"
    assert paper.round == 0


async def test_import_ids_is_idempotent(db, monkeypatch) -> None:
    await _project(db)
    fake = FakeCanon([fused_work()])
    monkeypatch.setattr(works, "make_canon", make_canon_factory(fake))
    project = await db.get(MapperProject, "p-seeds")
    first = await seeds_service.import_ids(db, project, ["10.1234/mapper-test"])
    second = await seeds_service.import_ids(db, project, ["10.1234/mapper-test"])
    assert second["imported"][0]["work_id"] == first["imported"][0]["work_id"]
    papers = (await db.execute(MapperProjectPaper.__table__.select())).fetchall()
    assert len(papers) == 1


class _FakeCrossrefWorks:
    async def search(self, *, params=None, page_size=None, **kwargs):
        rows = [_crossref_work("Safety of mRNA vaccines in adults", 2021, ("Smith",))]
        return types.SimpleNamespace(results=rows)


class _FakeCrossrefClient:
    def __init__(self) -> None:
        self.works = _FakeCrossrefWorks()


class _FakeOpenAlexWorks:
    async def search(
        self, filters=None, *, query=None, sort=None, select=None, page_size=None, **kwargs
    ):
        needle = str(getattr(filters, "title_and_abstract_search", "")).lower()
        rows = []
        if "mrna" in needle:
            rows.append(
                oa_work(
                    id="W7777",
                    title="Safety of mRNA vaccines in older adults",
                    publication_year=2021,
                )
            )
        if "graphene" in needle:
            # A near-exact title: scores into the confirm band (0.85-0.95)
            # instead of auto, so both statuses stay testable.
            rows.append(
                oa_work(
                    id="W6666",
                    title="Graphene oxide membranes for desalination",
                    publication_year=2022,
                )
            )
        return types.SimpleNamespace(results=rows)


class _FakeOpenAlexClient:
    def __init__(self) -> None:
        self.works = _FakeOpenAlexWorks()


async def test_match_references_auto_confirm_none(db, monkeypatch) -> None:
    from journal_browser.services.mapper import clients

    async def _crossref():
        return _FakeCrossrefClient()

    async def _openalex():
        return _FakeOpenAlexClient()

    monkeypatch.setattr(clients, "crossref", _crossref)
    monkeypatch.setattr(clients, "openalex", _openalex)

    rows = await seeds_service.match_references(
        [
            {"title": "Safety of mRNA vaccines in adults", "authors": ["Smith"], "year": 2021},
            {
                "title": "Graphene oxide membranes for water desalination",
                "authors": ["Jones"],
                "year": 2022,
            },
            {"title": "zzz nothing like this exists qqq", "year": 1801},
        ]
    )
    assert rows[0]["status"] == "auto"
    assert rows[0]["candidates"][0]["doi"] == "10.1234/crossref-seed"
    # Close but not exact: the user confirms.
    assert rows[1]["status"] == "confirm"
    assert 0.85 <= rows[1]["score"] < 0.95
    assert rows[2]["status"] == "none"
    assert rows[2]["candidates"] == []


async def test_seed_import_endpoint_sync_and_job(mapper_client, db) -> None:
    c = mapper_client
    r = await c.post("/api/v1/mapper/projects", json={"name": "S"})
    pid = r.json()["id"]

    small = await c.post(
        f"/api/v1/mapper/projects/{pid}/seeds/import",
        json={"ids": ["not-an-id"]},
    )
    assert small.status_code == 200
    assert small.json() == {"imported": [], "unmatched": ["not-an-id"]}

    big = await c.post(
        f"/api/v1/mapper/projects/{pid}/seeds/import",
        json={"ids": [f"10.1234/{i}" for i in range(30)]},
    )
    assert big.status_code == 202
    job_id = big.json()["job_id"]
    status = (await c.get(f"/api/v1/mapper/projects/{pid}/jobs/{job_id}")).json()
    assert status["kind"] == "seeds-import"


async def test_seed_match_endpoint(mapper_client, monkeypatch) -> None:
    from journal_browser.services.mapper import clients

    async def _crossref():
        return _FakeCrossrefClient()

    async def _openalex():
        return _FakeOpenAlexClient()

    monkeypatch.setattr(clients, "crossref", _crossref)
    monkeypatch.setattr(clients, "openalex", _openalex)
    c = mapper_client
    r = await c.post("/api/v1/mapper/projects", json={"name": "S"})
    pid = r.json()["id"]
    rows = await c.post(
        f"/api/v1/mapper/projects/{pid}/seeds/match",
        json={"references": [{"title": "Safety of mRNA vaccines in adults", "year": 2021}]},
    )
    assert rows.status_code == 200
    body = rows.json()
    assert body[0]["status"] == "auto"
    assert body[0]["requested"]["title"] == "Safety of mRNA vaccines in adults"
    # An empty reference list is a validation error (min_length=1).
    empty = await c.post(f"/api/v1/mapper/projects/{pid}/seeds/match", json={"references": []})
    assert empty.status_code == 422


def _crossref_work(title: str, year: int, families: tuple[str, ...]):
    from bibliofabric.crossref.models import Work as CrossrefWork

    return CrossrefWork(
        **{
            "DOI": "10.1234/crossref-seed",
            "title": [title],
            "author": [{"family": family} for family in families],
            "issued": {"date-parts": [[year]]},
            "type": "journal-article",
        }
    )


# --- Pure picker: the institution's own publications (design 225-226) ---


async def _pure_fixture(db, institution_factory):
    from datetime import UTC, datetime

    from journal_browser.models import HarvestRun, OpenalexWork, Work, WorkPureAuthor

    inst = await institution_factory(code="ut")
    run = HarvestRun(
        source="pure",
        entity_type="publication",
        institution_id=inst.id,
        config_fingerprint="t",
    )
    db.add(run)
    await db.flush()
    db.add_all(
        [
            Work(
                institution_id=inst.id,
                pure_uuid="w-1",
                title="Field study",
                norm_title="field study",
                year=2024,
                doi_normalized="10.1234/pure-1",
                work_type="article",
                first_seen_run=run.id,
                last_seen_run=run.id,
            ),
            Work(
                institution_id=inst.id,
                pure_uuid="w-2",
                title="Lab study",
                norm_title="lab study",
                year=2023,
                doi_normalized="10.1234/pure-2",
                first_seen_run=run.id,
                last_seen_run=run.id,
                retired_at=datetime.now(UTC),
            ),
            Work(
                institution_id=inst.id,
                pure_uuid="w-3",
                title="Other work",
                norm_title="other work",
                year=2022,
                first_seen_run=run.id,
                last_seen_run=run.id,
            ),
        ]
    )
    await db.flush()  # works first: work_pure_authors carries an FK onto them
    db.add_all(
        [
            WorkPureAuthor(
                institution_id=inst.id,
                work_pure_uuid="w-1",
                person_uuid="p-1",
                position=0,
                first_names="Jana",
                family_names="Janssen",
                affiliations=[],
            ),
            WorkPureAuthor(
                institution_id=inst.id,
                work_pure_uuid="w-2",
                person_uuid="p-1",
                position=0,
                first_names="Jana",
                family_names="Janssen",
                affiliations=[],
            ),
            WorkPureAuthor(
                institution_id=inst.id,
                work_pure_uuid="w-3",
                person_uuid="p-2",
                position=0,
                first_names="Kees",
                family_names="de Vries",
                affiliations=[],
            ),
        ]
    )
    db.add(
        OpenalexWork(
            institution_id=inst.id,
            w_id="W777",
            doi_normalized="10.1234/pure-1",
            authorships=[],
        )
    )
    await db.commit()
    return inst


async def test_search_pure_matches_author_and_fills_openalex(db, institution_factory) -> None:
    inst = await _pure_fixture(db, institution_factory)
    report = await seeds_service.search_pure(db, inst, "janssen")
    assert report["institution"] == "ut"
    # The retired Pure twin stays out; the newest work first.
    assert [row["pure_uuid"] for row in report["rows"]] == ["w-1"]
    row = report["rows"][0]
    assert row["openalex_id"] == "W777"
    assert row["doi"] == "10.1234/pure-1"
    assert row["author"] == "Jana Janssen"


async def test_search_pure_without_openalex_row_or_institution(db, institution_factory) -> None:
    inst = await _pure_fixture(db, institution_factory)
    report = await seeds_service.search_pure(db, inst, "de vries")
    assert report["rows"][0]["openalex_id"] is None  # imports by DOI
    assert await seeds_service.search_pure(db, None, "janssen") == {
        "institution": None,
        "rows": [],
    }
