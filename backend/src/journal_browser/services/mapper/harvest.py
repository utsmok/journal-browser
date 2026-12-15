"""Query-run harvest: page the compiled query's results into the work
store and the project's candidates.

One run is a cursor-paged OpenAlex search. Every page's works go
through ``works.upsert_openalex`` (canon store, fusion, mapper_works
projection, including ``referenced_works`` for later edge work), and
every new work becomes a candidate with one provenance entry carrying
the compiled query clause and the round number. The summary lands in
``mapper_artifacts`` (kind ``harvest``) so the stage can show the last
run without re-running anything.
"""

import logging
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from ...db import get_engine
from ...models import MapperArtifact, MapperProjectPaper
from . import clients as mapper_clients
from . import compile as compile_mod
from . import jobs, projects, works
from .jobs import JobHandle
from .query import PAGE_SIZE

logger = logging.getLogger(__name__)

#: Hard cap on works fetched per run (the OpenAlex cursor needs a key
#: deep into a result list anyway; a review harvest is a few thousand).
DEFAULT_LIMIT = 10_000


async def run(
    handle: JobHandle,
    project_id: str,
    tree: dict[str, Any] | None,
    *,
    limit: int = DEFAULT_LIMIT,
) -> dict[str, Any]:
    """Run one harvest. Raises ``ValueError`` on an empty tree so the
    job fails with a clear message; client errors (budget, API) bubble
    to the job row."""
    maker = async_sessionmaker(get_engine(), expire_on_commit=False)
    async with maker() as session:
        project = await projects.get(session, project_id)
        if project is None:
            raise ValueError(f"unknown project {project_id}")
        tree = tree if tree is not None else (project.query_tree or {})
        scope = compile_mod.scope_filters(project)
        result = compile_mod.compile(tree, scope=scope)
        if result["n_terms"] == 0:  # scope alone is not a query
            raise ValueError("The query is empty; add concept blocks before harvesting.")

        round_no = await _next_round(session, project_id)
        clause = result["query_string"] or str(result["filter"])
        client = await mapper_clients.openalex()

        fetched = 0
        added = 0
        total = 0
        cursor: str | None = "*"
        while cursor and fetched < limit:
            page = await client.works.search(
                filters=result["filter"], cursor=cursor, page_size=PAGE_SIZE
            )
            total = int(page.total or 0)
            if page.results:
                ids = await works.upsert_openalex(session, page.results)
                fetched += len(page.results)
                added += await projects.add_candidates(
                    session,
                    project_id,
                    list(ids.values()),
                    via="harvest",
                    source="openalex",
                    clause=clause,
                    round=round_no,
                )
            handle.progress(fetched=fetched, total=total, added=added, round=round_no)
            cursor = page.next_cursor
            if not page.results:
                break

        summary = {
            "query_string": result["query_string"],
            "filter": result["filter"],
            "scope": scope,
            "warnings": result["warnings"],
            "total": total,
            "fetched": fetched,
            "added": added,
            "round": round_no,
            "limit": limit,
            "job_id": handle.id,
            "at": datetime.now(UTC).isoformat(),
        }
        key = f"run-{round_no}-{datetime.now(UTC).strftime('%Y%m%dT%H%M%S')}"
        session.add(MapperArtifact(project_id=project_id, kind="harvest", key=key, data=summary))
        await projects.log_event(
            session,
            project_id,
            "harvest",
            {k: summary[k] for k in ("total", "fetched", "added", "round")},
        )
        await session.commit()
        return summary


async def _next_round(session: Any, project_id: str) -> int:
    """The next harvest round: max paper round plus one."""
    result = await session.execute(
        select(func.max(MapperProjectPaper.round)).where(
            MapperProjectPaper.project_id == project_id
        )
    )
    return int(result.scalar_one() or 0) + 1


async def latest(session: Any, project_id: str) -> dict[str, Any] | None:
    """The most recent harvest summary, or None before the first run."""
    result = await session.execute(
        select(MapperArtifact)
        .where(MapperArtifact.project_id == project_id, MapperArtifact.kind == "harvest")
        .order_by(MapperArtifact.id.desc())
        .limit(1)
    )
    artifact = result.scalar_one_or_none()
    return artifact.data if artifact else None


async def start(project_id: str, tree: dict[str, Any] | None, *, limit: int = DEFAULT_LIMIT) -> str:
    """Queue a harvest job; returns its id (poll the platform jobs
    endpoint). The job copies the request's keys and project context."""
    return await jobs.start(
        project_id, "harvest", lambda handle: run(handle, project_id, tree, limit=limit)
    )
