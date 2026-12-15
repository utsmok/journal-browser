"""Topic side-by-side grouping and the co-assignment crosswalk.

Grouping follows the DESIGN ladder (identical labels, published or
co-assignment crosswalk, embedding-similar). The crosswalk counts topic
pairs over the project's own works and stores the association measures
in mapper_topic_links with method ``co-assignment``.
"""

import logging
import random
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from canon_trial.topics import (
    association_measures,
    coassignment_counts,
    group_topics,
    normalize_label,
    spearman,
)

from ...models import MapperProject, MapperProjectPaper, MapperTopicLink, MapperWork
from . import projects
from .works import embed_texts

logger = logging.getLogger(__name__)

#: Keep a link when at least this many works carry both terms and PMI
#: beats chance by this margin (PMI 0.5 ~= 1.4x chance).
MIN_SUPPORT = 5
MIN_PMI = 0.5

CROSSWALK_METHODS = ("published", "co-assignment", "exact")


async def build_crosswalk(
    session: AsyncSession,
    project: MapperProject,
    *,
    min_support: int = MIN_SUPPORT,
    min_pmi: float = MIN_PMI,
) -> dict[str, Any]:
    """Rebuild the project's co-assignment links from its works.

    Returns the stored link count and the strongest pairs. Zero network
    calls: everything reads mapper_works.
    """
    works_topics = await _project_topics(session, project.id)
    pairs = coassignment_counts(works_topics)
    kept: list[dict[str, Any]] = []
    for pair in pairs:
        if pair.n_both < min_support:
            continue
        p_b_given_a, pmi, jaccard = association_measures(pair)
        if pmi < min_pmi:
            continue
        kept.append(
            {
                "scheme_a": pair.scheme_a,
                "term_a": pair.term_a,
                "scheme_b": pair.scheme_b,
                "term_b": pair.term_b,
                "p_b_given_a": round(p_b_given_a, 4),
                "pmi": round(pmi, 4),
                "jaccard": round(jaccard, 4),
                "support": pair.n_both,
            }
        )
    kept.sort(key=lambda row: -row["pmi"])
    await session.execute(
        delete(MapperTopicLink).where(
            MapperTopicLink.project_id == project.id,
            MapperTopicLink.method == "co-assignment",
        )
    )
    for row in kept:
        session.add(MapperTopicLink(project_id=project.id, method="co-assignment", **row))
    await session.commit()
    await projects.log_event(session, project.id, "topics.crosswalk", {"links": len(kept)})
    return {"links": len(kept), "pairs": kept[:50]}


async def validate_holdout(
    session: AsyncSession,
    project: MapperProject,
    *,
    fraction: float = 0.8,
    seed: int = 42,
) -> dict[str, Any]:
    """Build links on a fraction of the works and score the pair PMI
    ranks against the held-out rest (Spearman)."""
    works_topics = await _project_topics(session, project.id)
    rng = random.Random(seed)
    shuffled = list(works_topics)
    rng.shuffle(shuffled)
    split = max(1, int(len(shuffled) * fraction))
    fit = coassignment_counts(shuffled[:split])
    holdout = coassignment_counts(shuffled[split:])
    fit_pmi = {
        (p.scheme_a, p.term_a, p.scheme_b, p.term_b): association_measures(p)[1]
        for p in fit
        if p.n_both >= MIN_SUPPORT
    }
    holdout_pmi = {
        (p.scheme_a, p.term_a, p.scheme_b, p.term_b): association_measures(p)[1] for p in holdout
    }
    common = sorted(set(fit_pmi) & set(holdout_pmi))
    rank = spearman([fit_pmi[key] for key in common], [holdout_pmi[key] for key in common])
    return {
        "works": len(works_topics),
        "works_fit": split,
        "pairs_fit": len(fit_pmi),
        "pairs_holdout": len(holdout_pmi),
        "pairs_common": len(common),
        "spearman": round(rank, 4) if rank is not None else None,
    }


async def side_by_side(
    session: AsyncSession, project: MapperProject, work: MapperWork
) -> dict[str, Any]:
    """One work's topic chips grouped for the side-by-side view."""
    topics = [
        row
        for row in (work.topics or [])
        if isinstance(row, dict) and row.get("scheme") and row.get("name")
    ]
    crosswalk = await _crosswalk_map(session, project.id)
    embeddings = await embed_texts([str(row.get("name", "")) for row in topics])
    groups = group_topics(topics, crosswalk=crosswalk, embeddings=embeddings)
    return {"work_id": work.id, "groups": groups}


async def load_published(
    session: AsyncSession,
    project_id: str | None,
    links: list[dict[str, Any]],
    source: str,
) -> int:
    """Load a published crosswalk table (e.g. ASJC/WoS/ANZSRC to OECD
    FOS, Zenodo 8313183) with method ``published``."""
    for link in links:
        session.add(
            MapperTopicLink(
                project_id=project_id,
                scheme_a=str(link["scheme_a"]),
                term_a=normalize_label(str(link["term_a"])),
                scheme_b=str(link["scheme_b"]),
                term_b=normalize_label(str(link["term_b"])),
                p_b_given_a=1.0,
                pmi=0.0,
                jaccard=None,
                support=None,
                method="published",
                source=source,
            )
        )
    await session.commit()
    return len(links)


async def _project_topics(session: AsyncSession, project_id: str) -> list[list[dict[str, str]]]:
    """Topic rows per project work (any non-excluded state)."""
    rows = await session.execute(
        select(MapperWork.topics)
        .join(MapperProjectPaper, MapperProjectPaper.work_id == MapperWork.id)
        .where(MapperProjectPaper.project_id == project_id)
    )
    out: list[list[dict[str, str]]] = []
    for (topics,) in rows.all():
        cleaned = [
            {"scheme": str(t["scheme"]), "name": str(t["name"])}
            for t in (topics or [])
            if isinstance(t, dict) and t.get("scheme") and t.get("name")
        ]
        if cleaned:
            out.append(cleaned)
    return out


async def _crosswalk_map(
    session: AsyncSession, project_id: str
) -> dict[tuple[str, str], set[tuple[str, str]]]:
    """term key -> keys it links to, from the project's and the global
    crosswalk rows."""
    rows = await session.execute(
        select(MapperTopicLink).where(
            MapperTopicLink.method.in_(CROSSWALK_METHODS),
            (MapperTopicLink.project_id == project_id) | (MapperTopicLink.project_id.is_(None)),
        )
    )
    links: dict[tuple[str, str], set[tuple[str, str]]] = {}
    for row in rows.scalars():
        key_a = (row.scheme_a, row.term_a)
        key_b = (row.scheme_b, row.term_b)
        links.setdefault(key_a, set()).add(key_b)
        links.setdefault(key_b, set()).add(key_a)
    return links


__all__ = ["build_crosswalk", "load_published", "side_by_side", "validate_holdout"]
