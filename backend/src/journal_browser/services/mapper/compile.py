"""Compile the mapper query tree into OpenAlex filter params and a
database-neutral query string.

The query tree is the project's ``query_tree`` JSONB column. Shape::

    {
      "concepts": [
        {"id": "b1", "label": "Mock loops", "enabled": true,
         "terms": [
           {"id": "t1", "text": "mock circulatory loop",
            "field": "ta", "mode": "phrase", "enabled": true}
         ]}
      ],
      "not": {"terms": [{"id": "n1", "text": "in silico",
                         "field": "ta", "mode": "phrase", "enabled": true}]}
    }

Concepts are OR blocks of terms, combined with AND between concepts;
``not`` is one flat term list. ``field`` is one of :data:`FIELD_KEYS`
(``ta`` is title and abstract, the default). ``mode`` ``phrase`` sends
the text as a quoted phrase (no stemming); ``stem`` sends it bare and
lets the OpenAlex server-side stemmer work. Every reader tolerates
missing keys: the default term is an enabled title-and-abstract phrase.

Verified against api.openalex.org on 2026-12-15: inside one
``*.search`` filter value, ``|`` ORs (and binds tighter than AND), the
uppercase words ``AND`` and ``NOT`` combine, parentheses group, and
``publication_year`` takes dash ranges (``2019-2025``).

Shared with the vocabulary and map slices: :func:`term_clause` and
:func:`scope_filters`. Everything here is pure; no network and no
imports beyond the standard library.
"""

from collections.abc import Mapping
from typing import Any

#: term "field" -> OpenAlex filter key the term value goes into.
FIELD_KEYS: dict[str, str] = {
    "ta": "title_and_abstract.search",
    "title": "title.search",
    "abstract": "abstract.search",
    "fulltext": "fulltext.search",
}
DEFAULT_FIELD = "ta"
DEFAULT_MODE = "phrase"


def normalize_term(term: Mapping[str, Any] | str) -> dict[str, Any]:
    """Tolerant read of one term entry (dict) or a bare string, to the
    shape everything else consumes: ``{text, field, mode}`` with
    defaults filled in. Shared with the vocabulary slice, whose term
    checks need the mode to compare stemmed against exact counts."""
    if isinstance(term, str):
        text, field, mode = term, DEFAULT_FIELD, DEFAULT_MODE
    else:
        text = str(term.get("text") or "").strip()
        field = term.get("field") or DEFAULT_FIELD
        mode = term.get("mode") or DEFAULT_MODE
        if field not in FIELD_KEYS:
            field = DEFAULT_FIELD
        if mode not in ("phrase", "stem"):
            mode = DEFAULT_MODE
    text = " ".join(text.split())
    # Quoting is added per mode; drop quotes pasted by the user. OpenAlex
    # search ignores case, so normalize to lowercase once here.
    text = text.replace('"', " ").strip().lower()
    return {"text": text, "field": field, "mode": mode}


def term_clause(term: Mapping[str, Any] | str) -> str:
    """The OpenAlex search value of one term: a quoted phrase for mode
    ``phrase``, bare text for ``stem``. A plain multi-word string counts
    as a phrase, a plain single word as a stem."""
    norm = normalize_term(term)
    mode = norm["mode"]
    if isinstance(term, str):
        mode = "phrase" if " " in norm["text"] else "stem"
    if not norm["text"]:
        return ""
    if mode == "phrase":
        return f'"{norm["text"]}"'
    return norm["text"]


def term_filter_key(term: Mapping[str, Any] | str) -> str:
    """The OpenAlex filter key of one term's field."""
    norm = normalize_term(term)
    return FIELD_KEYS.get(norm["field"], FIELD_KEYS[DEFAULT_FIELD])


def scope_filters(project: Mapping[str, Any] | Any | None) -> dict[str, Any]:
    """OpenAlex scope filters for a project, from its ``settings`` JSONB.

    Accepts a ``MapperProject`` (or any object with ``.settings``), a
    mapping (its ``settings`` key when present, otherwise the mapping
    itself is the settings), or ``None``. Only set values become
    filters, so the result ANDs cleanly into any query's filter dict.
    Settings keys: ``year_from``/``year_to`` (integers), ``types``,
    ``languages``, ``topic_fields`` (``primary_topic.field.id`` values),
    ``study_designs`` (passed through verbatim), ``require_abstract``,
    ``exclude_retracted`` (default true)."""
    if project is None:
        return {}
    if isinstance(project, Mapping):
        settings = project.get("settings", project)
    else:
        settings = getattr(project, "settings", None)
    if not isinstance(settings, Mapping):
        return {}

    out: dict[str, Any] = {}

    def joined(key: str, filter_key: str) -> None:
        values = [str(v).strip() for v in (settings.get(key) or []) if str(v).strip()]
        if values:
            out[filter_key] = "|".join(values)

    try:
        year_from = int(settings["year_from"]) if settings.get("year_from") is not None else None
        year_to = int(settings["year_to"]) if settings.get("year_to") is not None else None
    except (TypeError, ValueError):
        year_from = year_to = None
    if year_from is not None and year_to is not None:
        out["publication_year"] = f"{year_from}-{year_to}"
    elif year_from is not None:
        out["from_publication_date"] = f"{year_from}-01-01"
    elif year_to is not None:
        out["to_publication_date"] = f"{year_to}-12-31"
    joined("types", "type")
    joined("languages", "language")
    joined("topic_fields", "primary_topic.field.id")
    joined("study_designs", "study_designs")
    if settings.get("require_abstract"):
        out["has_abstract"] = True
    if settings.get("exclude_retracted", True):
        out["is_retracted"] = False
    return out


def _enabled(node: Any) -> bool:
    return bool(node) and node.get("enabled", True)


def _or_group(values: list[str], word_or: bool) -> str:
    sep = " OR " if word_or else "|"
    return "(" + sep.join(values) + ")"


def _field_value(groups: list[str], not_values: list[str], word_or: bool) -> str:
    """One filter key's value: OR groups ANDed, then the NOT group."""
    value = " AND ".join(groups)
    if not_values:
        value = (value + " NOT " if value else "NOT ") + _or_group(not_values, word_or)
    return value


def compile(
    tree: Mapping[str, Any] | None, *, scope: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """Compile a query tree into OpenAlex params.

    Returns ``filter`` (OpenAlex filter dict including ``scope``),
    ``query_string`` (the same query as a word-operator boolean string,
    readable by people and by @iebh/polyglot in the frontend),
    ``warnings`` (one string per problem, e.g. a concept mixing fields),
    and the pieces the count service needs: ``terms``
    (``{id, block_id, key, value}``), ``blocks`` (``{id, filter}``),
    ``not`` (``{id, key, value}``), ``n_terms``, ``n_blocks``. An empty
    tree compiles to no filter at all."""
    tree = tree or {}
    warnings: list[str] = []
    concepts = [c for c in (tree.get("concepts") or []) if _enabled(c)]

    not_raw = tree.get("not")
    if isinstance(not_raw, Mapping):
        not_raw = not_raw.get("terms")

    # field key -> the OR group of each concept that has terms in it
    field_groups: dict[str, list[str]] = {}
    not_values: dict[str, list[str]] = {}
    blocks_out: list[dict[str, Any]] = []
    terms_out: list[dict[str, Any]] = []
    not_out: list[dict[str, Any]] = []

    for index, concept in enumerate(concepts):
        block_id = str(concept.get("id") or f"b{index + 1}")
        block_filter: dict[str, str] = {}
        by_field: dict[str, list[tuple[str, str]]] = {}
        for term in concept.get("terms") or []:
            if not _enabled(term):
                continue
            clause = term_clause(term)
            if not clause:
                continue
            by_field.setdefault(term_filter_key(term), []).append(
                (str(term.get("id") or ""), clause)
            )
        if not by_field:
            continue
        if len(by_field) > 1:
            keys = ", ".join(sorted(by_field))
            warnings.append(
                f"Concept {block_id} mixes fields ({keys}); OpenAlex can only OR terms "
                "within one field, so these groups are ANDed instead of ORed."
            )
        for key, items in by_field.items():
            values = [clause for _, clause in items]
            group = _or_group(values, word_or=False)
            field_groups.setdefault(key, []).append(group)
            block_filter[key] = group
            for term_id, clause in items:
                terms_out.append({"id": term_id, "block_id": block_id, "key": key, "value": clause})
        blocks_out.append({"id": block_id, "filter": block_filter})

    for index, term in enumerate(not_raw or []):
        if not _enabled(term):
            continue
        clause = term_clause(term)
        if not clause:
            continue
        key = term_filter_key(term)
        not_values.setdefault(key, []).append(clause)
        not_out.append({"id": str(term.get("id") or f"n{index + 1}"), "key": key, "value": clause})

    # A NOT block without any concept group excludes half the database;
    # ignore it rather than compile that.
    if not field_groups and not_values:
        not_values = {}
        warnings.append("The NOT block is ignored because the query has no concept blocks.")

    filter_out: dict[str, Any] = {}
    for key in sorted(set(field_groups) | set(not_values)):
        value = _field_value(field_groups.get(key, []), not_values.get(key, []), word_or=False)
        if value:
            filter_out[key] = value
    if scope:
        filter_out.update(scope)

    query_string = " AND ".join(
        value
        for value in (
            _field_value(field_groups.get(key, []), not_values.get(key, []), word_or=True)
            for key in sorted(set(field_groups) | set(not_values))
        )
        if value
    )

    return {
        "filter": filter_out,
        "query_string": query_string,
        "warnings": warnings,
        "terms": terms_out,
        "blocks": blocks_out,
        "not": not_out,
        "n_terms": len(terms_out),
        "n_blocks": len(blocks_out),
    }
