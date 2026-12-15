"""Ground vocabulary terms against controlled vocabularies: OpenAlex
autocomplete and keywords, MeSH, PubMed term mapping, OLS and PubTator
(both need bibliofabric 0.19), plus embedding-similar candidates from
the phrase pool.

Every source that fails or is unavailable degrades to an ``unavailable``
note; grounding never fails as a whole. Matches carry the evidence type
the DESIGN evidence ladder uses: controlled-vocabulary hits and PubMed
mapping are synonyms; embedding neighbours are only similar terms.
"""

import asyncio
import logging
from typing import Any

from . import clients as mapper_clients
from .clients import NotImplementedErrorPending

logger = logging.getLogger(__name__)

#: Concurrent source requests while grounding a batch of terms.
_SEMAPHORE = asyncio.Semaphore(5)

MAX_TERMS = 25


async def ground_terms(
    terms: list[str],
    *,
    pool: dict[str, list[float]] | None = None,
    with_text: bool = False,
) -> list[dict[str, Any]]:
    """Ground every term against every available source.

    ``pool`` maps candidate phrase texts to embeddings; pool phrases
    with cosine >= 0.6 to the term come back as ``similar`` rows (never
    labelled synonyms). ``with_text`` adds the OpenAlex aboutness call
    ($0.01 per term, minimum 20 characters).
    """
    tasks = [_ground_one(term, pool, with_text) for term in terms]
    return list(await asyncio.gather(*tasks))


async def _ground_one(
    term: str, pool: dict[str, list[float]] | None, with_text: bool
) -> dict[str, Any]:
    handlers = [
        ("openalex", _openalex_matches),
        ("mesh", _mesh_matches),
        ("pubmed", _pubmed_matches),
        ("ols", _ols_matches),
        ("pubtator", _pubtator_matches),
    ]
    if with_text:
        handlers.append(("openalex-text", _openalex_text_matches))
    matches: list[dict[str, Any]] = []
    unavailable: list[dict[str, str]] = []

    async def run(source: str, handler: Any) -> None:
        try:
            async with _SEMAPHORE:
                rows = await handler(term)
            matches.extend(rows)
        except NotImplementedErrorPending as error:
            unavailable.append({"source": source, "reason": str(error)})
        except Exception as error:
            logger.info("grounding source %s failed for %r: %s", source, term, error)
            unavailable.append({"source": source, "reason": f"{error.__class__.__name__}: {error}"})

    await asyncio.gather(*(run(source, handler) for source, handler in handlers))
    return {
        "term": term,
        "matches": matches,
        "similar": _similar_terms(term, pool),
        "unavailable": unavailable,
    }


def _match(
    source: str,
    scheme: str,
    name: str,
    evidence: str,
    *,
    id: str | None = None,
    works_count: int | None = None,
    detail: str | None = None,
) -> dict[str, Any]:
    out: dict[str, Any] = {"source": source, "scheme": scheme, "name": name, "evidence": evidence}
    if id is not None:
        out["id"] = id
    if works_count is not None:
        out["works_count"] = works_count
    if detail is not None:
        out["detail"] = detail
    return out


async def _openalex_matches(term: str) -> list[dict[str, Any]]:
    """Keyword rows: autocomplete for the exact phrase, keyword search
    for close names. Both free or list-priced; autocomplete is the
    typeahead route with ``works_count`` per row."""
    client = await mapper_clients.openalex()
    if client is None:
        return []
    rows = await client.autocomplete(term, entity_type="keywords")
    matches = [
        _match(
            "openalex",
            "keyword",
            row.display_name or "",
            "openalex-keyword",
            id=row.id,
            works_count=row.works_count,
        )
        for row in rows
        if row.display_name
    ]
    page = await client.keywords.search(
        query=term, select=["id", "display_name", "works_count"], page_size=10
    )
    known = {m["name"] for m in matches}
    matches.extend(
        _match(
            "openalex",
            "keyword",
            kw.display_name or "",
            "openalex-keyword",
            id=kw.id,
            works_count=kw.works_count,
        )
        for kw in page.results
        if kw.display_name and kw.display_name not in known
    )
    return matches


async def _mesh_matches(term: str) -> list[dict[str, Any]]:
    """MeSH descriptors whose name or entry terms match the text.

    A descriptor hit is a controlled-vocabulary match; its entry terms
    come back as synonyms (evidence ``mesh-entry-term``). Qualifiers
    are listed per descriptor so ``Neoplasms/therapy`` style pairs stay
    visible.
    """
    client = await mapper_clients.mesh()
    hits = await client.mesh.lookup.descriptors(term, match="contains", limit=8)
    matches: list[dict[str, Any]] = []
    for hit in hits[:5]:
        matches.append(_match("mesh", "mesh", hit.label, "mesh-descriptor", id=hit.resource))
        details = await client.mesh.lookup.details(hit.resource)
        for term_row in details.terms:
            if term_row.preferred and term_row.label == hit.label:
                continue
            matches.append(
                _match(
                    "mesh",
                    "mesh-entry",
                    term_row.label,
                    "mesh-entry-term",
                    id=hit.resource,
                    detail=hit.label,
                )
            )
    return matches


async def _pubmed_matches(term: str) -> list[dict[str, Any]]:
    """PubMed's own term mapping: esearch returns the query it actually
    ran (querytranslation), which is PubMed's expansion of the term."""
    client = await mapper_clients.pubmed()
    page = await client.ids.search(query=term)
    translation = page.meta.get("querytranslation")
    if not translation or translation == term:
        return []
    return [_match("pubmed", "pubmed", translation, "pubmed-mapping")]


async def _ols_matches(term: str) -> list[dict[str, Any]]:
    """OLS4 hits: ontology labels plus their exact synonyms.

    Each hit carries its ontology name as the scheme, so ``EFO`` and
    ``MeSH`` terms stay distinguishable.
    """
    client = await mapper_clients.ols()
    page = await client.search(term, rows=10)
    matches: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in page.results[:5]:
        if not row.label:
            continue
        scheme = row.ontology_name or "ols"
        if row.label not in seen:
            seen.add(row.label)
            matches.append(_match("ols", scheme, row.label, "ols-label", id=row.iri or row.obo_id))
        for synonym in row.synonyms[:5]:
            if synonym in seen:
                continue
            seen.add(synonym)
            matches.append(
                _match(
                    "ols",
                    scheme,
                    synonym,
                    "ols-synonym",
                    id=row.iri or row.obo_id,
                    detail=row.label,
                )
            )
    return matches


async def _pubtator_matches(term: str) -> list[dict[str, Any]]:
    """PubTator entity autocomplete: the biomedical entities whose names
    match the term (genes, chemicals, diseases, species)."""
    client = await mapper_clients.pubtator()
    rows = await client.entities.autocomplete(term, limit=10)
    return [
        _match(
            "pubtator",
            row.biotype or "entity",
            row.name or "",
            "pubtator",
            id=row.id,
            detail=f"{row.db}:{row.db_id}" if row.db and row.db_id else None,
        )
        for row in rows
        if row.name
    ]


async def _openalex_text_matches(term: str) -> list[dict[str, Any]]:
    """OpenAlex aboutness for a long phrase: the keywords and topics its
    classifier assigns ($0.01 per call, so callers opt in per batch).

    The route needs 20 characters of text, so short terms answer
    nothing.
    """
    if len(term.strip()) < 20:
        return []
    client = await mapper_clients.openalex()
    if client is None:
        return []
    about = await client.text(term)
    matches: list[dict[str, Any]] = []
    for keyword in about.keywords[:5]:
        if keyword.display_name:
            matches.append(
                _match(
                    "openalex-text",
                    "keyword",
                    keyword.display_name,
                    "openalex-text",
                    id=keyword.id,
                )
            )
    topics = ([about.primary_topic] if about.primary_topic else []) + list(about.topics)
    for topic in topics[:5]:
        if topic and topic.display_name:
            matches.append(
                _match(
                    "openalex-text",
                    "openalex-topic",
                    topic.display_name,
                    "openalex-text",
                    id=topic.id,
                )
            )
    return matches


def _similar_terms(
    term: str, pool: dict[str, list[float]] | None, *, threshold: float = 0.6, top: int = 5
) -> list[dict[str, Any]]:
    if not pool:
        return []
    query_vec = pool.get(term)
    if query_vec is None:
        return []
    scored: list[tuple[float, str]] = []
    for text, vec in pool.items():
        if text == term:
            continue
        cos = _cosine(query_vec, vec)
        if cos is not None and cos >= threshold:
            scored.append((cos, text))
    scored.sort(key=lambda pair: -pair[0])
    return [{"text": text, "cosine": round(cos, 4)} for cos, text in scored[:top]]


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
