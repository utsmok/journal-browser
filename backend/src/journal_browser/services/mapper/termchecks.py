"""Term checks: the five advisory flags the DESIGN gives every
vocabulary term (stem drift, under-match, topic drift, unique yield,
core coverage), with counts against OpenAlex.

All checks share the query builder's ``term_clause`` and
``scope_filters`` so the counts measure what the compiled query will
retrieve. Checks are advisory; the user decides.
"""

import asyncio
import logging
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...models import MapperArtifact, MapperProject, MapperProjectPaper, MapperWork
from . import clients as mapper_clients
from .compile import scope_filters, term_clause
from .phrases import plural_of
from .works import embed_texts

logger = logging.getLogger(__name__)

EXACT_KEY = "title_and_abstract.search.exact"
SEARCH_KEY = "title_and_abstract.search"

#: Per-page cap of the idlist search backing unique yield and core
#: coverage (OpenAlex caps a page at 200).
HIT_CAP = 200

#: Mean similarity below this says the hits sit near no concept.
NO_CONCEPT_SIMILARITY = 0.30
#: Another concept this much closer wins the topic-drift flag.
DRIFT_MARGIN = 0.05

_SEMAPHORE = asyncio.Semaphore(4)


async def run_checks(
    session: AsyncSession,
    project: MapperProject,
    *,
    only: list[str] | None = None,
) -> dict[str, Any]:
    """Check the vocabulary's terms and store the report in
    mapper_artifacts (kind ``termchecks``).

    ``only`` limits the run to those term texts. Returns the report
    payload that was stored.
    """
    concepts = _concepts_of(project, only)
    client = await mapper_clients.openalex()
    if client is None:
        raise RuntimeError("no OpenAlex client available")
    scope = scope_filters(project)
    concept_centroids = await _concept_centroids(concepts)
    core_ids = await _core_openalex_ids(session, project.id)
    flat = [(term, concept) for concept in concepts for term in concept["terms"]]

    async def fetch(term_text: str) -> tuple[str, set[str]]:
        async with _SEMAPHORE:
            hits = await _ids(client, {**scope, SEARCH_KEY: term_clause(term_text)}, limit=HIT_CAP)
            return (term_text, hits)

    hits_by_term = dict(await asyncio.gather(*(fetch(term) for term, _ in flat)))

    async def check(term_text: str, concept: dict[str, Any]) -> dict[str, Any]:
        async with _SEMAPHORE:
            return await _check_term(
                client, scope, term_text, concept, concept_centroids, core_ids, hits_by_term
            )

    results = await asyncio.gather(*(check(term, concept) for term, concept in flat))
    report = {
        "checked_at": datetime.now(UTC).isoformat(),
        "results": list(results),
    }
    await session.execute(
        delete(MapperArtifact).where(
            MapperArtifact.project_id == project.id,
            MapperArtifact.kind == "termchecks",
            MapperArtifact.key == "latest",
        )
    )
    session.add(
        MapperArtifact(
            project_id=project.id,
            kind="termchecks",
            key="latest",
            data=report,
        )
    )
    await session.commit()
    return report


def _concepts_of(project: MapperProject, only: list[str] | None) -> list[dict[str, Any]]:
    """Term lists per concept from the vocabulary JSONB; unknown shapes
    are skipped, and ``only`` filters by term text."""
    concepts: list[dict[str, Any]] = []
    for concept in (project.vocabulary or {}).get("concepts", []):
        terms = [
            entry["text"]
            for entry in concept.get("terms", [])
            if isinstance(entry, dict) and entry.get("text")
        ]
        if only is not None:
            terms = [t for t in terms if t in only]
        if not terms:
            continue
        concepts.append({"name": str(concept.get("name", "")), "terms": terms})
    return concepts


async def _concept_centroids(concepts: list[dict[str, Any]]) -> dict[str, list[float]]:
    """One embedding per concept: its name plus its terms."""
    texts = [concept["name"] + ". " + ", ".join(concept["terms"]) for concept in concepts]
    vectors = await embed_texts(texts)
    return {concept["name"]: vector for concept, vector in zip(concepts, vectors, strict=True)}


def _bare(text: str) -> str:
    """The term without quotes: the form the server-side stemmer sees."""
    return text.strip().strip('"')


async def _count(client: Any, filters: dict[str, Any]) -> int:
    return int(await client.works.count(filters=filters))


async def _ids(client: Any, filters: dict[str, Any], *, limit: int) -> set[str]:
    page = await client.works.search(filters, select=["id"], page_size=min(limit, HIT_CAP))
    return {normalize_work_id(row.id or "") for row in page.results}


def normalize_work_id(url_or_id: str) -> str:
    """``https://openalex.org/W123`` -> ``W123``; bare ids pass through."""
    return url_or_id.rsplit("/", 1)[-1].upper()


async def _check_term(
    client: Any,
    scope: dict[str, Any],
    term: str,
    concept: dict[str, Any],
    centroids: dict[str, list[float]],
    core_ids: set[str],
    hits_by_term: dict[str, set[str]],
) -> dict[str, Any]:
    bare = _bare(term)
    with_scope = {**scope}

    # Stem drift: the bare term against its exact (unstemmed) count.
    search = await _count(client, {**with_scope, SEARCH_KEY: bare})
    exact = await _count(client, {**with_scope, EXACT_KEY: bare})
    drift_ratio = search / exact if exact > 0 else None
    stem_drift = {
        "search": search,
        "exact": exact,
        "ratio": round(drift_ratio, 3) if drift_ratio is not None else None,
        "flagged": drift_ratio is not None and drift_ratio > 1.5 and search - exact > 10,
    }

    # Under-match: quoted plural above bare singular (OpenAlex's
    # dictionary stemmer misses some plurals).
    plural = plural_of(bare)
    quoted_plural = await _count(client, {**with_scope, SEARCH_KEY: f'"{plural}"'})
    under_match = {
        "bare": search,
        "quoted_plural": quoted_plural,
        "suggestion": plural,
        "flagged": quoted_plural > search,
    }

    # Unique yield and core coverage from the shared idlist fetch.
    hits = hits_by_term.get(term, set())
    other_terms = [t for t in concept["terms"] if t != term]
    other_hits: set[str] = set()
    for other in other_terms:
        other_hits |= hits_by_term.get(other, set())
    unique = hits - other_hits
    unique_yield = {"hits": len(hits), "unique": len(unique), "flagged": bool(hits) and not unique}

    core_found = sorted(hits & core_ids)
    core_coverage = {"hits": len(hits), "core_found": len(core_found), "openalex_ids": core_found}

    # Topic drift: mean similarity of the term's top hits to its own
    # concept centroid against the other concepts' centroids.
    own, other_name, other_sim = await _drift(client, with_scope, term, concept, centroids)
    topic_drift = {
        "own_similarity": round(own, 4) if own is not None else None,
        "other_similarity": round(other_sim, 4) if other_sim is not None else None,
        "other_concept": other_name,
        "flagged": (
            own is not None
            and (
                own < NO_CONCEPT_SIMILARITY
                or (other_sim is not None and other_sim > own + DRIFT_MARGIN)
            )
        ),
    }

    return {
        "term": term,
        "concept": concept["name"],
        "stem_drift": stem_drift,
        "under_match": under_match,
        "topic_drift": topic_drift,
        "unique_yield": unique_yield,
        "core_coverage": core_coverage,
    }


async def _drift(
    client: Any,
    scope: dict[str, Any],
    term: str,
    concept: dict[str, Any],
    centroids: dict[str, list[float]],
) -> tuple[float | None, str | None, float | None]:
    """(own mean similarity, closest other concept, its mean)."""
    page = await client.works.search(
        {**scope, SEARCH_KEY: term_clause(term)},
        select=["id", "title", "abstract_inverted_index"],
        page_size=10,
    )
    texts = [_hit_text(row) for row in page.results]
    texts = [t for t in texts if t]
    if not texts:
        return None, None, None
    vectors = await embed_texts(texts)
    own_centroid = centroids.get(concept["name"])
    if own_centroid is None:
        return None, None, None
    means: list[tuple[str, float]] = []
    for name, centroid in centroids.items():
        sims = [(_cosine(v, centroid) or 0.0) for v in vectors]
        means.append((name, sum(sims) / len(sims) if sims else 0.0))
    own = next((m for n, m in means if n == concept["name"]), None)
    others = [(n, m) for n, m in means if n != concept["name"]]
    other_name, other_sim = max(others, key=lambda pair: pair[1]) if others else (None, None)
    return own, other_name, other_sim


def _hit_text(row: Any) -> str:
    """Title plus abstract of a search hit (inverted index flattened)."""
    title = row.title or ""
    inverted = row.abstract_inverted_index
    if not inverted:
        return title
    positions: list[tuple[int, str]] = []
    for word, spots in inverted.items():
        for spot in spots:
            positions.append((spot, word))
    abstract = " ".join(word for _, word in sorted(positions))
    return f"{title}. {abstract}" if title else abstract


async def _core_openalex_ids(session: AsyncSession, project_id: str) -> set[str]:
    """OpenAlex ids of the project's core papers."""
    rows = await session.execute(
        select(MapperWork.openalex_id)
        .join(MapperProjectPaper, MapperProjectPaper.work_id == MapperWork.id)
        .where(
            MapperProjectPaper.project_id == project_id,
            MapperProjectPaper.state == "core",
            MapperWork.openalex_id.is_not(None),
        )
    )
    return {row_id for (row_id,) in rows.all() if row_id}


def _cosine(a: list[float], b: list[float]) -> float | None:
    dot = 0.0
    na = 0.0
    nb = 0.0
    for x, y in zip(a, b, strict=True):
        dot += x * y
        na += x * x
        nb += y * y
    if na == 0.0 or nb == 0.0:
        return None
    return dot / (na * nb) ** 0.5
