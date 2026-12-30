"""OpenAIRE funding for the inspector: the projects, grant codes and
funders behind a project's included papers, through the server's
registered OpenAIRE client (never a browser key).

Records are matched by DOI. bibliofabric 0.18 sends typed filters under
the broken ``ids.doi`` name (utsmok/bibliofabric#26), so the lookup goes
through a plain ``pids.value`` filter dict, which the OpenAIRE Graph v4
``filter=help`` page lists as valid and the dialect serializes as-is.
"""

import asyncio
import logging
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from ...models import MapperWork
from . import clients, projects

logger = logging.getLogger(__name__)

_MAX_CONCURRENT = 4


async def _record_for_doi(client: Any, doi: str) -> Any | None:
    failures: list[Any] = []
    try:
        return await client.research_products.first(
            {"pids.value": doi}, on_error="skip", failures=failures
        )
    except Exception as error:
        logger.info("openaire lookup failed for %s: %s", doi, error)
        return None


async def _record_projects(
    client: Any, semaphore: asyncio.Semaphore, work: MapperWork, doi: str
) -> tuple[int, list[dict[str, Any]]]:
    async with semaphore:
        record = await _record_for_doi(client, doi)
    if record is None:
        return work.id, []
    out = []
    for project in record.projects or []:
        out.append(
            {
                "id": project.id,
                "code": project.code,
                "acronym": project.acronym,
                "title": project.title,
                "funder": project.funder,
            }
        )
    return work.id, out


async def funding(
    session: AsyncSession, project_id: str, work_id: int | None = None
) -> dict[str, Any]:
    """Projects and funders of the included papers (or of one work, for
    the inspector's per-paper block). Works without a DOI or without an
    OpenAIRE record are reported as missing, not failures."""
    pairs = await projects.papers(
        session,
        project_id,
        states=["included"],
        work_options=(load_only(MapperWork.id, MapperWork.doi),),
    )
    if work_id is not None:
        pairs = [(paper, work) for paper, work in pairs if paper.work_id == work_id]
    with_doi = [(paper, work, work.doi) for paper, work in pairs if work.doi is not None]
    client = await clients.openaire()
    semaphore = asyncio.Semaphore(_MAX_CONCURRENT)
    lookups = await asyncio.gather(
        *[_record_projects(client, semaphore, work, doi) for _paper, work, doi in with_doi]
    )

    by_project: dict[str, dict[str, Any]] = {}
    works_out: dict[str, list[str]] = {}
    for work_db_id, project_list in lookups:
        works_out[str(work_db_id)] = []
        for project in project_list:
            works_out[str(work_db_id)].append(project["id"])
            entry = by_project.setdefault(project["id"], {**project, "work_ids": []})
            if work_db_id not in entry["work_ids"]:
                entry["work_ids"].append(work_db_id)
    project_list = sorted(
        by_project.values(), key=lambda entry: (-len(entry["work_ids"]), entry["title"] or "")
    )
    # No OpenAIRE record, no projects on the record, or no DOI to search
    # with: the inspector block reports the work as missing.
    missing = sorted(work.id for _paper, work in pairs if not works_out.get(str(work.id)))
    return {
        "projects": project_list,
        "works": works_out,
        "missing": missing,
    }
