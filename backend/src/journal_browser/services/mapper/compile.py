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


def term_mesh(term: Mapping[str, Any] | str) -> str | None:
    """The MeSH descriptor id of a term (``ids.mesh`` on the term
    entry), normalized to its short form. ``None`` when the term
    carries none. The id only marks the term as a MeSH heading; the
    compilers query the heading name."""
    if isinstance(term, Mapping):
        ids = term.get("ids")
        if isinstance(ids, Mapping):
            mesh = str(ids.get("mesh") or "").strip()
            if mesh:
                return short_id(mesh)
    return None


def short_id(value: str) -> str:
    """The short form of an id: the last path segment, without a
    scheme prefix, so grounding entries accept
    ``https://openalex.org/T10077``, ``mesh:D015180`` and ``T10077``."""
    value = value.strip().rstrip("/")
    if "/" in value:
        value = value.rsplit("/", 1)[-1]
    if ":" in value:
        value = value.rsplit(":", 1)[-1]
    return value


def concept_grounding(concept: Mapping[str, Any]) -> dict[str, list[dict[str, str]]]:
    """Tolerant read of a concept's ``grounding`` entry: ``mesh``,
    ``topics`` and ``keywords`` lists of ``{id, name}`` (bare strings
    count as ids without names). Unknown kinds and empty names are
    dropped; ids are normalized to their short form."""
    raw = concept.get("grounding")
    if not isinstance(raw, Mapping):
        return {}
    out: dict[str, list[dict[str, str]]] = {}
    for kind in ("mesh", "topics", "keywords"):
        entries: list[dict[str, str]] = []
        for item in raw.get(kind) or []:
            if isinstance(item, Mapping):
                entry_id = short_id(str(item.get("id") or "")).strip()
                name = " ".join(str(item.get("name") or "").split()).strip()
                if entry_id or name:
                    entries.append({"id": entry_id, "name": name})
            elif str(item).strip():
                entries.append({"id": short_id(str(item)), "name": ""})
        if entries:
            out[kind] = entries
    return out


def _grounding_filters(
    grounding: dict[str, list[dict[str, str]]], warnings: list[str], block_id: str
) -> dict[str, str]:
    """OpenAlex filter clauses for one concept's grounding: topic and
    keyword ids ORed per filter key, MeSH headings as quoted name
    searches (the works index has no MeSH filter)."""
    out: dict[str, str] = {}
    topics = [e["id"] for e in grounding.get("topics", []) if e["id"]]
    if topics:
        out["topics.id"] = _or_group(topics, word_or=False)
    keywords = [e["id"] for e in grounding.get("keywords", []) if e["id"]]
    if keywords:
        out["keywords.id"] = _or_group(keywords, word_or=False)
    mesh_names = [e["name"] for e in grounding.get("mesh", []) if e["name"]]
    if mesh_names:
        out["title_and_abstract.search"] = _or_group(
            [f'"{name}"' for name in mesh_names], word_or=False
        )
        if topics or keywords:
            warnings.append(
                f"Concept {block_id}: OpenAlex has no MeSH filter, so the MeSH headings "
                "search as quoted names ANDed with the topic and keyword filters "
                "instead of ORed with them."
            )
    return out


def _grounding_display(
    grounding: dict[str, list[dict[str, str]]], key: str, filter_group: str
) -> str:
    """The display form of one grounding filter group: quoted names
    where the filter carries raw ids, the filter group unchanged when
    it already holds names (MeSH) or nothing usable."""
    if key == "topics.id":
        kind = "topics"
    elif key == "keywords.id":
        kind = "keywords"
    else:
        return filter_group
    names = [f'"{e["name"] or e["id"]}"' for e in grounding.get(kind, [])]
    return _or_group(names, word_or=False) if names else filter_group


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

    # field key -> the OR group of each concept that has terms in it;
    # display_groups mirrors it with names in place of raw ids, for the
    # human- and polyglot-readable query string.
    field_groups: dict[str, list[str]] = {}
    display_groups: dict[str, list[str]] = {}
    not_values: dict[str, list[str]] = {}
    blocks_out: list[dict[str, Any]] = []
    terms_out: list[dict[str, Any]] = []
    not_out: list[dict[str, Any]] = []

    for index, concept in enumerate(concepts):
        block_id = str(concept.get("id") or f"b{index + 1}")
        grounding = concept_grounding(concept)
        block_filter: dict[str, str] = {}
        by_field: dict[str, list[tuple[str, str]]] = {}
        if grounding and concept.get("grounding_filter"):
            # The block compiles from its curated grounding instead of
            # its free-text terms.
            block_filter = _grounding_filters(grounding, warnings, block_id)
            if block_filter:
                text_terms = sum(
                    1
                    for term in concept.get("terms") or []
                    if _enabled(term) and normalize_term(term)["text"]
                )
                if text_terms:
                    warnings.append(
                        f"Concept {block_id} compiles from its grounding filters; "
                        f"{text_terms} text term(s) are not compiled. Turn the "
                        "grounding off to search the text terms."
                    )
                for key, group in block_filter.items():
                    field_groups.setdefault(key, []).append(group)
                    display_groups.setdefault(key, []).append(
                        _grounding_display(grounding, key, group)
                    )
                blocks_out.append({"id": block_id, "filter": block_filter, "grounding": True})
                continue
            # The grounding produced no usable clause (ids without a
            # filterable key); fall through to the text terms.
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
            display_groups.setdefault(key, []).append(group)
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
            _field_value(display_groups.get(key, []), not_values.get(key, []), word_or=True)
            for key in sorted(set(display_groups) | set(not_values))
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


# --- Other database dialects ----------------------------------------
#
# Europe PMC, native PubMed and Semantic Scholar bulk-search syntax,
# compiled from the same tree. Every renderer takes the normalized term,
# the term's MeSH id (or None) and the warnings list.

#: term field -> PubMed search tag (PubMed has no full-text field).
_PUBMED_TAGS = {"ta": "tiab", "title": "ti", "abstract": "ab", "fulltext": "tiab"}

#: term field -> Europe PMC field tag (empty means unqualified text).
_EPMC_TAGS = {"ta": "", "title": "TITLE", "abstract": "ABSTRACT", "fulltext": "FT"}


def _dialect_groups(
    tree: Mapping[str, Any] | None,
    render_term: Any,
    render_grounding: Any,
) -> tuple[list[list[str]], list[str], list[str]]:
    """Every enabled term rendered for one dialect: one OR group per
    concept (AND across concepts) plus the NOT clauses. A concept with
    ``grounding_filter`` renders its grounding entries instead of its
    text terms."""
    tree = tree or {}
    warnings: list[str] = []
    groups: list[list[str]] = []
    not_clauses: list[str] = []

    for concept in tree.get("concepts") or []:
        if not _enabled(concept):
            continue
        grounding = concept_grounding(concept)
        clauses: list[str] = []
        if grounding and concept.get("grounding_filter"):
            for kind in ("mesh", "topics", "keywords"):
                for entry in grounding.get(kind, []):
                    if entry["name"]:
                        clauses.append(render_grounding(kind, entry["name"], warnings))
            skipped = sum(
                1
                for term in concept.get("terms") or []
                if _enabled(term) and normalize_term(term)["text"]
            )
            if skipped:
                warnings.append(
                    f"Concept {concept.get('id')}: {skipped} text term(s) are not "
                    "compiled (the grounding filter is on)."
                )
        else:
            for term in concept.get("terms") or []:
                if not _enabled(term):
                    continue
                norm = normalize_term(term)
                if not norm["text"]:
                    continue
                clauses.append(render_term(norm, term_mesh(term), warnings))
        if clauses:
            groups.append(clauses)

    not_raw = tree.get("not")
    if isinstance(not_raw, Mapping):
        not_raw = not_raw.get("terms")
    for term in not_raw or []:
        if not _enabled(term):
            continue
        norm = normalize_term(term)
        if not norm["text"]:
            continue
        not_clauses.append(render_term(norm, term_mesh(term), warnings))

    return groups, not_clauses, list(dict.fromkeys(warnings))


def _pubmed_term(norm: dict[str, str], mesh: str | None, warnings: list[str]) -> str:
    if mesh:
        return f'"{norm["text"]}"[MeSH Terms]'
    tag = _PUBMED_TAGS.get(norm["field"], "tiab")
    if norm["field"] == "fulltext":
        warnings.append("PubMed has no full-text field; the term searches title and abstract.")
    words = norm["text"].split()
    if norm["mode"] == "stem" and len(words) > 1:
        # Unquoted multi-word text carries the tag on its last word
        # only, so each word gets its own tag.
        return "(" + " AND ".join(f"{word}[{tag}]" for word in words) + ")"
    if norm["mode"] == "phrase":
        return f'"{norm["text"]}"[{tag}]'
    return f"{norm['text']}[{tag}]"


def _pubmed_grounding(kind: str, name: str, _warnings: list[str]) -> str:
    if kind == "mesh":
        return f'"{name}"[MeSH Terms]'
    return f'"{name}"[tiab]'


def _epmc_term(norm: dict[str, str], mesh: str | None, _warnings: list[str]) -> str:
    if mesh:
        return f'"{norm["text"]}"[Mesh]'
    tag = _EPMC_TAGS.get(norm["field"], "")
    suffix = f"[{tag}]" if tag else ""
    words = norm["text"].split()
    if norm["mode"] == "stem" and len(words) > 1:
        return "(" + " AND ".join(f"{word}{suffix}" for word in words) + ")"
    if norm["mode"] == "phrase":
        return f'"{norm["text"]}"{suffix}'
    return f"{norm['text']}{suffix}"


def _epmc_grounding(kind: str, name: str, _warnings: list[str]) -> str:
    if kind == "mesh":
        return f'"{name}"[Mesh]'
    return f'"{name}"'


def _s2_term(norm: dict[str, str], mesh: str | None, warnings: list[str]) -> str:
    if norm["field"] != DEFAULT_FIELD:
        warnings.append(
            "Semantic Scholar bulk search reads only title and abstract; "
            "the field choice is ignored."
        )
    if mesh or norm["mode"] == "phrase":
        return f'"{norm["text"]}"'
    return norm["text"]


def _s2_grounding(_kind: str, name: str, _warnings: list[str]) -> str:
    return f'"{name}"'


def _join_word_bool(groups: list[list[str]], not_clauses: list[str]) -> str:
    """Word-operator boolean: one parenthesized OR group per concept,
    AND between concepts, NOT last (the shape @iebh/polyglot parses)."""
    query = " AND ".join(_or_group(group, word_or=True) for group in groups)
    if not_clauses:
        query = (query + " NOT " if query else "NOT ") + _or_group(not_clauses, word_or=True)
    return query


def pubmed_query(tree: Mapping[str, Any] | None) -> dict[str, Any]:
    """The tree as native PubMed query syntax: phrases and free words
    tagged ``[tiab]`` (title/abstract field choices map to ``[ti]`` and
    ``[ab]``), MeSH-grounded terms as ``"Name"[MeSH Terms]``, one OR
    group per concept, AND between concepts, NOT last. Returns
    ``query`` and ``warnings``."""
    groups, nots, warnings = _dialect_groups(tree, _pubmed_term, _pubmed_grounding)
    return {"query": _join_word_bool(groups, nots), "warnings": warnings}


def epmc_query(tree: Mapping[str, Any] | None) -> dict[str, Any]:
    """The tree as Europe PMC query syntax: quoted phrases, field tags
    (``[TITLE]``, ``[ABSTRACT]``, ``[FT]``; title-and-abstract terms
    stay unqualified), MeSH-grounded terms as ``"Name"[Mesh]``."""
    groups, nots, warnings = _dialect_groups(tree, _epmc_term, _epmc_grounding)
    return {"query": _join_word_bool(groups, nots), "warnings": warnings}


def s2_query(tree: Mapping[str, Any] | None) -> dict[str, Any]:
    """The tree as a Semantic Scholar bulk-search query: ``|`` ORs,
    ``+`` ANDs, ``-`` NOTs, quoted phrases, one group per concept.
    Bulk search reads only title and abstract, so field choices are
    ignored with a warning."""
    groups, nots, warnings = _dialect_groups(tree, _s2_term, _s2_grounding)
    query = " + ".join("(" + " | ".join(group) + ")" for group in groups)
    if nots:
        # A term preceded by a space is ANDed, and "-" excludes it.
        query = (query + " " if query else "") + "-(" + " | ".join(nots) + ")"
    return {"query": query, "warnings": warnings}


def dialects(tree: Mapping[str, Any] | None) -> dict[str, dict[str, Any]]:
    """All non-OpenAlex compilers at once, for the preview route."""
    return {
        "epmc": epmc_query(tree),
        "pubmed": pubmed_query(tree),
        "s2": s2_query(tree),
    }
