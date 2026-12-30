"""grounding.py: source matches with evidence types and degradation."""

from typing import Any

from journal_browser.services.mapper import grounding


class FakeOpenAlex:
    def __init__(
        self, autocomplete_rows: list[Any], keyword_rows: list[Any], *, has_text: bool = False
    ):
        self._autocomplete = autocomplete_rows
        self._keywords = keyword_rows
        self.has_text = has_text

    async def autocomplete(self, query, *, entity_type=None, filters=None):
        return self._autocomplete

    @property
    def keywords(self):
        return self

    async def search(self, *, query=None, select=None, page_size=None):
        return _Page(self._keywords)

    async def text(self, title, abstract=None):
        return _Aboutness()


class _Page:
    def __init__(self, results):
        self.results = results


class _AcRow:
    def __init__(self, name, works_count, id):
        self.display_name = name
        self.works_count = works_count
        self.id = id


class _KwRow:
    def __init__(self, name, works_count, id):
        self.display_name = name
        self.works_count = works_count
        self.id = id


class _Aboutness:
    def __init__(self) -> None:
        self.keywords = []
        self.topics = []
        self.primary_topic = None


class FakeMesh:
    @property
    def mesh(self):
        return self

    @property
    def lookup(self):
        return self

    async def descriptors(self, label, *, match="exact", limit=None):
        return [_Hit("http://id.nlm.nih.gov/mesh/D000001", "Machine-Oxygenators")]

    async def details(self, descriptor, *, includes=None):
        return _Details(
            terms=[
                _Term("Oxygenators", preferred=True),
                _Term("Membrane Oxygenators", preferred=False),
            ]
        )


class _Hit:
    def __init__(self, resource, label):
        self.resource = resource
        self.label = label


class _Term:
    def __init__(self, label, preferred):
        self.label = label
        self.preferred = preferred


class _Details:
    def __init__(self, terms):
        self.terms = terms


class FakePubmed:
    @property
    def ids(self):
        return self

    async def search(self, *, query=None, **_kw):
        return _PubmedPage(meta={"querytranslation": "oxygenator[MeSH Terms] OR oxygenator[tiab]"})


class _PubmedPage:
    def __init__(self, meta):
        self.meta = meta


class FakeOls:
    """Answers with no ontology hits."""

    async def search(self, q, *, ontology=None, exact=False, rows=None):
        return _Page([])


class FakePubtator:
    """Answers with no entity matches."""

    @property
    def entities(self):
        return self

    async def autocomplete(self, query, *, concept=None, limit=None):
        return []


#: Sources that answer nothing unless a test names them, so no test in this
#: module waits on a live API.
_OFFLINE = {"ols": FakeOls, "pubtator": FakePubtator}


def _patch(monkeypatch, **sources) -> None:
    clients = {source: cls() for source, cls in _OFFLINE.items()} | sources
    for source, client in clients.items():

        async def _get(c=client):
            return c

        monkeypatch.setattr(grounding.mapper_clients, source, _get)


async def test_openalex_and_keyword_matches(monkeypatch) -> None:
    ac = _AcRow("membrane oxygenator", 2028, "https://openalex.org/keywords/membrane-oxygenator")
    kw = _KwRow("oxygenation", 23499, "https://openalex.org/keywords/oxygenation")
    _patch(monkeypatch, openalex=FakeOpenAlex([ac], [kw]), mesh=FakeMesh(), pubmed=FakePubmed())
    out = await grounding.ground_terms(["oxygenator"])
    row = out[0]
    names = {m["name"] for m in row["matches"]}
    assert "membrane oxygenator" in names
    assert "oxygenation" in names
    keyword_match = next(m for m in row["matches"] if m["name"] == "membrane oxygenator")
    assert keyword_match["works_count"] == 2028
    assert keyword_match["evidence"] == "openalex-keyword"
    assert row["unavailable"] == []


async def test_mesh_descriptor_and_entry_terms(monkeypatch) -> None:
    _patch(monkeypatch, openalex=FakeOpenAlex([], []), mesh=FakeMesh(), pubmed=FakePubmed())
    out = await grounding.ground_terms(["oxygenator"])
    matches = out[0]["matches"]
    mesh_rows = [m for m in matches if m["source"] == "mesh"]
    assert any(
        m["evidence"] == "mesh-descriptor" and m["name"] == "Machine-Oxygenators" for m in mesh_rows
    )
    entry_names = {m["name"] for m in mesh_rows if m["evidence"] == "mesh-entry-term"}
    assert "Membrane Oxygenators" in entry_names


async def test_pubmed_mapping_synonym(monkeypatch) -> None:
    _patch(monkeypatch, openalex=FakeOpenAlex([], []), mesh=FakeMesh(), pubmed=FakePubmed())
    out = await grounding.ground_terms(["oxygenator"])
    pubmed_rows = [m for m in out[0]["matches"] if m["source"] == "pubmed"]
    assert len(pubmed_rows) == 1
    assert pubmed_rows[0]["evidence"] == "pubmed-mapping"
    assert "MeSH Terms" in pubmed_rows[0]["name"]


async def test_ols_and_pubtator_matches(monkeypatch) -> None:
    class FakeOls:
        async def search(self, q, *, ontology=None, exact=False, rows=None):
            return _Page(
                [
                    _OlsTerm(
                        label="extracorporeal membrane oxygenation",
                        ontology_name="efo",
                        iri="http://www.ebi.ac.uk/efo/EFO_0007487",
                        synonyms=["ECMO"],
                    )
                ]
            )

    class _OlsTerm:
        def __init__(self, label, ontology_name, iri, synonyms):
            self.label = label
            self.ontology_name = ontology_name
            self.iri = iri
            self.obo_id = None
            self.synonyms = synonyms

    class FakePubtator:
        @property
        def entities(self):
            return self

        async def autocomplete(self, query, *, concept=None, limit=None):
            return [
                _EntityMatch(
                    name="oxygenator",
                    biotype="chemical",
                    id="@CHEMICAL_oxygenator",
                    db="MESH",
                    db_id="D000001",
                )
            ]

    class _EntityMatch:
        def __init__(self, name, biotype, id, db, db_id):
            self.name = name
            self.biotype = biotype
            self.id = id
            self.db = db
            self.db_id = db_id

    _patch(
        monkeypatch,
        openalex=FakeOpenAlex([], []),
        mesh=FakeMesh(),
        pubmed=FakePubmed(),
        ols=FakeOls(),
        pubtator=FakePubtator(),
    )
    out = await grounding.ground_terms(["ECMO"])
    matches = out[0]["matches"]
    assert any(
        m["source"] == "ols" and m["evidence"] == "ols-synonym" and m["name"] == "ECMO"
        for m in matches
    )
    assert any(m["source"] == "pubtator" and m["name"] == "oxygenator" for m in matches)


async def test_source_failure_degrades_to_unavailable(monkeypatch) -> None:
    _patch(monkeypatch, openalex=FakeOpenAlex([], []), pubmed=FakePubmed())

    async def broken_mesh():
        raise RuntimeError("mesh down")

    monkeypatch.setattr(grounding.mapper_clients, "mesh", broken_mesh)
    out = await grounding.ground_terms(["oxygenator"])
    row = out[0]
    assert row["matches"]  # openalex and pubmed still answered
    assert any(u["source"] == "mesh" for u in row["unavailable"])


async def test_similar_terms_from_pool(monkeypatch) -> None:
    _patch(monkeypatch, openalex=FakeOpenAlex([], []), mesh=FakeMesh(), pubmed=FakePubmed())
    pool = {
        "oxygenator": [1.0, 0.0],
        "membrane oxygenator": [0.95, 0.05],
        "teen": [0.0, 1.0],
    }
    out = await grounding.ground_terms(["oxygenator"], pool=pool)
    similar = out[0]["similar"]
    assert [s["text"] for s in similar] == ["membrane oxygenator"]
