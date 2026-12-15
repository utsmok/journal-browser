"""query.py pure units: term listing, local matching, core coverage,
price previews. No HTTP, no DB."""

from types import SimpleNamespace

from journal_browser.services.mapper import query
from journal_browser.services.mapper.query import (
    _match_tokens,
    _tokens,
    core_coverage,
    price_counts,
    price_harvest,
    terms_of,
)

TREE = {
    "concepts": [
        {
            "id": "b1",
            "enabled": True,
            "terms": [
                {"id": "t1", "text": "mock circulatory loop", "mode": "phrase", "enabled": True},
                {"id": "t2", "text": "MCL", "mode": "stem", "enabled": True},
            ],
        }
    ],
    "not": {"terms": [{"id": "n1", "text": "in silico", "enabled": True}]},
}


def test_terms_of_lists_enabled_terms_with_blocks() -> None:
    terms = terms_of(TREE)
    assert [(t["id"], t["block_id"], t["value"]) for t in terms] == [
        ("t1", "b1", '"mock circulatory loop"'),
        ("t2", "b1", "mcl"),
        ("n1", None, '"in silico"'),
    ]
    assert all(t["key"] == "title_and_abstract.search" for t in terms)


def test_tokens_drop_stopwords() -> None:
    assert _tokens("The Mock Circulatory Loop uses Pulsatile Flow") == [
        "mock",
        "circulatory",
        "loop",
        "uses",
        "pulsatile",
        "flow",
    ]


def test_phrase_matching_is_consecutive() -> None:
    text = _tokens("A mock circulatory loop perfuses a liver")
    assert _match_tokens(text, ["mock", "circulatory", "loop"])
    assert not _match_tokens(text, ["loop", "mock"])


def test_stem_matching_uses_prefix() -> None:
    text = _tokens("Teens and adolescents")
    assert _match_tokens(text, ["teen"])
    assert not _match_tokens(text, ["teenager"])


def test_core_coverage_maps_terms_blocks_and_missed() -> None:
    works = [
        SimpleNamespace(
            id=1, title="A mock circulatory loop study", abstract="renal flow", year=2023
        ),
        SimpleNamespace(id=2, title="Dialysis outcomes", abstract=None, year=2022),
        SimpleNamespace(id=3, title="Aviation safety", abstract=None, year=2021),
    ]
    terms = terms_of(TREE)
    out = core_coverage(works, terms)  # ty: ignore[invalid-argument-type]
    # work 1 matches the phrase; the stem mcl prefix-matches nothing here
    assert out["per_term"]["t1"] == [1]
    assert out["per_block"]["b1"] == [1]
    missed = {row["work_id"]: row for row in out["missed"]}
    assert set(missed) == {2, 3}
    assert missed[2]["missing_blocks"] == ["b1"]
    assert missed[2]["present_terms"] == []
    assert missed[3]["present_terms"] == []
    # no background: unique yields stay empty, candidates still come
    # (with zero rarity to rank them by, longer grams first)
    assert out["unique_term"] == {} and out["expand_block"] == {}
    assert missed[2]["candidates"][0]["text"] == "dialysis outcomes"
    assert missed[2]["candidates"][0]["works"] == 0


def test_core_coverage_background_uniques_and_candidates() -> None:
    tree = {
        "concepts": [
            {
                "id": "b1",
                "terms": [
                    {"id": "t1", "text": "renal", "mode": "stem"},
                    {"id": "t2", "text": "dialysis", "mode": "stem"},
                ],
            },
            {"id": "b2", "terms": [{"id": "t3", "text": "clinic", "mode": "stem"}]},
        ],
        "not": {"terms": []},
    }
    works = [
        SimpleNamespace(id=1, title="Renal dialysis clinic report", abstract=None, year=2023),
        SimpleNamespace(id=2, title="Dialysis at home", abstract=None, year=2022),
        SimpleNamespace(
            id=3,
            title="Aviation safety",
            abstract="a clinic study",
            year=2021,
            topics=[{"scheme": "mesh", "name": "Aviation", "id": "mesh:D004652"}],
        ),
    ]
    out = core_coverage(works, terms_of(tree), background=works)  # ty: ignore[invalid-argument-type]
    # w1 matches the full query: t1+t2 in b1 (neither is unique there),
    # t3 alone in b2; w2 matches dialysis only; w3 clinic only
    assert out["unique_term"] == {"t2": 1, "t3": 2}
    # disabling b2 would add w2 (matches b1 only), disabling b1 adds w3
    assert out["expand_block"] == {"b2": 1, "b1": 1}
    missed = {row["work_id"]: row for row in out["missed"]}
    assert set(missed) == {2, 3}
    # repair candidates: grams of the missed paper that no clause
    # contains, ranked by background rarity (df over the 3 stored papers)
    cands = missed[3]["candidates"]
    texts = [row["text"] for row in cands]
    assert "aviation safety" in texts and "aviation" in texts
    # grams a query term already covers (here: "clinic") are not
    # proposed, not even as part of a longer gram
    assert "clinic" not in texts
    assert "safety clinic" not in texts and "clinic study" not in texts
    # the stored MeSH heading rides along with its id
    mesh = [row for row in cands if row["source"] == "mesh"]
    assert mesh and mesh[0]["text"] == "aviation" and mesh[0]["mesh"] == "D004652"


def test_core_coverage_stem_term_matches_variant() -> None:
    tree = {"concepts": [{"id": "b1", "terms": [{"id": "t2", "text": "oxygen", "mode": "stem"}]}]}
    works = [SimpleNamespace(id=7, title="Oxygenator failure cases", abstract=None, year=2024)]
    out = core_coverage(works, terms_of(tree))  # ty: ignore[invalid-argument-type]
    assert out["per_term"]["t2"] == [7]
    assert out["per_block"]["b1"] == [7]


def test_price_counts_counts_calls() -> None:
    price = price_counts(TREE)
    # per-term and per-block counts (2+1) + total + years + the
    # minus-node count per term and block (2+1) backing unique yields
    assert price["calls"] == {"search": 8}
    assert round(price["usd"], 6) == 0.008
    empty = price_counts({})
    assert empty["calls"] == {}
    assert empty["usd"] == 0


def test_price_harvest_pages() -> None:
    assert price_harvest(None)["pages"] == 1
    assert price_harvest(0)["pages"] == 1
    price = price_harvest(401)
    assert price["pages"] == 5
    assert price["calls"] == {"search": 5}
    assert price["usd"] == 0.005
    assert query.PAGE_SIZE == 100
