"""Co-citation and citing-works tests on the test_cited_api fixture:
counts, cosine/jaccard, search, the pair matrix, the citing list, and
the journals tab's relative_share."""

import pytest

from conftest import requires_db
from journal_browser.services.cache import FACET_CACHE
from test_cited_api import _cited, _fact, cited_api  # noqa: F401


@requires_db
async def test_cocitation_counts(cited_api, client):  # noqa: F811
    resp = await client.get("/api/v1/ut/cited/cocitation?focus=S1111111111")
    assert resp.status_code == 200
    data = resp.json()
    assert data["focus"]["citing_works"] == 2  # w1, w2
    assert data["focus"]["references"] == 3
    assert data["measure"] == "works"
    rows = data["rows"]
    assert [r["source_id"] for r in rows] == ["S2222222222"]  # focus excluded
    top = rows[0]
    assert top["co_citing_works"] == 1  # w1 cites both
    assert top["citing_works"] == 2  # w1, w3
    assert top["cosine"] == pytest.approx(1 / 2)  # 1/sqrt(2*2)
    assert top["jaccard"] == pytest.approx(1 / 3)  # 1/(2+2-1)
    assert top["share_of_focus"] == pytest.approx(0.5)
    assert top["in_publishing_deal"] is False
    assert top["read_access"] is None
    assert data["overlap"] == {"k": 10, "shared": 0, "jaccard_at_k": 0.0}
    assert data["focus"]["publisher"] == "Alpha Publishers"
    assert top["name"] == "Journal B"
    assert top["publisher_name"] == "Beta Books"


@requires_db
async def test_cocitation_by_issn_and_references_measure(cited_api, client):  # noqa: F811
    resp = await client.get("/api/v1/ut/cited/cocitation?focus=1111-1111&measure=references")
    assert resp.status_code == 200
    data = resp.json()
    assert data["focus"]["references"] == 3
    assert data["rows"][0]["co_citing_works"] == 1
    # reference pairs: w1 cites C1 once and C2 once -> 1 pair
    assert data["rows"][0]["cosine"] == pytest.approx(1 / (3 * 2) ** 0.5)


@requires_db
async def test_cocitation_unknown_focus(cited_api, client):  # noqa: F811
    assert (await client.get("/api/v1/ut/cited/cocitation?focus=S9999999999")).status_code == 404


@requires_db
async def test_cocitation_search(cited_api, client):  # noqa: F811
    resp = await client.get("/api/v1/ut/cited/cocitation/search?q=Journal")
    rows = resp.json()["rows"]
    assert {r["source_id"] for r in rows} == {"S1111111111", "S2222222222"}
    top = next(r for r in rows if r["source_id"] == "S1111111111")
    assert top["citing_works"] == 2
    assert top["name"] == "Journal A"
    resp = await client.get("/api/v1/ut/cited/cocitation/search?q=2222-2222")
    assert [r["source_id"] for r in resp.json()["rows"]] == ["S2222222222"]


@requires_db
async def test_cocitation_csv(cited_api, client):  # noqa: F811
    resp = await client.get("/api/v1/ut/cited/cocitation.csv?top=2")
    assert resp.status_code == 200
    lines = resp.text.strip().split("\n")
    assert lines[0] == ("source_a,source_b,name_a,name_b,issn_l_a,issn_l_b,co_citing_works,cosine")
    assert len(lines) == 2
    assert lines[1].startswith("S1111111111,S2222222222,Journal A,Journal B,1111-1111,2222-2222,")
    # co = 1 (w1); cosine = 1 / sqrt(2 * 2)
    assert lines[1].endswith(",1,0.5")


@requires_db
async def test_citing_list(cited_api, client):  # noqa: F811
    resp = await client.get("/api/v1/ut/cited/citing")
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] == 3
    rows = {r["pure_uuid"]: r for r in data["rows"]}
    assert rows["w1"]["references"] == 2
    assert rows["w1"]["journals"] == 2
    assert rows["w1"]["faculties"] == "Science"
    assert rows["w1"]["read_covered_share"] == 0.0
    assert rows["w3"]["journals"] == 1  # C4 has no source
    assert rows["w1"]["type"] == "article"

    resp = await client.get("/api/v1/ut/cited/citing?q=Citing w2")
    assert [r["pure_uuid"] for r in resp.json()["rows"]] == ["w2"]
    resp = await client.get("/api/v1/ut/cited/citing?sort=year")
    assert [r["pure_uuid"] for r in resp.json()["rows"]] == ["w2", "w1", "w3"]


@requires_db
async def test_journals_relative_share(cited_api, client, db):  # noqa: F811
    ut = cited_api
    # The small fixture stays under the 20-reference floor: no relative share.
    resp = await client.get("/api/v1/ut/cited/journals?units=Science&level=faculty")
    assert all(r["relative_share"] is None for r in resp.json()["rows"])

    # Push S1 in the Science selection over the floor: 24 more refs from w1,
    # and 24 refs to S2 from w2 so the institution share differs.
    db.add_all([_cited(f"XS{i:04d}") for i in range(48)])
    await db.flush()
    db.add_all(
        [_fact(ut.id, "w1", f"XS{i:04d}", 2021, 2018, source_id="S1111111111") for i in range(24)]
        + [
            _fact(ut.id, "w2", f"XS{i:04d}", 2021, 2018, source_id="S2222222222")
            for i in range(24, 48)
        ]
    )
    await db.commit()
    FACET_CACHE.clear()

    resp = await client.get("/api/v1/ut/cited/journals?units=Science&level=faculty")
    rows = {r["source_id"]: r for r in resp.json()["rows"]}
    # Science selection: 4 + 24 = 28 facts, S1 has 1 + 24 = 25.
    # Institution: 6 + 48 = 54 facts, S1 has 3 + 24 = 27.
    # relative share = (25/28) / (27/54) = (25 * 54) / (28 * 27)
    assert rows["S1111111111"]["relative_share"] == pytest.approx((25 * 54) / (28 * 27))
    # S2 has 1 ref in the Science selection, 'none' 4: both under the floor.
    assert rows["S2222222222"]["relative_share"] is None
    assert rows["none"]["relative_share"] is None


@requires_db
async def test_cocitation_issn_focus_and_embedding_names(cited_api, client, monkeypatch):  # noqa: F811
    """The focus is given as ISSN-L: its name/publisher resolve like a
    source-id focus, and similar-journal items expose their title as
    `name` (services/search/similar.py returns it under `title`)."""
    import importlib

    co = importlib.import_module("journal_browser.services.cited.cocitation")

    async def fake_similar(session, issn_l, institution_id, *, scopes=None):
        assert scopes == ("all",)
        return {
            "all": [
                {"issn_l": "2222-2222", "title": "Journal B", "similarity": 0.9},
                {"issn_l": "1111-1111", "title": None, "similarity": 0.5},
            ]
        }

    monkeypatch.setattr(co, "similar_journals", fake_similar)
    resp = await client.get("/api/v1/ut/cited/cocitation?focus=1111-1111")
    assert resp.status_code == 200
    data = resp.json()
    assert data["focus"]["name"] == "Journal A"
    assert data["focus"]["source_id"] == "S1111111111"
    emb = {e["issn_l"]: e for e in data["embedding"]}
    assert emb["2222-2222"]["name"] == "Journal B"
    assert emb["1111-1111"]["name"] is None
    assert emb["2222-2222"]["similarity"] == 0.9
    assert data["overlap"] is None or data["overlap"]["k"] == 10


@requires_db
async def test_cocitation_overlap_counts_inclusive_topk(cited_api, client, monkeypatch):  # noqa: F811
    """Overlap compares the top-10 of both lists by normalized ISSN-L,
    ranks inclusive: a journal at co-citation rank 10 must be counted."""
    import importlib

    co = importlib.import_module("journal_browser.services.cited.cocitation")

    async def fake_similar(session, issn_l, institution_id, *, scopes=None):
        assert scopes == ("all",)
        # S2222222222 (issn 2222-2222) is the only co-cited source; put it
        # inside the embedding top-10 with a lowercase, unhyphenated ISSN
        # to pin the normalization on the embedding side.
        return {
            "all": [
                {"issn_l": "9999-9999", "title": f"Filler {i}", "similarity": 0.9} for i in range(9)
            ]
            + [{"issn_l": "22222222", "title": "Journal B", "similarity": 0.4}]
            + [{"issn_l": "8888-8888", "title": "Outside", "similarity": 0.3}]
        }

    monkeypatch.setattr(co, "similar_journals", fake_similar)
    resp = await client.get("/api/v1/ut/cited/cocitation?focus=S1111111111")
    data = resp.json()
    emb = {e["issn_l"]: e for e in data["embedding"]}
    # Rank 10 = last inclusive slot of the co-citation top-k; the
    # embedding item keeps its raw (unnormalized) ISSN key.
    assert emb["22222222"]["cocitation_rank"] == 1
    assert data["overlap"] is not None
    assert data["overlap"]["shared"] == 1
    assert data["overlap"]["jaccard_at_k"] == 0.0526  # 1/19, rounded to 4 dp
