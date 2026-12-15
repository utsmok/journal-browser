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
