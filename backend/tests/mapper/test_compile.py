"""compile.py: term clauses, scope filters, tree compilation. Pure."""

from types import SimpleNamespace

from journal_browser.services.mapper.compile import (
    compile,
    normalize_term,
    scope_filters,
    term_clause,
    term_filter_key,
)


def test_term_clause_modes() -> None:
    assert (
        term_clause({"text": "mock circulatory loop", "mode": "phrase"})
        == '"mock circulatory loop"'
    )
    assert term_clause({"text": "oxygenator", "mode": "stem"}) == "oxygenator"
    assert term_clause({"text": "oxygenator", "mode": "phrase"}) == '"oxygenator"'
    # bare strings: multi-word -> phrase, single word -> stem
    assert term_clause("mock circulatory loop") == '"mock circulatory loop"'
    assert term_clause("oxygenator") == "oxygenator"
    # pasted quotes are dropped, quoting comes from the mode
    assert term_clause({"text": '"blood damage"', "mode": "phrase"}) == '"blood damage"'
    assert term_clause({"text": "  Many   words  "}) == '"many words"'
    assert term_clause({"text": "", "mode": "phrase"}) == ""


def test_term_fields() -> None:
    assert term_filter_key({"text": "x"}) == "title_and_abstract.search"
    assert term_filter_key({"text": "x", "field": "title"}) == "title.search"
    assert term_filter_key({"text": "x", "field": "fulltext"}) == "fulltext.search"
    # unknown field falls back to ta
    assert term_filter_key({"text": "x", "field": "nope"}) == "title_and_abstract.search"
    assert normalize_term({"text": "x", "field": "nope", "mode": "weird"}) == {
        "text": "x",
        "field": "ta",
        "mode": "phrase",
    }


def test_scope_filters_shapes() -> None:
    assert scope_filters(None) == {}
    assert scope_filters({}) == {"is_retracted": False}
    settings = {
        "year_from": 2019,
        "year_to": 2025,
        "types": ["article", "review"],
        "languages": ["en"],
        "topic_fields": ["fields/03"],
        "require_abstract": True,
    }
    project = SimpleNamespace(settings=settings)
    out = scope_filters(project)
    assert out == {
        "publication_year": "2019-2025",
        "type": "article|review",
        "language": "en",
        "primary_topic.field.id": "fields/03",
        "has_abstract": True,
        "is_retracted": False,
    }
    # open-ended year bounds use the date filters
    one_sided = scope_filters({"settings": {"year_from": 2019, "exclude_retracted": False}})
    assert one_sided == {"from_publication_date": "2019-01-01"}
    upper = scope_filters({"year_to": 2020})
    assert upper == {"to_publication_date": "2020-12-31", "is_retracted": False}
    # a plain settings dict (no "settings" key) is the settings itself
    assert scope_filters({"year_from": 2019})["from_publication_date"] == "2019-01-01"
    # garbage years are dropped, not raised
    assert scope_filters({"year_from": "x"}) == {"is_retracted": False}


TREE = {
    "concepts": [
        {
            "id": "b1",
            "label": "Mock loops",
            "enabled": True,
            "terms": [
                {"id": "t1", "text": "mock circulatory loop", "mode": "phrase", "enabled": True},
                {"id": "t2", "text": "MCL", "mode": "stem", "enabled": True},
                {"id": "t3", "text": "disabled term", "enabled": False},
            ],
        },
        {
            "id": "b2",
            "enabled": False,
            "terms": [{"id": "t4", "text": "off block", "enabled": True}],
        },
    ],
    "not": {"terms": [{"id": "n1", "text": "in silico", "mode": "phrase", "enabled": True}]},
}


def test_compile_single_field() -> None:
    result = compile(TREE, scope={"publication_year": "2019-2025"})
    assert result["filter"] == {
        "title_and_abstract.search": '("mock circulatory loop"|mcl) NOT ("in silico")',
        "publication_year": "2019-2025",
    }
    assert result["query_string"] == '("mock circulatory loop"|mcl) NOT ("in silico")'
    assert result["warnings"] == []
    assert result["n_terms"] == 2
    assert result["n_blocks"] == 1
    assert [t["id"] for t in result["terms"]] == ["t1", "t2"]
    assert result["blocks"][0]["id"] == "b1"
    assert result["not"] == [
        {
            "id": "n1",
            "key": "title_and_abstract.search",
            "value": '"in silico"',
        }
    ]


def test_compile_and_between_concepts() -> None:
    tree = {
        "concepts": [
            {"id": "b1", "terms": [{"text": "a", "mode": "stem"}, {"text": "b", "mode": "stem"}]},
            {"id": "b2", "terms": [{"text": "c", "mode": "stem"}]},
        ]
    }
    result = compile(tree)
    assert result["filter"] == {"title_and_abstract.search": "(a|b) AND (c)"}
    assert result["query_string"] == "(a|b) AND (c)"


def test_compile_mixed_field_block_warns() -> None:
    tree = {"concepts": [{"id": "b1", "terms": [{"text": "a", "field": "title"}, {"text": "b"}]}]}
    result = compile(tree)
    assert result["filter"] == {
        "title.search": '("a")',
        "title_and_abstract.search": '("b")',
    }
    assert len(result["warnings"]) == 1
    assert "b1" in result["warnings"][0]
    assert result["blocks"][0]["filter"] == result["filter"]


def test_compile_empty_and_not_only() -> None:
    empty = compile({})
    assert empty["filter"] == {}
    assert empty["query_string"] == ""
    assert empty["n_terms"] == 0
    assert compile(None)["filter"] == {}
    not_only = compile({"concepts": [], "not": {"terms": [{"text": "x"}]}})
    assert not_only["filter"] == {}
    assert not_only["warnings"] == [
        "The NOT block is ignored because the query has no concept blocks."
    ]


def test_compile_accepts_flat_not_list() -> None:
    result = compile({"concepts": [{"terms": [{"text": "a"}]}], "not": [{"text": "x"}]})
    assert result["filter"] == {"title_and_abstract.search": '("a") NOT ("x")'}
    assert result["not"][0]["id"] == "n1"


def test_compile_not_across_fields() -> None:
    tree = {
        "concepts": [{"terms": [{"text": "a"}]}],
        "not": {"terms": [{"text": "x", "field": "title"}]},
    }
    result = compile(tree)
    assert result["filter"] == {
        "title_and_abstract.search": '("a")',
        "title.search": 'NOT ("x")',
    }


def test_term_mesh_and_short_id() -> None:
    from journal_browser.services.mapper.compile import short_id, term_mesh

    assert term_mesh({"text": "malaria", "ids": {"mesh": "mesh:D015180"}}) == "D015180"
    assert term_mesh({"text": "malaria", "ids": {"mesh": "https://mesh/D015180/"}}) == "D015180"
    assert term_mesh({"text": "malaria"}) is None
    assert term_mesh("bare") is None
    assert short_id("https://openalex.org/T10077") == "T10077"
    assert short_id("T10077") == "T10077"


MESH_TREE = {
    "concepts": [
        {
            "id": "b1",
            "terms": [
                # a MeSH-grounded heading plus a free-text phrase
                {
                    "id": "t1",
                    "text": "malaria",
                    "mode": "stem",
                    "enabled": True,
                    "ids": {"mesh": "D015180"},
                },
                {"id": "t2", "text": "mock circulatory loop", "mode": "phrase"},
            ],
        },
        {"id": "b2", "terms": [{"id": "t3", "text": "oxygenator", "mode": "stem"}]},
    ],
    "not": {"terms": [{"id": "n1", "text": "in silico", "mode": "phrase"}]},
}


def test_pubmed_query() -> None:
    from journal_browser.services.mapper.compile import pubmed_query

    out = pubmed_query(MESH_TREE)
    assert out["warnings"] == []
    assert out["query"] == (
        '("malaria"[MeSH Terms] OR "mock circulatory loop"[tiab]) '
        'AND (oxygenator[tiab]) NOT ("in silico"[tiab])'
    )


def test_pubmed_field_tags_and_multword_stem() -> None:
    from journal_browser.services.mapper.compile import pubmed_query

    tree = {
        "concepts": [
            {
                "id": "b1",
                "terms": [
                    {"id": "t1", "text": "blood pumps", "field": "title", "mode": "phrase"},
                    {"id": "t2", "text": "renal replacement", "mode": "stem"},
                    {"id": "t3", "text": "trial results", "field": "fulltext", "mode": "phrase"},
                ],
            }
        ]
    }
    out = pubmed_query(tree)
    assert out["query"] == (
        '("blood pumps"[ti] OR (renal[tiab] AND replacement[tiab]) OR "trial results"[tiab])'
    )
    assert out["warnings"] == [
        "PubMed has no full-text field; the term searches title and abstract."
    ]


def test_epmc_query() -> None:
    from journal_browser.services.mapper.compile import epmc_query

    out = epmc_query(MESH_TREE)
    assert out["query"] == (
        '("malaria"[Mesh] OR "mock circulatory loop") AND (oxygenator) NOT ("in silico")'
    )
    fielded = {
        "concepts": [
            {
                "id": "b1",
                "terms": [
                    {"id": "t1", "text": "blood pumps", "field": "title", "mode": "phrase"},
                    {"id": "t2", "text": "fluid transport", "field": "abstract", "mode": "stem"},
                    {"id": "t3", "text": "methods", "field": "fulltext", "mode": "stem"},
                ],
            }
        ]
    }
    out = epmc_query(fielded)
    assert out["query"] == (
        '("blood pumps"[TITLE] OR (fluid[ABSTRACT] AND transport[ABSTRACT]) OR methods[FT])'
    )


def test_s2_query() -> None:
    from journal_browser.services.mapper.compile import s2_query

    out = s2_query(MESH_TREE)
    assert out["query"] == ('("malaria" | "mock circulatory loop") + (oxygenator) -("in silico")')
    fielded = {
        "concepts": [{"id": "b1", "terms": [{"id": "t1", "text": "blood pumps", "field": "title"}]}]
    }
    out = s2_query(fielded)
    assert out["query"] == '("blood pumps")'
    assert out["warnings"] == [
        "Semantic Scholar bulk search reads only title and abstract; the field choice is ignored."
    ]


def test_dialects_empty_tree() -> None:
    from journal_browser.services.mapper.compile import dialects

    for _name, out in dialects({}).items():
        assert out["query"] == ""
        assert out["warnings"] == []


def test_compile_concept_grounding_filter() -> None:
    tree = {
        "concepts": [
            {
                "id": "b1",
                "label": "Disease",
                "terms": [{"id": "t1", "text": "malaria", "mode": "stem"}],
                "grounding": {
                    "topics": [{"id": "https://openalex.org/T10077", "name": "Malaria"}],
                    "keywords": [{"id": "K1608", "name": "Malaria"}],
                    "mesh": [{"id": "D015180", "name": "Malaria"}],
                },
                "grounding_filter": True,
            },
            {"id": "b2", "terms": [{"id": "t2", "text": "vaccine", "mode": "stem"}]},
        ]
    }
    result = compile(tree)
    assert result["filter"] == {
        "topics.id": "(T10077)",
        "keywords.id": "(K1608)",
        "title_and_abstract.search": '("Malaria") AND (vaccine)',
    }
    # the grounded block's text terms do not compile; the block counts
    # through its grounding filters
    assert result["terms"] == [
        {"id": "t2", "block_id": "b2", "key": "title_and_abstract.search", "value": "vaccine"}
    ]
    assert result["n_terms"] == 1 and result["n_blocks"] == 2
    assert result["blocks"][0] == {
        "id": "b1",
        "filter": {
            "topics.id": "(T10077)",
            "keywords.id": "(K1608)",
            "title_and_abstract.search": '("Malaria")',
        },
        "grounding": True,
    }
    # the export string carries names, not raw ids
    # topic, keyword and MeSH displays AND together; ids show as names
    assert result["query_string"] == '("Malaria") AND ("Malaria") AND (vaccine) AND ("Malaria")'
    assert any("MeSH filter" in warning for warning in result["warnings"])
    assert any("grounding filters" in warning for warning in result["warnings"])

    # grounding present but the filter off: plain text compile
    off = compile({**tree, "concepts": [{**tree["concepts"][0], "grounding_filter": False}]})
    assert off["filter"] == {"title_and_abstract.search": "(malaria)"}
    assert off["n_terms"] == 1

    # bare-string grounding entries tolerate as ids
    strings = compile(
        {
            "concepts": [
                {
                    "id": "b1",
                    "terms": [],
                    "grounding": {"topics": ["https://openalex.org/T10077"]},
                    "grounding_filter": True,
                }
            ]
        }
    )
    assert strings["filter"] == {"topics.id": "(T10077)"}
    assert strings["query_string"] == '("T10077")'
