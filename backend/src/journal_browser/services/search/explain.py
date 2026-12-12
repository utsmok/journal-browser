"""One-line "why this journal ranks" for semantic-search hits and
similar-journal lists (RESEARCH_FOLLOWUPS item 9).

The wording reuses the guided Journal Finder's reason vocabulary
(services/recommend.py, _build_reasons_and_summary): the same topic-match
percentages, deal wording and OA labels read the same on every surface.
Everything comes from fields the result row already carries plus the raw
query string — no model calls and no extra queries."""

import re
from typing import Any

from ...vocab import GreenOa, OaType
from ..embeddings import STOPWORDS

#: bge similarity above which recommend.py says "Close topic match";
#: reused so one percentage reads the same on both surfaces.
CLOSE_TOPIC_SIMILARITY = 0.72

_WORD = re.compile(r"[a-z0-9]+")


def _query_terms(query: str | None) -> list[str]:
    """Query words worth matching against a journal's title and primary
    topic: three characters or more, minus the title boilerplate
    stopwords the embedder already drops."""
    if not query:
        return []
    seen: list[str] = []
    for word in _WORD.findall(query.lower()):
        if len(word) >= 3 and word not in STOPWORDS and word not in seen:
            seen.append(word)
    return seen


def _topic_clause(similarity: float | None, shared_topics: int) -> str | None:
    """Lead clause: the ranked-by reason, in recommend.py's vocabulary."""
    if similarity is not None:
        pct = round(similarity * 100)
        if similarity >= CLOSE_TOPIC_SIMILARITY:
            return f"Close topic match ({pct}%)"
        return f"Topic match ({pct}%)"
    if shared_topics > 0:
        noun = "subject" if shared_topics == 1 else "subjects"
        return f"Shares {shared_topics} {noun} with this journal"
    return None


def _query_clause(item: dict[str, Any], query: str | None) -> str | None:
    """Whole-word query terms that also appear in the journal's title or
    primary topic; capped at two so the line stays one line."""
    terms = _query_terms(query)
    if not terms:
        return None
    haystack = " ".join(
        part for part in (item.get("title"), item.get("primary_topic")) if part
    ).lower()
    if not haystack:
        return None
    words = set(_WORD.findall(haystack))
    matched = [w for w in terms if w in words][:2]
    if not matched:
        return None
    return "matches your terms " + ", ".join(matched)


def _access_clause(item: dict[str, Any], inst_label: str | None) -> str | None:
    """Strongest cheap access signal on the row, one only."""
    if item.get("deal_covered"):
        if inst_label:
            return f"covered by a {inst_label} open access deal"
        return "covered by an institutional open access deal"
    oa_type = item.get("oa_type")
    if oa_type == OaType.DIAMOND:
        return "diamond open access (€0)"
    if oa_type == OaType.GOLD:
        return "gold open access"
    green = item.get("green_oa")
    if green in (GreenOa.SUBMITTED, GreenOa.ACCEPTED, GreenOa.PUBLISHED):
        return f"green open access ({green} version)"
    if item.get("quartile"):
        return f"Scimago {item['quartile']}"
    return None


def explain_row(
    item: dict[str, Any],
    *,
    similarity: float | None = None,
    shared_topics: int = 0,
    query: str | None = None,
    inst_label: str | None = None,
) -> str | None:
    """One plain-language line for a search/similar row: why it ranks and,
    when the row carries it, the strongest access signal. None when the
    row has no ranking signal at all."""
    parts: list[str] = []
    topic = _topic_clause(similarity, shared_topics)
    if topic:
        parts.append(topic)
    matched = _query_clause(item, query)
    if matched:
        parts.append(matched)
    access = _access_clause(item, inst_label)
    if access:
        parts.append(access)
    return "; ".join(parts) or None
