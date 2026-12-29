"""Map harvest and build over a fake OpenAlex client, no network."""

import secrets
from typing import Any

import pytest
from bibliofabric.exceptions import NotFoundError, RateLimitError
from sqlalchemy import select

from journal_browser.models import MapperProject, MapperWork
from journal_browser.services.mapper import clients, gaps, mapbuild, mapspec, works

from .helpers import oa_work


class _Bucket:
    def __init__(self, key: str, count: int) -> None:
        self.key = key
        self.count = count


class _Page:
    def __init__(self, results: list[Any], total: int) -> None:
        self.results = results
        self.total = total


class FakeWorks:
    """works.search / group_by / count answering from canned titles."""

    def __init__(self, works: list[Any]) -> None:
        self._works = works
        self.searches: list[str] = []

    @staticmethod
    def _groups(clause: str) -> list[list[str]]:
        out = []
        for group in clause.upper().replace(" AND ", "|AND|").split("|AND|"):
            alternatives = [
                a.strip().strip('"').strip("()").replace('"', "").strip().lower()
                for a in group.split(" OR ")
            ]
            out.append([a for a in alternatives if a])
        return out

    def _match(self, work: Any, clause: str) -> bool:
        title = (work.title or "").lower()
        return all(
            any(phrase in title for phrase in group) for group in self._groups(clause) if group
        )

    async def search(self, filters: dict[str, str], **_: Any) -> _Page:
        clause = filters.get("title_and_abstract.search", "")
        self.searches.append(clause)
        matched = [w for w in self._works if self._match(w, clause)]
        return _Page(matched, len(matched))

    async def group_by(self, field: str, filters: dict[str, str] | None = None) -> _Page:
        clause = (filters or {}).get("title_and_abstract.search", "")
        matched = [w for w in self._works if self._match(w, clause)]
        per_year: dict[int, int] = {}
        for work in matched:
            per_year[work.publication_year] = per_year.get(work.publication_year, 0) + 1
        return _Page(
            [_Bucket(str(year), count) for year, count in sorted(per_year.items())], len(matched)
        )

    async def count(self, filters: dict[str, str]) -> int:
        clause = filters.get("title_and_abstract.search", "")
        return len([w for w in self._works if self._match(w, clause)])


SPEC: dict[str, Any] = {
    "rows": [
        {"id": "silico", "label": "In silico", "abstraction": "in silico", "query": "modeling"},
        {"id": "vitro", "label": "In vitro", "abstraction": "in vitro", "query": "bench"},
    ],
    "columns": [
        {"id": "lvad", "label": "LVAD", "kind": "device", "query": "lvad"},
        {"id": "heart", "label": "Heart", "kind": "organ", "query": "heart"},
    ],
    "probes": [
        {"id": "p1", "label": "Blood pump", "query": "lvad", "statement": "Pumps lack validation"}
    ],
    "institution": {"groups": ["health"], "pattern": "pump", "landmark_dois": ["10.1234/landmark"]},
}


def _works() -> list[Any]:
    return [
        oa_work(
            id="W1111111111",
            doi="10.1234/w1",
            title="Modeling of the lvad",
            publication_year=2022,
            cited_by_count=10,
        ),
        oa_work(
            id="W2222222222",
            doi="10.1234/w2",
            title="Bench heart pump study",
            publication_year=2023,
            cited_by_count=7,
        ),
        oa_work(
            id="W3333333333",
            doi="10.1234/w3",
            title="Lvad review",
            type="paratext",
            cited_by_count=3,
        ),
        oa_work(
            id="W4444444444",
            doi="10.1234/w4",
            title="Bench heart perfusion",
            publication_year=2021,
            cited_by_count=1,
        ),
        oa_work(
            id="W5555555555", title="Zenodo bench dataset", doi="10.5281/zenodo.1", cited_by_count=0
        ),
    ]


@pytest.fixture
async def project(db):
    row = MapperProject(
        id=secrets.token_hex(16),
        name="Map test",
        brief="bench heart pump",
        map_spec=SPEC,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row


@pytest.fixture
def fake_openalex(monkeypatch):
    fake = FakeWorks(_works())

    async def _openalex(*a: Any, **k: Any):
        return type("C", (), {"works": fake})()

    monkeypatch.setattr(clients, "openalex", _openalex)
    return fake


async def _harvest(db, project, fake_openalex, handle=None) -> dict[str, Any]:
    await mapbuild.run_harvest(handle or _NoHandle(), project, project.map_spec or {})
    stored = await mapbuild.load_artifact(db, project.id, "harvest")
    assert stored is not None
    return stored


class _NoHandle:
    def progress(self, **_: Any) -> None:
        pass


async def test_harvest_counts_and_cells(db, project, fake_openalex) -> None:
    out = await mapbuild.run_harvest(_NoHandle(), project, project.map_spec or {})
    assert out["cells"] == 4
    assert out["works"] == 4  # W1..W4; W5 never enters a cell (bench but no heart)
    harvest = await mapbuild.load_artifact(db, project.id, "harvest")
    assert harvest is not None
    assert harvest["rows"]["silico"]["query"] == "modeling"
    # Rows report the scoped total (bench AND (lvad OR heart)) and the
    # global one: W5 is bench but outside the map scope.
    assert harvest["rows"]["silico"]["total"] == 1
    assert harvest["rows"]["vitro"]["total"] == 2
    assert harvest["rows"]["vitro"]["all_total"] == 3
    # Cell silico|lvad holds only the modeling lvad work.
    cell = harvest["cells"]["silico|lvad"]
    assert cell["total"] == 1
    assert cell["top"] == ["W1111111111"]
    # Probe: lvad matches W1 and W3 (both stored, spam rule is build-time).
    assert sorted(harvest["probes"]["p1"]["top"]) == ["W1111111111", "W3333333333"]
    # All harvested works landed in mapper_works (light tier).
    rows = (await db.execute(select(MapperWork))).scalars().all()
    assert len(rows) == 4


async def test_harvest_price_shape() -> None:
    # OpenAlex bills every call with a search filter at the search price, so
    # the whole mix is searches: 4 cells + 1 probe + 2*2 rows + 2 cols + 4
    # cell year trends.
    price = mapbuild.harvest_price(SPEC, with_institution=False)
    assert price["calls"] == {"search": 15}
    with_inst = mapbuild.harvest_price(SPEC, with_institution=True)
    assert with_inst["calls"] == {"search": 23}  # + row, column and cell inst counts
    assert with_inst["usd"] >= price["usd"]


async def _build(db, project, monkeypatch) -> dict[str, Any]:
    async def fake_embed(texts: list[str]) -> list[list[float]]:
        # 384 dims (the pgvector column width); a per-text offset keeps
        # the vectors distinct without any model call.
        return [[float(len(text) % 5)] + [0.0] * 383 for text in texts]

    monkeypatch.setattr(works, "embed_texts", fake_embed)
    monkeypatch.setattr(mapbuild, "_rerank_fn", lambda: None)

    async def _no_europepmc(*a: Any, **k: Any):
        raise RuntimeError("offline")

    monkeypatch.setattr(clients, "europepmc", _no_europepmc)
    return await mapbuild.run_build(_NoHandle(), project, project.map_spec or {})


async def test_build_renders_map_json(db, project, fake_openalex, monkeypatch) -> None:
    await _harvest(db, project, fake_openalex)
    result = await _build(db, project, monkeypatch)
    assert result["papers"] == 3  # W1, W2, W4; the paratext review is noise
    assert result["skipped_noise"] == 1
    built = await mapbuild.load_artifact(db, project.id, "map.json")
    assert built is not None
    assert built["meta"]["skippedNoise"] == 1
    assert built["meta"]["noiseSimilarity"] == 0.35
    assert built["meta"]["brief"] == "bench heart pump"
    papers = {p["id"]: p for p in built["papers"]}
    assert set(papers) == {"W1111111111", "W2222222222", "W4444444444"}
    paper = papers["W1111111111"]
    assert paper["methods"] == ["silico"] and paper["targets"] == ["lvad"]
    assert paper["probes"] == ["p1"]
    assert paper["cluster"] == 0 and paper["x"] == 0.5 and paper["y"] == 0.5
    assert built["cells"]
    cell = next(c for c in built["cells"] if c["key"] == "silico|lvad")
    assert cell["gap"] is False and cell["total"] == 1
    # Probe closest keeps citation order without the reranker (W1: 10 cites).
    probe = built["probes"][0]
    assert probe["id"] == "p1"
    assert probe["closest"][0]["title"] == "Modeling of the lvad"
    assert built["quotes"] == []
    assert built["institution"] == {
        "name": None,
        "code": None,
        "people": [],
        "partners": [],
        "funders": [],
        "journals": [],
    }
    # Every method row carries its measured scale skeleton.
    assert all("measured" in m and "scale" in m for m in built["methods"])


async def test_build_requires_harvest(db, project, monkeypatch) -> None:
    monkeypatch.setattr(works, "embed_texts", lambda *a: None)
    with pytest.raises(ValueError, match="harvest"):
        await mapbuild.run_build(_NoHandle(), project, project.map_spec or {})


# --- units -------------------------------------------------------------


def test_is_noise_rules() -> None:
    spam = MapperWork(
        canonical_id="c1",
        venue="Zenodo (CERN)",
        cited_by={"openalex": 0},
        type="article",
        tier="light",
    )
    cited_deposit = MapperWork(
        canonical_id="c2", venue="Zenodo", cited_by={"openalex": 2}, type="article", tier="light"
    )
    paratext = MapperWork(
        canonical_id="c3", venue="Journal", cited_by={"openalex": 9}, type="paratext", tier="light"
    )
    clean = MapperWork(
        canonical_id="c4", venue="PLOS ONE", cited_by={"openalex": 5}, type="article", tier="light"
    )
    assert mapbuild._is_noise(spam)
    assert not mapbuild._is_noise(cited_deposit)
    assert mapbuild._is_noise(paratext)
    assert not mapbuild._is_noise(clean)


def test_phrase_regex_matches_hyphen_variants() -> None:
    pattern = mapbuild._phrase_regex('"heart-lung machine"', [r"ECMO\s+retrofit"])
    assert pattern is not None
    assert pattern.search("the HEART LUNG MACHINE circuit")
    assert pattern.search("heart-lung machine")
    assert not pattern.search("lung machine only")
    assert pattern.search("an ECMO retrofit kit")


def _chip_work(canonical_id: str, topics: list[dict[str, Any]]) -> MapperWork:
    return MapperWork(canonical_id=canonical_id, tier="light", topics=topics)


def test_cluster_chips_top_three_and_consensus() -> None:
    members = [
        _chip_work(
            "c1",
            [
                {"scheme": "openalex-topic", "name": "Ventricular assist devices"},
                {"scheme": "openalex-topic", "name": "Cardiac support"},
                {"scheme": "mesh", "name": "Heart-Assist Devices"},
            ],
        ),
        _chip_work(
            "c2",
            [
                {"scheme": "openalex-topic", "name": "Ventricular assist devices"},
                {"scheme": "openalex-topic", "name": "Cardiac support"},
                {"scheme": "openalex-topic", "name": "Hemodynamics"},
                {"scheme": "mesh", "name": "Ventricular assist devices"},
            ],
        ),
        _chip_work(
            "c3",
            [
                {"scheme": "openalex-topic", "name": "Ventricular assist devices"},
                {"scheme": "openalex-topic", "name": "Pulsatile flow"},
            ],
        ),
        _chip_work("c4", []),
    ]
    chips, consensus = mapbuild._cluster_chips(members)
    # Count order, alphabetical on ties, capped at three: Pulsatile flow drops.
    assert chips["openalex-topic"] == [
        "Ventricular assist devices",
        "Cardiac support",
        "Hemodynamics",
    ]
    assert chips["mesh"] == ["Heart-Assist Devices", "Ventricular assist devices"]
    # Supported by two schemes; the display form is the first-seen spelling.
    assert consensus == ["Ventricular assist devices"]
    chips_empty, consensus_empty = mapbuild._cluster_chips([_chip_work("c5", [])])
    assert chips_empty == {} and consensus_empty == []


def test_verdicts_flag_bench_gaps() -> None:
    cal = mapspec.calibration({})
    assert cal["gap_papers"] == 5.0
    # Two device columns make the independence baseline meaningful;
    # clinical is excluded from it.
    harvest = {
        "rows": {
            "vitro": {"abstraction": "in vitro"},
            "vivo": {"abstraction": "in vivo"},
            "clinic": {"abstraction": "clinical"},
        },
        "columns": {"lvad": {"kind": "device"}, "tah": {"kind": "device"}},
        "cells": {
            "vitro|lvad": {"m": "vitro", "t": "lvad", "total": 3, "top": []},
            "vitro|tah": {"m": "vitro", "t": "tah", "total": 27, "top": []},
            "vivo|lvad": {"m": "vivo", "t": "lvad", "total": 30, "top": []},
            "vivo|tah": {"m": "vivo", "t": "tah", "total": 30, "top": []},
            "clinic|lvad": {"m": "clinic", "t": "lvad", "total": 99, "top": []},
        },
    }
    spec = {"rows": [], "columns": [], "probes": [], "calibration": {"min_expected": 2}}
    cells, expected = mapbuild._verdicts(harvest, spec)
    # Group device total 90, lvad column total 33, vitro row total 30:
    # expected[vitro|lvad] = 30 * 33 / 90 = 11 -> deficit at ratio 0.5.
    assert expected["vitro|lvad"] == 11.0
    assert cells["vitro|lvad"]["verdict"] == "deficit"
    # Bench row and only 3 papers: the absolute gap rule also fires.
    assert cells["vitro|lvad"]["gap"] is True
    assert expected["vivo|lvad"] == 22.0
    assert cells["vivo|lvad"]["verdict"] == "as expected"
    assert cells["vivo|lvad"]["gap"] is False
    # Clinical rows carry no expectation and never a gap flag.
    assert expected["clinic|lvad"] is None
    assert cells["clinic|lvad"]["verdict"] is None
    assert cells["clinic|lvad"]["gap"] is False


async def test_in_map_refs_only_known_ids(db) -> None:
    row = MapperWork(
        canonical_id="c5",
        title="Ref source",
        openalex_id="W7777777771",
        referenced_openalex_ids=["W7777777772", "W9999999999"],
        tier="light",
    )
    db.add(row)
    other = MapperWork(
        canonical_id="c6", title="Ref target", openalex_id="W7777777772", tier="light"
    )
    db.add(other)
    rows = (await db.execute(select(MapperWork))).scalars().all()
    by_oaid = {r.openalex_id: r for r in rows if r.openalex_id}
    assert mapbuild._in_map_refs(row, by_oaid) == ["W7777777772"]


def test_author_line_truncates() -> None:
    authors = [{"name": f"Author {i}"} for i in range(5)]
    assert mapbuild._author_line(authors) == "Author 0, Author 1, Author 2 et al."
    assert mapbuild._author_line([{"name": "Solo"}]) == "Solo"
    assert mapbuild._author_line(None) == ""


# parse_jats counts a document as a full article only with an article-meta and a body.
FRONT = (
    "<front><article-meta>"
    "<article-id pub-id-type='doi'>10.1000/x</article-id></article-meta></front>"
)


def test_sentences_from_jats_extracts_gap_sentences() -> None:
    xml = f"""<article>{FRONT}<body>
      <sec>
        <p>Benchtop devices that pair a clinical-scale flow loop with whole blood
        exposure over multi-day experiments remain poorly understood.</p>
        <p>The thrombogenicity of these devices remains unclear during long-term
        support in patients.</p>
      </sec>
      <p>Too short.</p>
      <p>Methods describe the setup of the pump loop in detail for the reader.</p>
    </body></article>"""
    url = "https://pmc.ncbi.nlm.nih.gov/articles/PMC123/"
    quotes = gaps.sentences_from_jats(xml, url)
    assert quotes is not None
    assert [q["url"] for q in quotes] == [url, url]
    assert quotes[0]["quote"].startswith("Benchtop devices")
    assert quotes[1]["quote"].startswith("The thrombogenicity")
    # A body without a gap sentence is an empty list; no full text to read is None.
    prose = "<p>Methods describe the setup of the pump loop in detail for the reader.</p>"
    doc = f"<article>{FRONT}<body>{prose}</body></article>"
    assert gaps.sentences_from_jats(doc, url) == []
    assert gaps.sentences_from_jats(f"<article>{FRONT}</article>", url) is None
    assert gaps.sentences_from_jats("<article><p>not xml", url) is None
    assert gaps.sentences_from_jats("<pmc-articleset><article/></pmc-articleset>", url) is None


def test_sentences_from_jats_reads_a_default_namespace() -> None:
    # Europe PMC declares the JATS namespace as the default one, so a bare tag never matches.
    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
    <article xmlns="https://jats.nlm.nih.gov/ns/archiving/1.3/">{FRONT}
      <body><sec>
        <p>Little is known about how these pumps fail during long-term support.</p>
      </sec></body>
    </article>"""
    quotes = gaps.sentences_from_jats(xml, "u")
    assert quotes is not None and quotes[0]["quote"].startswith("Little is known")


def test_tags_still_split_jats_subtags() -> None:
    # list items and <sp> speech count as paragraphs too.
    xml = (
        f"<article>{FRONT}<body><list><list-item>"
        "Few studies compare these pumps directly so far today."
        "</list-item></list></body></article>"
    )
    quotes = gaps.sentences_from_jats(xml, "u")
    assert quotes is not None and len(quotes) == 1 and "Few studies" in quotes[0]["quote"]


async def test_gap_quotes_skips_closed_full_text_and_stops_on_rate_limit(caplog) -> None:
    failures = {
        "PMC1": NotFoundError("no such article"),
        "PMC2": RuntimeError("boom"),
        "PMC3": RateLimitError("slow down"),
    }

    class Client:
        async def full_text_xml(self, pmcid: str) -> Any:
            raise failures[pmcid]

    works = [{"pmcid": pmcid, "doi": None} for pmcid in failures]
    assert await gaps.gap_quotes(works[:2], europepmc=Client()) == []
    assert "full text of PMC2 failed" in caplog.text
    assert "PMC1" not in caplog.text
    with pytest.raises(RateLimitError):
        await gaps.gap_quotes(works, europepmc=Client())


async def test_build_clusters_full_projection(db, project, monkeypatch) -> None:
    """~60 works with distinct fake embeddings take the UMAP + KMeans path
    (n >= 8, no degenerate fallback)."""
    titles = (
        [f"Modeling lvad flow study {i}" for i in range(20)]
        + [f"Bench heart pump perfusion {i}" for i in range(20)]
        + [f"Lvad bench evaluation {i}" for i in range(20)]
    )
    works60 = [
        oa_work(
            id=f"W1{i:09d}",
            doi=f"10.1234/w{i}",
            title=title,
            publication_year=2020 + (i % 4),
            cited_by_count=i,
        )
        for i, title in enumerate(titles)
    ]
    fake = FakeWorks(works60)

    async def _openalex(*a: Any, **k: Any):
        return type("C", (), {"works": fake})()

    monkeypatch.setattr(clients, "openalex", _openalex)
    monkeypatch.setattr(works, "embed_texts", _bucketed_embed)
    monkeypatch.setattr(mapbuild, "_rerank_fn", lambda: None)

    async def _no_europepmc(*a: Any, **k: Any):
        raise RuntimeError("offline")

    monkeypatch.setattr(clients, "europepmc", _no_europepmc)
    await _harvest(db, project, None)
    result = await mapbuild.run_build(_NoHandle(), project, project.map_spec or {})

    assert result["papers"] == 60
    assert result["skipped_noise"] == 0
    built = await mapbuild.load_artifact(db, project.id, "map.json")
    assert built is not None
    clusters = built["clusters"]
    assert len(clusters) > 1
    assert sum(c["n"] for c in clusters) == 60
    assert all(c["x"] >= 0 and c["x"] <= 1 and c["y"] >= 0 and c["y"] <= 1 for c in clusters)
    assert all(isinstance(c["noise"], bool) and isinstance(c["terms"], list) for c in clusters)
    assert all(isinstance(c["topics"], dict) and isinstance(c["consensus"], list) for c in clusters)
    xs = {p["x"] for p in built["papers"]}
    ys = {p["y"] for p in built["papers"]}
    # The projection is not the degenerate all-centre fallback.
    assert len(xs) > 1 and len(ys) > 1
    assert all(0 <= p["x"] <= 1 and 0 <= p["y"] <= 1 for p in built["papers"])
    assert {p["cluster"] for p in built["papers"]} == {c["id"] for c in clusters}


async def _bucketed_embed(texts: list[str]) -> list[list[float]]:
    """Three well-separated one-hot directions by title bucket, so UMAP and
    KMeans see real structure without any model call."""

    def bucket(text: str) -> int:
        if "Modeling" in text:
            return 0
        if "Bench heart" in text:
            return 1
        return 2

    return [[1.0 if i == bucket(text) else 0.0 for i in range(384)] for text in texts]
