"""termchecks.py: the probe regression (oxygenator, "blood damage",
teen) against recorded OpenAlex responses, plus the pure helpers.

The recorded counts come from the Luuk pipeline journal (docs/dev/luuk-map
JOURNAL.md) and live API checks of 2026-12-15.
"""

from typing import Any

import pytest
from sqlalchemy import select

from journal_browser.models import MapperArtifact, MapperProject, MapperProjectPaper, MapperWork
from journal_browser.services.mapper import termchecks


class FakeOpenAlex:
    """counts() and search() over a canned table of (filter, answer)."""

    def __init__(
        self,
        counts: dict[str, int],
        hit_ids: dict[str, list[str]] | None = None,
        hits: list[Any] | None = None,
    ):
        self._counts = counts
        self._hit_ids = hit_ids or {}
        self._hits = hits or []
        self.calls: list[dict[str, Any]] = []

    @property
    def works(self):
        return self

    async def count(self, *, filters=None, **_kw) -> int:
        key = self._key(filters)
        self.calls.append({"op": "count", "filters": filters})
        return self._counts.get(key, 0)

    async def search(self, filters=None, *, select=None, page_size=None, **_kw):
        key = self._key(filters)
        self.calls.append({"op": "search", "filters": filters, "select": select})
        if key in self._hit_ids:
            rows = [_row_with_id(wid) for wid in self._hit_ids[key][:page_size]]
            return _Page(rows)
        return _Page(self._hits[:page_size])

    @staticmethod
    def _key(filters: dict[str, Any] | None) -> str:
        filters = filters or {}
        parts = []
        for key in sorted(filters):
            if key.startswith("title_and_abstract"):
                parts.append(f"{key}={filters[key]}")
        return "|".join(parts)


class _Page:
    def __init__(self, results: list[Any]) -> None:
        self.results = results


class _Row:
    def __init__(self, work_id: str, title: str = "", abstract_inverted_index=None) -> None:
        self.id = f"https://openalex.org/{work_id}"
        self.title = title
        self.abstract_inverted_index = abstract_inverted_index


def _row_with_id(work_id: str) -> _Row:
    return _Row(work_id, title="A work")


def _vocab(**overrides: Any) -> dict[str, Any]:
    return {
        "concepts": [
            {
                "name": "Blood pumps",
                "terms": [
                    {"text": "oxygenator", "state": "candidate"},
                    {"text": "blood damage", "state": "candidate"},
                    {"text": "teen", "state": "candidate"},
                ],
            }
        ],
        **overrides,
    }


@pytest.fixture
async def probe_project(db):
    project = MapperProject(id="p-probe", name="probe", brief="", vocabulary=_vocab())
    db.add(project)
    # One core paper, reachable by "teen".
    work = MapperWork(
        canonical_id="c-teen",
        openalex_id="W111111111",
        title="Adolescent device outcomes",
        tier="light",
    )
    db.add(work)
    await db.flush()
    db.add(MapperProjectPaper(project_id="p-probe", work_id=work.id, state="core"))
    await db.commit()
    return project


@pytest.fixture(autouse=True)
def _fake_embeddings(monkeypatch):
    """No model downloads in tests: keyword vectors instead of bge.
    CFD texts pull one way, blood-pump texts the other."""

    async def fake_embed(texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for text in texts:
            lowered = text.lower()
            if "blood pump" in lowered or ("blood damage" in lowered and "cfd" not in lowered):
                out.append([0.9, 0.1])
            elif "cfd" in lowered or "simulation" in lowered:
                out.append([-0.9, 0.1])
            else:
                out.append([0.0, 1.0])
        return out

    monkeypatch.setattr(termchecks, "embed_texts", fake_embed)


async def test_probe_oxygenator_stem_drift(db, probe_project, monkeypatch) -> None:
    """`oxygenator` stems to `oxygen` on OpenAlex: search far above exact."""
    client = FakeOpenAlex(
        {
            "title_and_abstract.search=oxygenator": 45,
            "title_and_abstract.search.exact=oxygenator": 7,
            'title_and_abstract.search="oxygenators"': 5,
            "title_and_abstract.search=oxygenator|": 40,
        },
        hit_ids={"title_and_abstract.search=oxygenator": [f"W{i:09d}" for i in range(40, 45)]},
    )
    monkeypatch.setattr(termchecks.mapper_clients, "openalex", _fake_client(client))
    report = await termchecks.run_checks(db, probe_project, only=["oxygenator"])
    row = _row_of(report, "oxygenator")
    assert row["stem_drift"]["search"] == 45
    assert row["stem_drift"]["exact"] == 7
    assert row["stem_drift"]["ratio"] == pytest.approx(45 / 7, abs=0.01)
    assert row["stem_drift"]["flagged"] is True


async def test_probe_teen_under_match(db, probe_project, monkeypatch) -> None:
    """`teen` matches fewer works than quoted `teens`: the documented
    OpenAlex stemmer gap."""
    client = FakeOpenAlex(
        {
            "title_and_abstract.search=teen": 41707,
            'title_and_abstract.search="teens"': 42982,
        },
        hit_ids={
            "title_and_abstract.search=teen": ["W111111111", "W222222222"],
            'title_and_abstract.search="teens"': ["W111111111", "W333333333"],
        },
    )
    monkeypatch.setattr(termchecks.mapper_clients, "openalex", _fake_client(client))
    report = await termchecks.run_checks(db, probe_project, only=["teen"])
    row = _row_of(report, "teen")
    assert row["under_match"]["flagged"] is True
    assert row["under_match"]["suggestion"] == "teens"
    # core coverage: W111111111 is a core paper of the fixture project.
    assert row["core_coverage"]["core_found"] == 1


async def test_probe_blood_damage_topic_drift(db, probe_project, monkeypatch) -> None:
    """`"blood damage"` hits sit close to pure CFD, far from the blood
    pump concept: the flag that kept it out of the Luuk query."""
    client = FakeOpenAlex(
        {
            'title_and_abstract.search="blood damage"': 300,
        },
        hits=[_Row(f"W5000000{i:02d}", title=f"CFD simulation of flow {i}") for i in range(10)],
    )
    monkeypatch.setattr(termchecks.mapper_clients, "openalex", _fake_client(client))
    report = await termchecks.run_checks(db, probe_project, only=["blood damage"])
    row = _row_of(report, "blood damage")
    assert row["topic_drift"]["flagged"] is True
    assert row["topic_drift"]["own_similarity"] < 0.3


async def test_checks_store_artifact(db, probe_project, monkeypatch) -> None:
    client = FakeOpenAlex({})
    monkeypatch.setattr(termchecks.mapper_clients, "openalex", _fake_client(client))
    await termchecks.run_checks(db, probe_project, only=["oxygenator"])
    row = (
        (
            await db.execute(
                select(MapperArtifact).where(
                    MapperArtifact.project_id == "p-probe",
                    MapperArtifact.kind == "termchecks",
                    MapperArtifact.key == "latest",
                )
            )
        )
        .scalars()
        .one()
    )
    assert row.data["results"][0]["term"] == "oxygenator"


def _fake_client(client: FakeOpenAlex):
    async def _openalex(**_kw):
        return client

    return _openalex


def _row_of(report: dict[str, Any], term: str) -> dict[str, Any]:
    return next(r for r in report["results"] if r["term"] == term)
