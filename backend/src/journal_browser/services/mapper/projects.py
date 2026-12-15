"""Project, paper-state, and event bookkeeping.

Project ids come from secrets.token_hex(16): 128 random bits that double
as the access secret in the URL. There is no listing endpoint; unknown
ids answer 404 everywhere.
"""

import secrets
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ...models import MapperProject, MapperProjectEvent, MapperProjectPaper, MapperWork
from ...models.mapper import ProjectState

PAPER_STATES = ("core", "included", "candidate", "excluded")


async def create(
    session: AsyncSession,
    *,
    name: str,
    brief: str = "",
    institution_code: str | None = None,
) -> MapperProject:
    """A new project with a fresh 128-bit id."""
    project = MapperProject(
        id=secrets.token_hex(16),
        name=name,
        brief=brief,
        institution_code=institution_code,
    )
    session.add(project)
    await session.commit()
    return project


async def get(session: AsyncSession, project_id: str) -> MapperProject | None:
    return await session.get(MapperProject, project_id)


async def update(session: AsyncSession, project: MapperProject, **fields: Any) -> MapperProject:
    """Partial update of the editable columns; unknown keys are ignored
    so a stale client cannot write junk columns."""
    for key in (
        "name",
        "brief",
        "institution_code",
        "settings",
        "vocabulary",
        "query_tree",
        "map_spec",
    ):
        if key in fields and fields[key] is not None:
            setattr(project, key, fields[key])
    project.updated_at = datetime.now(UTC)
    await session.commit()
    return project


async def log_event(
    session: AsyncSession, project_id: str, kind: str, payload: dict[str, Any] | None = None
) -> None:
    """Append one event (state changes, query runs, job outcomes)."""
    session.add(MapperProjectEvent(project_id=project_id, kind=kind, payload=payload or {}))
    await session.commit()


async def set_state(
    session: AsyncSession,
    project_id: str,
    work_id: int,
    state: ProjectState,
    *,
    provenance: list[dict[str, Any]] | None = None,
    round: int | None = None,
    note: str | None = None,
) -> MapperProjectPaper:
    """Set one paper's state (upsert), optionally extending the
    provenance trail, and log the event."""
    paper = await session.get(MapperProjectPaper, (project_id, work_id))
    if paper is None:
        paper = MapperProjectPaper(project_id=project_id, work_id=work_id, state=state)
        session.add(paper)
    paper.state = state
    if provenance:
        paper.provenance = list(paper.provenance or []) + list(provenance)
    if round is not None:
        paper.round = round
    if note is not None:
        paper.note = note
    paper.updated_at = datetime.now(UTC)
    await session.commit()
    await log_event(
        session,
        project_id,
        "state",
        {"work_id": work_id, "state": state, "note": note, "round": round},
    )
    return paper


async def add_candidates(
    session: AsyncSession,
    project_id: str,
    work_ids: list[int],
    *,
    via: str,
    source: str | None = None,
    from_work_id: int | None = None,
    clause: str | None = None,
    direction: str | None = None,
    round: int = 0,
) -> int:
    """Bulk-insert candidate papers with one provenance entry each.
    Rows already in the project keep their state. Returns how many were
    added."""
    existing = await session.execute(
        select(MapperProjectPaper.work_id).where(
            MapperProjectPaper.project_id == project_id,
            MapperProjectPaper.work_id.in_(work_ids),
        )
    )
    known = set(existing.scalars())
    now = datetime.now(UTC)
    added = 0
    for work_id in work_ids:
        if work_id in known:
            continue
        session.add(
            MapperProjectPaper(
                project_id=project_id,
                work_id=work_id,
                state="candidate",
                round=round,
                provenance=[
                    {
                        "via": via,
                        "from_work_id": from_work_id,
                        "clause": clause,
                        "direction": direction,
                        "source": source,
                        "round": round,
                        "at": now.isoformat(),
                    }
                ],
                updated_at=now,
            )
        )
        added += 1
    await session.commit()
    return added


async def papers(
    session: AsyncSession, project_id: str, states: list[str] | None = None
) -> list[tuple[MapperProjectPaper, MapperWork]]:
    """Papers with their work rows, newest state change first."""
    query = (
        select(MapperProjectPaper, MapperWork)
        .join(MapperWork, MapperWork.id == MapperProjectPaper.work_id)
        .where(MapperProjectPaper.project_id == project_id)
    )
    if states:
        query = query.where(MapperProjectPaper.state.in_(states))
    query = query.order_by(MapperProjectPaper.updated_at.desc())
    result = await session.execute(query)
    return [(paper, work) for paper, work in result.all()]


async def events(
    session: AsyncSession, project_id: str, limit: int = 100
) -> list[MapperProjectEvent]:
    """The event log, newest first."""
    result = await session.execute(
        select(MapperProjectEvent)
        .where(MapperProjectEvent.project_id == project_id)
        .order_by(MapperProjectEvent.id.desc())
        .limit(limit)
    )
    return list(result.scalars())
