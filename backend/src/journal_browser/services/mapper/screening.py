"""Screening stage server-side state.

The screening model itself (TF-IDF + multinomial naive Bayes) and the
stopping rule run in the browser (``frontend/lib/mapper/screening.ts``);
the server stores what screening learns: the label on each
``mapper_project_papers`` row and the paper state a label implies
(relevant -> included, irrelevant -> excluded). ``items()`` returns the
texts the browser model trains and ranks on, plus the number of core
papers each row cites for the "why this ranks high" line.
"""

import logging
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from ...models import MapperCitationEdge, MapperProjectPaper, MapperWork
from ...models.mapper import ScreeningLabel
from . import projects

logger = logging.getLogger(__name__)


async def _core_ids(session: AsyncSession, project_id: str) -> set[int]:
    result = await session.execute(
        select(MapperProjectPaper.work_id).where(
            MapperProjectPaper.project_id == project_id,
            MapperProjectPaper.state == "core",
        )
    )
    return {work_id for (work_id,) in result.all()}


async def _cited_core_counts(session: AsyncSession, project_id: str) -> dict[int, int]:
    """work id -> how many core papers of this project it cites (citation
    edges from the explore stage)."""
    result = await session.execute(
        select(MapperCitationEdge.citing_id)
        .join(
            MapperProjectPaper,
            (MapperProjectPaper.work_id == MapperCitationEdge.cited_id)
            & (MapperProjectPaper.project_id == project_id),
        )
        .where(
            MapperCitationEdge.citing_id.in_(
                select(MapperProjectPaper.work_id).where(
                    MapperProjectPaper.project_id == project_id
                )
            ),
            MapperProjectPaper.state == "core",
        )
    )
    counts: dict[int, int] = {}
    for (citing_id,) in result.all():
        counts[citing_id] = counts.get(citing_id, 0) + 1
    return counts


async def items(session: AsyncSession, project_id: str) -> list[dict[str, Any]]:
    """Every paper of the project with the fields the screening queue
    needs: text (title + abstract), the current label/state, and the
    count of core papers it cites. Candidates come first."""
    rows = (
        await session.execute(
            select(MapperProjectPaper, MapperWork)
            .join(MapperWork, MapperWork.id == MapperProjectPaper.work_id)
            .where(MapperProjectPaper.project_id == project_id)
            .options(
                load_only(
                    MapperWork.id,
                    MapperWork.title,
                    MapperWork.abstract,
                    MapperWork.year,
                    MapperWork.venue,
                    MapperWork.doi,
                    MapperWork.openalex_id,
                )
            )
        )
    ).all()
    cited = await _cited_core_counts(session, project_id)
    ordered = sorted(rows, key=lambda pair: (pair[0].state != "candidate", pair[1].id))
    return [
        {
            "work_id": work.id,
            "title": work.title,
            "abstract": work.abstract,
            "year": work.year,
            "venue": work.venue,
            "doi": work.doi,
            "openalex_id": work.openalex_id,
            "state": paper.state,
            "screening_label": paper.screening_label,
            "note": paper.note,
            "cited_core": cited.get(work.id, 0),
        }
        for paper, work in ordered
    ]


async def set_label(
    session: AsyncSession,
    project_id: str,
    work_id: int,
    label: ScreeningLabel | None,
    *,
    reason: str | None = None,
) -> MapperProjectPaper:
    """Store one screening decision and the state it implies. ``None``
    undoes a label: the paper returns to the candidate queue. The optional
    reason is the exclusion note."""
    paper = await session.get(MapperProjectPaper, (project_id, work_id))
    if paper is None:
        raise LookupError(work_id)
    paper.screening_label = label
    if label == "relevant":
        paper.state = "included"
    elif label == "irrelevant":
        paper.state = "excluded"
    else:
        paper.state = "candidate"
    if reason is not None:
        paper.note = reason
    paper.provenance = [
        *list(paper.provenance or []),
        {"via": "screening", "label": label, "at": datetime.now(UTC).isoformat()},
    ]
    paper.updated_at = datetime.now(UTC)
    await session.commit()
    await projects.log_event(
        session,
        project_id,
        "screening",
        {"work_id": work_id, "label": label, "reason": reason},
    )
    return paper
