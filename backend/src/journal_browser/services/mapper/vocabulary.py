"""Vocabulary stage orchestration: phrase suggestions with MMR ranking,
the keyness run against the background sample, and the litsearchr-style
missing-concept network.

Persistence rule: the vocabulary JSONB on the project row is the user's
data and only the browser writes it (PATCH /projects). Everything this
module computes is a suggestion or a report, stored in mapper_artifacts
where it is worth keeping.
"""

import logging
import math
import re
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ...db import get_engine
from ...models import MapperArtifact, MapperProject, MapperProjectPaper, MapperWork
from . import clients as mapper_clients
from .compile import scope_filters, term_clause
from .phrases import abbreviations, candidates_from_texts, min_core_papers, mmr, s_stem
from .termchecks import SEARCH_KEY, normalize_work_id
from .works import embed_texts

logger = logging.getLogger(__name__)

BACKGROUND_KIND = "background"
BACKGROUND_KEY = "openalex-sample"
BACKGROUND_SIZE = 2000
BACKGROUND_SEED = 42

#: G2 above this says p < 0.001 (one degree of freedom).
G2_THRESHOLD = 10.83

#: Keyness approaches (DESIGN 617): the plain G2/log-ratio gate, or the
#: objective variant that keeps the top 20% of seed-frequent terms and
#: reranks by background rarity.
KEYNESS_APPROACHES = ("keyness", "objective")
OBJECTIVE_SHARE = 0.2

#: MMR diversity weight; 0.7 leans toward relevance (DESIGN).
MMR_LAMBDA = 0.7
MMR_K = 40

#: Grouping threshold for embedding-similar terms.
SIMILAR_THRESHOLD = 0.85

_FLATTEN_CACHE: dict[str, str] = {}


def flatten_inverted(inverted: dict[str, list[int]] | None) -> str:
    """OpenAlex abstract_inverted_index -> plain text."""
    if not inverted:
        return ""
    positions: list[tuple[int, str]] = []
    for word, spots in inverted.items():
        for spot in spots:
            positions.append((spot, word))
    return " ".join(word for _, word in sorted(positions))


async def _paper_texts(session: AsyncSession, project_id: str, states: list[str]) -> list[str]:
    """Title plus abstract of the project's papers in the given states."""
    rows = await session.execute(
        select(MapperWork)
        .join(MapperProjectPaper, MapperProjectPaper.work_id == MapperWork.id)
        .where(MapperProjectPaper.project_id == project_id)
        .where(MapperProjectPaper.state.in_(states))
    )
    texts: list[str] = []
    for work in rows.scalars():
        parts = [part for part in (work.title, work.abstract) if part]
        if parts:
            texts.append(". ".join(parts))
    return texts


async def suggest_phrases(session: AsyncSession, project: MapperProject) -> dict[str, Any]:
    """Candidate phrases from the brief and the core papers, ranked by
    cosine to the brief with MMR; abbreviation pairs ride along.

    Quality gate after the benchmark finding that one-off n-grams from
    seed abstracts dominated the proposals: numerals and stop-word
    edges never become candidates (phrases.candidates_from_texts), and
    a phrase must appear in at least two core papers (one when the core
    is two papers or fewer). With the background sample built, keyness
    against it decides the rank (log-ratio, best first); without it the
    MMR order stands.
    """
    texts = [project.brief] if project.brief else []
    core_texts = await _paper_texts(session, project.id, ["core", "included"])
    texts += core_texts
    if not texts:
        return {"phrases": [], "abbreviations": [], "n_texts": 0}

    candidates = candidates_from_texts(texts, top=200)
    if not candidates:
        return {"phrases": [], "abbreviations": [], "n_texts": len(texts)}
    vectors = await embed_texts([project.brief or "", *candidates])
    ranked = mmr(
        candidates,
        vectors[0],
        vectors[1:],
        k=MMR_K,
        lambda_=MMR_LAMBDA,
    )
    required = min_core_papers(len(core_texts))
    sample = await _get_artifact(session, project.id)
    background: list[str] = list(sample.data.get("texts", [])) if sample else []
    phrases: list[dict[str, Any]] = []
    for row in ranked:
        df_core = _doc_freq(row["text"], core_texts)
        if required and df_core < required:
            continue
        entry = {**row, "df_core": df_core}
        if background:
            entry.update(_keyness_row(row["text"], core_texts, background))
        phrases.append(entry)
    if background:
        phrases.sort(key=lambda row: (-(row["log_ratio"] or -20.0), -row["score"]))
    abbrevs = [
        {"short": a.short, "long": a.long, "sentence": a.sentence} for a in abbreviations(texts)
    ]
    return {"phrases": phrases, "abbreviations": abbrevs, "n_texts": len(texts)}


async def harvest_background(handle: Any) -> dict[str, Any]:
    """Job coroutine: pull the background sample of OpenAlex abstracts
    (random sample, seed 42) into mapper_artifacts."""
    client = await mapper_clients.openalex()
    if client is None:
        raise RuntimeError("no OpenAlex client available")
    pages = (BACKGROUND_SIZE + 199) // 200
    seen: dict[str, str] = {}
    for page_number in range(1, pages + 1):
        page = await client.works.search(
            {"has_abstract": True},
            select=["id", "abstract_inverted_index"],
            page_size=200,
            page=page_number,
            params={"sample": str(BACKGROUND_SIZE), "seed": str(BACKGROUND_SEED)},
        )
        for row in page.results:
            work_id = (row.id or "").rsplit("/", 1)[-1]
            if not work_id or work_id in seen:
                continue
            abstract = flatten_inverted(row.abstract_inverted_index)
            if abstract:
                seen[work_id] = abstract
        handle.progress(page=page_number, pages=pages, abstracts=len(seen))
    texts = list(seen.values())
    payload = {
        "seed": BACKGROUND_SEED,
        "n": len(texts),
        "built_at": datetime.now(UTC).isoformat(),
        "texts": texts,
    }
    maker = async_sessionmaker(get_engine(), expire_on_commit=False)
    async with maker() as session:
        await session.execute(
            delete(MapperArtifact).where(
                MapperArtifact.project_id == handle.project_id,
                MapperArtifact.kind == BACKGROUND_KIND,
                MapperArtifact.key == BACKGROUND_KEY,
            )
        )
        session.add(
            MapperArtifact(
                project_id=handle.project_id,
                kind=BACKGROUND_KIND,
                key=BACKGROUND_KEY,
                data=payload,
            )
        )
        await session.commit()
    return {"abstracts": len(texts), "sample": BACKGROUND_SIZE, "seed": BACKGROUND_SEED}


async def background_status(session: AsyncSession, project_id: str) -> dict[str, Any] | None:
    """The stored background sample summary, or None."""
    artifact = await _get_artifact(session, project_id)
    if artifact is None:
        return None
    data = artifact.data
    return {"n": data.get("n"), "seed": data.get("seed"), "built_at": data.get("built_at")}


async def _get_artifact(session: AsyncSession, project_id: str) -> MapperArtifact | None:
    result = await session.execute(
        select(MapperArtifact).where(
            MapperArtifact.project_id == project_id,
            MapperArtifact.kind == BACKGROUND_KIND,
            MapperArtifact.key == BACKGROUND_KEY,
        )
    )
    return result.scalars().first()


async def run_keyness(
    session: AsyncSession,
    project: MapperProject,
    *,
    terms: list[str] | None = None,
    approach: str = "keyness",
) -> dict[str, Any]:
    """Dunning G2 of every term: document frequency in the project's
    core and included papers against the background sample.

    ``approach="objective"`` runs the objective variant (DESIGN 617):
    keep the top 20% of seed-frequent terms and rerank by background
    rarity instead of keeping every G2-significant term sorted by
    log-ratio.

    Raises LookupError when the background sample job has not run; the
    router answers 422.
    """
    if approach not in KEYNESS_APPROACHES:
        raise ValueError("approach must be keyness or objective")
    sample = await _get_artifact(session, project.id)
    if sample is None:
        raise LookupError("background sample missing; run the background job first")
    background_texts: list[str] = list(sample.data.get("texts", []))
    core_texts = await _paper_texts(session, project.id, ["core", "included"])
    if terms is None:
        terms = _vocabulary_terms(project)
    results = [{"term": term, **_keyness_row(term, core_texts, background_texts)} for term in terms]
    if approach == "objective":
        results = _objective_rerank(results)
        results.sort(key=lambda row: (row["df_background"], -row["df_core"]))
    else:
        results.sort(key=lambda row: -float(row["log_ratio"] or 0.0))
    report = {
        "computed_at": datetime.now(UTC).isoformat(),
        "approach": approach,
        "n_core": len(core_texts),
        "n_background": len(background_texts),
        "g2_threshold": G2_THRESHOLD,
        "results": results,
    }
    await session.execute(
        delete(MapperArtifact).where(
            MapperArtifact.project_id == project.id,
            MapperArtifact.kind == "keyness",
            MapperArtifact.key == "latest",
        )
    )
    session.add(MapperArtifact(project_id=project.id, kind="keyness", key="latest", data=report))
    await session.commit()
    return report


def _vocabulary_terms(project: MapperProject) -> list[str]:
    terms: list[str] = []
    for concept in (project.vocabulary or {}).get("concepts", []):
        for entry in concept.get("terms", []):
            text = entry.get("text") if isinstance(entry, dict) else None
            if text and text not in terms:
                terms.append(text)
    return terms


def _keyness_row(term: str, core_texts: list[str], background_texts: list[str]) -> dict[str, Any]:
    a = _doc_freq(term, core_texts)
    c = _doc_freq(term, background_texts)
    b = len(core_texts) - a
    d = len(background_texts) - c
    n = a + b + c + d
    g2 = _g2(a, b, c, d, n)
    rate_core = (a + 0.5) / (len(core_texts) + 1)
    rate_background = (c + 0.5) / (len(background_texts) + 1)
    return {
        "df_core": a,
        "df_background": c,
        "g2": round(g2, 2),
        "log_ratio": round(_log2(rate_core / rate_background), 3),
        "flagged": g2 > G2_THRESHOLD,
    }


def _objective_rerank(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The objective approach (Hausner, IQWiG): of the terms the seed
    papers actually use, keep the most frequent 20% (ties broken by
    term) and let the caller rerank by background rarity."""
    frequent = [row for row in rows if row["df_core"] > 0]
    frequent.sort(key=lambda row: (-row["df_core"], str(row["term"])))
    keep = max(1, math.ceil(len(frequent) * OBJECTIVE_SHARE))
    return frequent[:keep]


def _doc_freq(term: str, texts: list[str]) -> int:
    """Documents containing the term as whole words (case-insensitive)."""
    pattern = re.compile(
        r"(?<![\w])" + re.escape(term.lower()).replace(r"\ ", r"\s+") + r"(?![\w])"
    )
    return sum(1 for text in texts if pattern.search(text.lower()))


#: Page size of the probe search: enough ids to see core-paper overlap
#: without a second paid call.
PROBE_PAGE = 25


async def _core_ids(session: AsyncSession, project_id: str) -> set[str]:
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
    return {normalize_work_id(row_id) for (row_id,) in rows.all() if row_id}


async def probe_term(session: AsyncSession, project: MapperProject, term: str) -> dict[str, Any]:
    """One priced OpenAlex search for a candidate term (the probe a
    "similar term" needs before it is trusted): total hits under the
    project scope plus how many of the core papers the search finds."""
    client = await mapper_clients.openalex()
    if client is None:
        raise RuntimeError("no OpenAlex client available")
    filters = {**scope_filters(project), SEARCH_KEY: term_clause(term)}
    page = await client.works.search(filters, select=["id"], page_size=PROBE_PAGE)
    ids = {normalize_work_id(row.id or "") for row in page.results}
    core_ids = await _core_ids(session, project.id)
    return {
        "term": term,
        "hits": int(page.total or 0),
        "core_found": len(ids & core_ids),
        "n_core": len(core_ids),
    }


def _g2(a: int, b: int, c: int, d: int, n: int) -> float:
    """Dunning's log-likelihood G2 for the 2x2 table core vs background."""
    total = 0.0
    for k, row_total, column_total in (
        (a, a + b, a + c),
        (b, a + b, b + d),
        (c, c + d, a + c),
        (d, c + d, b + d),
    ):
        if k <= 0 or n <= 0:
            continue
        expected = row_total * column_total / n
        if expected > 0:
            total += k * _ln(k / expected)
    return 2.0 * total


def _ln(x: float) -> float:
    return 0.0 if x <= 0 else math.log(x)


def _log2(x: float) -> float:
    return math.log2(x) if x > 0 else -20.0


async def missing_concepts(session: AsyncSession, project: MapperProject) -> dict[str, Any]:
    """litsearchr-style: co-occurrence network of candidate terms over
    the harvested works; keep terms above the node-strength cutoff,
    group by embedding similarity, mark groups no concept covers."""
    texts = await _paper_texts(session, project.id, ["core", "included", "candidate"])
    if not texts:
        return {"groups": [], "n_texts": 0}
    candidates = candidates_from_texts(texts, top=150)
    if not candidates:
        return {"groups": [], "n_texts": len(texts)}
    doc_sets = [_doc_set(candidates, text) for text in texts]
    strengths = [0] * len(candidates)
    for doc in doc_sets:
        for i in doc:
            strengths[i] += len(doc) - 1
    kept_terms, kept_strengths = _strength_cutoff(candidates, strengths)
    vectors = await embed_texts(kept_terms)
    groups = _embed_groups(kept_terms, strengths=kept_strengths, vectors=vectors)
    covered = _covered_map(project)
    out = []
    for group in groups:
        covering = next(
            (name for name, terms in covered.items() if set(group["terms"]) & terms),
            None,
        )
        out.append({**group, "covered_by": covering})
    uncovered = [g for g in out if g["covered_by"] is None]
    return {"groups": out, "uncovered": len(uncovered), "n_texts": len(texts)}


def _doc_set(candidates: list[str], text: str) -> set[int]:
    lowered = text.lower()
    out: set[int] = set()
    for i, term in enumerate(candidates):
        pattern = re.compile(
            r"(?<![\w])" + re.escape(term.lower()).replace(r"\ ", r"\s+") + r"(?![\w])"
        )
        if pattern.search(lowered):
            out.add(i)
    return out


def _strength_cutoff(
    candidates: list[str], strengths: list[int], *, share: float = 0.8
) -> tuple[list[str], list[int]]:
    """The terms carrying 80% of the total node strength (litsearchr's
    cumulative cutoff), strongest first, with their strengths."""
    order = sorted(range(len(candidates)), key=lambda i: -strengths[i])
    total = sum(strengths) or 1
    terms: list[str] = []
    kept_strengths: list[int] = []
    running = 0
    for i in order:
        if strengths[i] <= 0:
            break
        terms.append(candidates[i])
        kept_strengths.append(strengths[i])
        running += strengths[i]
        if running >= total * share:
            break
    return terms, kept_strengths


def _embed_groups(
    terms: list[str], *, strengths: list[int], vectors: list[list[float]]
) -> list[dict[str, Any]]:
    """Greedy connected components over cosine >= 0.85; each group's
    label is its strongest term."""
    parent = list(range(len(terms)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(len(terms)):
        for j in range(i + 1, len(terms)):
            cos = _cosine(vectors[i], vectors[j])
            if cos is not None and cos >= SIMILAR_THRESHOLD:
                ri, rj = find(i), find(j)
                if ri != rj:
                    parent[max(ri, rj)] = min(ri, rj)
    groups: dict[int, list[int]] = {}
    for i in range(len(terms)):
        groups.setdefault(find(i), []).append(i)
    out: list[dict[str, Any]] = []
    for members in groups.values():
        top = max(members, key=lambda i: strengths[i])
        out.append({"label": terms[top], "terms": [terms[i] for i in members]})
    out.sort(key=lambda g: -len(g["terms"]))
    return out[:20]


def _covered_map(project: MapperProject) -> dict[str, set[str]]:
    """concept name -> its terms, S-stemmed for loose matching."""
    covered: dict[str, set[str]] = {}
    for concept in (project.vocabulary or {}).get("concepts", []):
        name = str(concept.get("name", ""))
        terms = covered.setdefault(name, set())
        if concept.get("name"):
            terms.add(s_stem(name.lower()))
        for entry in concept.get("terms", []):
            if isinstance(entry, dict) and entry.get("text"):
                terms.add(" ".join(s_stem(w) for w in str(entry["text"]).split()))
    return covered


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
