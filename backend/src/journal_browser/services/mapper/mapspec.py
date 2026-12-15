"""The map specification: rows (approaches), columns (targets), probes.

The spec lives in ``mapper_projects.map_spec`` and holds every choice the
Luuk pipeline hard-coded in taxonomy.py / harvest.py / build_map.py: the
axes with their query clauses, optional scope and modifier clauses, the
probes with their gap statements, hand-set scale ranges and capability
notes, institution options, and the calibration knobs. The harvest and
build jobs (``mapbuild``) turn a spec into ``map.json``.

Axis shape (all fields except id/label optional):

    row:    {id, label, short?, abstraction, query? | terms?,
             count_modifier?, patterns?, scale?: {length, time},
             notes?: {realBlood, artificialDevice, livingOrgans,
                      cfdValidation, note, src}}
    column: {id, label, kind ("device"|"organ"), query? | terms?,
             modifier_subcounts?}
    probe:  {id, label, query? | terms?, statement?}

``terms`` is the slice-C integration point: the clause is built with
``compile.term_clause`` (services/mapper/compile.py) once that module
lands; until then bare strings become quoted phrases.
"""

import importlib
import re
from typing import Any

ABSTRACTIONS = ("in silico", "in vitro", "ex vivo", "in vivo", "clinical")
#: Rows whose abstraction excludes them from the expected-count baseline
#: (the clinical row dominates every column).
NO_BASELINE_ABSTRACTIONS = ("clinical",)
COLUMN_KINDS = ("device", "organ")

#: Work types that never belong in a map (the Zenodo-spam lesson from the
#: Luuk build).
NOISE_TYPES = frozenset(
    {
        "other",
        "paratext",
        "supplementary-materials",
        "erratum",
        "software",
        "study-registration",
    }
)

SELECT_FIELDS = [
    "id",
    "doi",
    "display_name",
    "publication_year",
    "cited_by_count",
    "authorships",
    "primary_location",
    "primary_topic",
    "abstract_inverted_index",
    "type",
    "ids",
]


def empty_spec() -> dict[str, Any]:
    return {"rows": [], "columns": [], "probes": []}


def rows(spec: dict[str, Any]) -> list[dict[str, Any]]:
    return [r for r in (spec.get("rows") or []) if isinstance(r, dict) and r.get("id")]


def columns(spec: dict[str, Any]) -> list[dict[str, Any]]:
    return [c for c in (spec.get("columns") or []) if isinstance(c, dict) and c.get("id")]


def probes(spec: dict[str, Any]) -> list[dict[str, Any]]:
    return [p for p in (spec.get("probes") or []) if isinstance(p, dict) and p.get("id")]


def validate(spec: dict[str, Any]) -> list[str]:
    """Human-readable problems with a spec; empty when it is usable."""
    errors: list[str] = []
    if not isinstance(spec, dict):
        return ["the specification must be an object"]
    seen: set[str] = set()
    for axis in rows(spec) + columns(spec) + probes(spec):
        name = axis.get("id") or "?"
        if not re.fullmatch(r"[a-z0-9_-]{1,40}", str(name)):
            errors.append(f"{name}: id must be 1-40 lowercase letters, digits, - or _")
        if name in seen:
            errors.append(f"{name}: id is used twice")
        seen.add(name)
        if not str(axis.get("label") or "").strip():
            errors.append(f"{name}: label is missing")
        if not str(axis.get("query") or "").strip() and not axis.get("terms"):
            errors.append(f"{name}: needs a query or terms")
    for row in rows(spec):
        if row.get("abstraction") and row["abstraction"] not in ABSTRACTIONS:
            errors.append(f"{row['id']}: abstraction must be one of {', '.join(ABSTRACTIONS)}")
        for pattern in row.get("patterns") or []:
            try:
                re.compile(str(pattern))
            except re.error:
                errors.append(f"{row['id']}: bad tag pattern {pattern!r}")
    for col in columns(spec):
        if col.get("kind") and col["kind"] not in COLUMN_KINDS:
            errors.append(f"{col['id']}: kind must be device or organ")
    scale = (spec.get("institution") or {}) if isinstance(spec.get("institution"), dict) else {}
    if not isinstance(scale, dict):  # pragma: no cover - guarded above
        errors.append("institution must be an object")
    return errors


def _term_clause(term: Any) -> str:
    """One term as a search clause; slice C's compiler when it has landed."""
    if not isinstance(term, str) or not term.strip():
        raise ValueError("a term must be a non-empty string")
    # Slice C's compiler; quoted phrase until it lands (bare strings only,
    # so the fallback cannot diverge from the real compiler on term dicts).
    try:
        compile_mod = importlib.import_module("journal_browser.services.mapper.compile")
    except ModuleNotFoundError:
        text = term.strip()
        if text.startswith('"') or " " not in text:
            return text
        return f'"{text}"'
    return compile_mod.term_clause(term)


def axis_clause(axis: dict[str, Any]) -> str:
    """The search clause of one row, column or probe."""
    query = str(axis.get("query") or "").strip()
    if query:
        return query
    terms = axis.get("terms") or []
    return " OR ".join(_term_clause(t) for t in terms if str(t or "").strip())


def scope_clause(spec: dict[str, Any]) -> str:
    """OR over all column clauses: keeps each approach inside the map's
    scope (the Luuk fix for raw CFD and clinical totals dominating rows)."""
    parts = [axis_clause(c) for c in columns(spec)]
    return " OR ".join(f"({part})" for part in parts if part)


def cell_clause(row_clause: str, column_clause: str, spec: dict[str, Any]) -> str:
    """AND of a row, a column, and the spec scope."""
    parts = [f"({row_clause})", f"({column_clause})"]
    scope = scope_clause(spec)
    if scope:
        parts.append(f"({scope})")
    return " AND ".join(parts)


def search_filters(clause: str, institution_openalex_id: str | None = None) -> dict[str, str]:
    """OpenAlex filter dict for one clause (plus the institution filter
    for home-institution counts)."""
    filters = {"title_and_abstract.search": clause}
    if institution_openalex_id:
        filters["institutions.id"] = institution_openalex_id
    return filters


def calibration(spec: dict[str, Any]) -> dict[str, float]:
    """The gap-verdict thresholds, with the Luuk defaults."""
    cal = spec.get("calibration") or {}
    return {
        "min_expected": float(cal.get("min_expected", 20)),
        "gap_papers": float(cal.get("gap_papers", 5)),
        "deficit_ratio": float(cal.get("deficit_ratio", 0.5)),
        "surplus_ratio": float(cal.get("surplus_ratio", 2.0)),
    }


def top_n(spec: dict[str, Any], what: str) -> int:
    """How many works to store per cell (``cell_top``) or probe
    (``probe_top``)."""
    limits = spec.get("limits") or {}
    default = 25 if what == "cell" else 50
    try:
        return max(1, min(100, int(limits.get(f"{what}_top", default))))
    except (TypeError, ValueError):
        return default


def spec_hash(spec: dict[str, Any]) -> str:
    """Stable hash of the spec content, so a harvest can be tied to the
    spec that produced it."""
    import hashlib
    import json

    payload = json.dumps(spec, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
