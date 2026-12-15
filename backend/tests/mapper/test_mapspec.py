"""mapspec: validation, clause assembly, calibration defaults, hashes."""

from journal_browser.services.mapper import mapspec

# compile.py (slice C) exists in this tree; term clauses go through it.


def spec() -> dict:
    return {
        "rows": [
            {
                "id": "silico",
                "label": "In silico",
                "abstraction": "in silico",
                "query": 'foo AND "bar baz"',
            },
            {
                "id": "vivo",
                "label": "In vivo",
                "abstraction": "in vivo",
                "terms": ["organ perfusion", "x"],
            },
        ],
        "columns": [
            {"id": "lvad", "label": "LVAD", "kind": "device", "query": "lvad"},
            {"id": "heart", "label": "Heart", "kind": "organ", "terms": ["heart"]},
        ],
        "probes": [{"id": "p1", "label": "Blood pump", "query": "blood pump"}],
    }


def test_validate_clean() -> None:
    assert mapspec.validate(spec()) == []


def test_validate_collects_problems() -> None:
    bad = {
        "rows": [
            {"id": "UPPER", "label": "", "query": "x"},
            {"id": "dup", "label": "A", "query": "x", "abstraction": "clinically"},
            {"id": "dup", "label": "B", "query": "x"},
            {"id": "pat", "label": "P", "query": "x", "patterns": ["ok[0-9]+", "("]},
        ],
        "columns": [{"id": "c1", "label": "C", "query": "x", "kind": "machine"}],
        "probes": [{"id": "p1", "label": "P"}],
        "institution": {"groups": ["g"], "pattern": "x"},
    }
    errors = " ".join(mapspec.validate(bad))
    assert "UPPER" in errors
    assert "label is missing" in errors
    assert "used twice" in errors
    assert "abstraction" in errors
    assert "bad tag pattern" in errors
    assert "kind must be device or organ" in errors
    assert "needs a query or terms" in errors


def test_validate_not_an_object() -> None:
    assert mapspec.validate([]) == ["the specification must be an object"]  # ty: ignore[invalid-argument-type]


def test_axis_clause_query_wins_over_terms() -> None:
    axis = {"query": "custom", "terms": ["a", "b"]}
    assert mapspec.axis_clause(axis) == "custom"


def test_axis_clause_terms_are_compiled() -> None:
    clause = mapspec.axis_clause(spec()["rows"][1])
    # compile.py quotes multi-word terms and keeps bare single words.
    assert '"organ perfusion"' in clause and "x" in clause


def test_scope_is_or_over_columns() -> None:
    scope = mapspec.scope_clause(spec())
    assert scope == "(lvad) OR (heart)"


def test_cell_clause_ands_row_column_scope() -> None:
    cell = mapspec.cell_clause("rowq", "colq", spec())
    assert cell == "(rowq) AND (colq) AND ((lvad) OR (heart))"


def test_search_filters_institution_filter() -> None:
    plain = mapspec.search_filters("q")
    assert plain == {"title_and_abstract.search": "q"}
    scoped = mapspec.search_filters("q", "I123")
    assert scoped["institutions.id"] == "I123"


def test_calibration_defaults_and_overrides() -> None:
    defaults = mapspec.calibration({})
    assert defaults == {
        "min_expected": 20.0,
        "gap_papers": 5.0,
        "deficit_ratio": 0.5,
        "surplus_ratio": 2.0,
    }
    custom = mapspec.calibration({"calibration": {"min_expected": 3}})
    assert custom["min_expected"] == 3.0


def test_top_n_clamps() -> None:
    assert mapspec.top_n({}, "cell") == 25
    assert mapspec.top_n({}, "probe") == 50
    assert mapspec.top_n({"limits": {"cell_top": 999}}, "cell") == 100
    assert mapspec.top_n({"limits": {"cell_top": 0}}, "cell") == 1
    assert mapspec.top_n({"limits": {"cell_top": "junk"}}, "cell") == 25


def test_spec_hash_stable_and_sensitive() -> None:
    a = mapspec.spec_hash(spec())
    assert a == mapspec.spec_hash(spec())
    changed = spec()
    changed["rows"][0]["query"] = "other"
    assert a != mapspec.spec_hash(changed)
    assert len(a) == 16


def test_axes_dropped_without_id() -> None:
    messy = {"rows": [{"label": "no id"}, {"id": "ok", "label": "Ok", "query": "x"}]}
    assert [r["id"] for r in mapspec.rows(messy)] == ["ok"]
