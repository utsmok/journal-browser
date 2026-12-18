"""bibliocanon merge methods: citation edges, id-to-DOI mapping, and
version roll-up. Pure tests: no database, no HTTP."""

from bibliocanon.adapters.work.openalex import doi_map
from bibliocanon.edges import EdgeObservation, merge_edges
from bibliocanon.model import ClusterLink, LinkKind, Pid
from bibliocanon.versions import rollup_edges, version_groups

from .helpers import fused_work


class _FakeWorksResource:
    """works.batch_get stand-in: hands back the prepared entities."""

    def __init__(self, works_by_id: dict) -> None:
        self._works = works_by_id
        self.calls: list[list[str]] = []

    async def batch_get(self, ids, *, select=None, batch_size=None):
        assert batch_size == 100
        self.calls.append(list(ids))
        return {wid: self._works[wid] for wid in ids if wid in self._works}


class _FakeOpenAlexClient:
    def __init__(self, works_by_id: dict) -> None:
        self.works = _FakeWorksResource(works_by_id)


class _OpenAlexWork:
    def __init__(self, doi: str | None) -> None:
        self.doi = doi


async def test_merge_edges_counts_sources_and_ranks_reference_lists() -> None:
    merged = merge_edges(
        [
            EdgeObservation("A", "B", "openalex", from_reference_list=True),
            EdgeObservation("A", "B", "opencitations", from_reference_list=False),
            EdgeObservation("A", "B", "openalex", from_reference_list=False),
            EdgeObservation("B", "C", "openalex", from_reference_list=False),
            EdgeObservation("C", "C", "openalex", from_reference_list=True),
        ]
    )
    assert [(edge.citing, edge.cited) for edge in merged] == [("A", "B"), ("B", "C")]
    ab = merged[0]
    assert ab.sources == ("openalex", "opencitations")
    assert ab.confidence == 2
    # The reference-list observation outranks the citation-list inference.
    assert ab.from_reference_list is True
    assert merged[1].from_reference_list is False


async def test_doi_map_batches_and_normalizes() -> None:
    client = _FakeOpenAlexClient(
        {"W1": _OpenAlexWork("https://doi.org/10.1234/Alpha"), "W2": _OpenAlexWork(None)}
    )
    out = await doi_map(client, ["W1", "https://openalex.org/W2", "W3"])
    assert out == {"W1": "10.1234/alpha", "W2": None}
    # One batched call carrying the bare normalized ids; W3 stays in the
    # call and is absent from the answer.
    assert client.works.calls == [["W1", "W2", "W3"]]


def _linked(preprint, vor) -> None:
    preprint.links = [
        ClusterLink(kind=LinkKind.VERSION, pid=Pid(scheme="doi", value="10.1234/vor"))
    ]


def _preprint_and_vor():
    preprint = fused_work(id="W1", doi="10.1234/preprint", publication_year=2022)
    vor = fused_work(id="W2", doi="10.1234/vor", publication_year=2023)
    _linked(preprint, vor)
    return preprint, vor


async def test_version_groups_pick_latest_year() -> None:
    preprint, vor = _preprint_and_vor()
    groups = version_groups([preprint, vor])
    assert set(groups) == {preprint.canonical_id, vor.canonical_id}
    group = groups[preprint.canonical_id]
    # The 2023 version of record represents the group.
    assert group.primary == vor.canonical_id
    assert group.members == {preprint.canonical_id, vor.canonical_id}


async def test_rollup_merges_versions_into_one_edge() -> None:
    preprint, vor = _preprint_and_vor()
    groups = version_groups([preprint, vor])
    other = fused_work(id="W3", doi="10.1234/other")
    edges = merge_edges(
        [
            EdgeObservation(preprint.canonical_id, other.canonical_id, "openalex", True),
            EdgeObservation(vor.canonical_id, other.canonical_id, "crossref", True),
        ]
    )
    rolled = rollup_edges(edges, groups)
    assert len(rolled) == 1
    assert (rolled[0].citing, rolled[0].cited) == (vor.canonical_id, other.canonical_id)
    assert rolled[0].sources == ("crossref", "openalex")


async def test_rollup_drops_edges_inside_one_group() -> None:
    preprint, vor = _preprint_and_vor()
    groups = version_groups([preprint, vor])
    edges = merge_edges([EdgeObservation(preprint.canonical_id, vor.canonical_id, "openalex")])
    assert rollup_edges(edges, groups) == []
