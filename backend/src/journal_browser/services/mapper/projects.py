"""Project, paper-state, and event bookkeeping.

Project ids come from secrets.token_hex(16): 128 random bits that double
as the access secret in the URL. There is no listing endpoint; unknown
ids answer 404 everywhere.
"""

import hashlib
import json
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from ...models import (
    MapperArtifact,
    MapperProject,
    MapperProjectEvent,
    MapperProjectPaper,
    MapperWork,
)
from ...models.mapper import ProjectState
from . import compile as compile_mod
from . import mapspec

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


async def put_artifact(
    session: AsyncSession, project_id: str, kind: str, key: str, data: dict[str, Any]
) -> None:
    """Write one artifact and commit. A single upsert, so two jobs saving
    the same key cannot collide on uq_mapper_artifacts_key; created_at
    moves to the write time because staleness compares it."""
    stmt = pg_insert(MapperArtifact).values(project_id=project_id, kind=kind, key=key, data=data)
    await session.execute(
        stmt.on_conflict_do_update(
            constraint="uq_mapper_artifacts_key",
            set_={"data": stmt.excluded.data, "created_at": func.now()},
        )
    )
    await session.commit()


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


#: Columns that paper lists leave unloaded: a project holds up to 10,000
#: papers, and pgvector sends each embedding as text. Reading one of them on
#: such a row raises MissingGreenlet.
LIST_DEFERRED = (
    defer(MapperWork.embedding),
    defer(MapperWork.embedding_text_hash),
    defer(MapperWork.per_source),
)


async def papers(
    session: AsyncSession,
    project_id: str,
    states: list[str] | None = None,
    *,
    with_embedding: bool = False,
) -> list[tuple[MapperProjectPaper, MapperWork]]:
    """Papers with their work rows, newest state change first."""
    query = (
        select(MapperProjectPaper, MapperWork)
        .join(MapperWork, MapperWork.id == MapperProjectPaper.work_id)
        .where(MapperProjectPaper.project_id == project_id)
        .options(*LIST_DEFERRED[1 if with_embedding else 0 :])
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


# --- staleness ----------------------------------------------------------

# How far back a degraded-routing lookup event still warns.
LOOKUP_DEGRADED_WINDOW = timedelta(days=1)


def input_hash(*parts: Any) -> str:
    """Short stable hash of JSON-serializable inputs; equal inputs hash
    equal in every process. Results that store no full input snapshot
    (per-term counts, for example) store this hash instead."""
    payload = json.dumps(parts, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def query_inputs(project: MapperProject) -> dict[str, Any]:
    """The compiled inputs a harvest depends on: the scope filters from
    the project settings and the compiled query tree. A stored result is
    out of date when this differs from the snapshot it ran with."""
    scope = compile_mod.scope_filters(project)
    result = compile_mod.compile(project.query_tree or {}, scope=scope)
    return {
        "scope": scope,
        "filter": result["filter"],
        "query_string": result["query_string"],
    }


def harvest_staleness(project: MapperProject, summary: dict[str, Any] | None) -> dict[str, Any]:
    """Out-of-date reasons for the screening harvest. The harvest summary
    stores the filter, scope and query string it ran with, so the
    comparison is a snapshot diff against the current inputs."""
    if not summary:
        return {"stale": False, "reasons": []}
    current = query_inputs(project)
    if summary.get("scope") != current["scope"]:
        return {"stale": True, "reasons": ["settings_changed"]}
    if (
        summary.get("filter") != current["filter"]
        or summary.get("query_string") != current["query_string"]
    ):
        return {"stale": True, "reasons": ["query_changed"]}
    return {"stale": False, "reasons": []}


def map_staleness(
    project: MapperProject,
    map_harvest: dict[str, Any] | None,
    map_json: dict[str, Any] | None,
    *,
    map_harvest_at: datetime | None = None,
    map_json_at: datetime | None = None,
) -> dict[str, Any]:
    """Out-of-date reasons for the map artifacts: the spec hash they were
    built from, whether the harvest is newer than the built map, and
    whether the institution setting changed after the map was built."""
    if not map_harvest and not map_json:
        return {"stale": False, "reasons": []}
    reasons: list[str] = []
    spec_hash = mapspec.spec_hash(project.map_spec or {})
    if map_harvest and map_harvest.get("spec_hash") != spec_hash:
        reasons.append("spec_changed")
    if map_harvest and map_json:
        built_from = (map_json.get("generated_from") or {}).get("spec_hash")
        if built_from != map_harvest.get("spec_hash") or (
            map_harvest_at is not None and map_json_at is not None and map_harvest_at > map_json_at
        ):
            reasons.append("harvest_newer")
    if map_json and not map_harvest:
        built_from = (map_json.get("generated_from") or {}).get("spec_hash")
        if built_from != spec_hash:
            reasons.append("spec_changed")
    if map_json:
        built_inst = (map_json.get("meta") or {}).get("institution")
        if built_inst != (project.institution_code or None):
            reasons.append("institution_changed")
    return {"stale": bool(reasons), "reasons": reasons}


async def staleness(session: AsyncSession, project: MapperProject) -> dict[str, dict[str, Any]]:
    """Staleness of the persisted stage results, each with the time its
    newest artifact was written."""
    result = await session.execute(
        select(MapperArtifact).where(
            MapperArtifact.project_id == project.id,
            MapperArtifact.kind.in_(["harvest", "map"]),
        )
    )
    artifacts = list(result.scalars())
    harvest = max(
        (row for row in artifacts if row.kind == "harvest"),
        key=lambda row: row.created_at,
        default=None,
    )
    map_harvest = next(
        (row for row in artifacts if row.kind == "map" and row.key == "harvest"), None
    )
    map_json = next((row for row in artifacts if row.kind == "map" and row.key == "map.json"), None)
    harvest_out = harvest_staleness(project, harvest.data if harvest else None)
    map_out = map_staleness(
        project,
        map_harvest.data if map_harvest else None,
        map_json.data if map_json else None,
        map_harvest_at=map_harvest.created_at if map_harvest else None,
        map_json_at=map_json.created_at if map_json else None,
    )
    newest_map = map_json or map_harvest
    return {
        "harvest": {**harvest_out, "at": harvest.created_at if harvest else None},
        "map": {**map_out, "at": newest_map.created_at if newest_map else None},
    }


async def degraded_routing(session: AsyncSession, project_id: str) -> dict[str, Any] | None:
    """The newest lookup inside the recency window that bibliocanon
    resolved with all-sources routing (its doi.org agency lookup
    degraded), logged as a ``lookup_degraded`` event."""
    since = datetime.now(UTC) - LOOKUP_DEGRADED_WINDOW
    result = await session.execute(
        select(MapperProjectEvent)
        .where(
            MapperProjectEvent.project_id == project_id,
            MapperProjectEvent.kind == "lookup_degraded",
            MapperProjectEvent.created_at >= since,
        )
        .order_by(MapperProjectEvent.id.desc())
        .limit(1)
    )
    row = result.scalars().first()
    if row is None:
        return None
    payload = row.payload or {}
    return {
        "at": row.created_at,
        "n": int(payload.get("n") or 0),
        "error": payload.get("routing_error"),
    }
