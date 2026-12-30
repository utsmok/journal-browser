"""Mapper map-stage routes: spec validation, the map view, the harvest
and build jobs, cell overrides, and the matrix export.

The spec itself is stored on the project (``map_spec``) and edited via
PATCH /projects/{project_id}; the endpoints here turn it into counts and
then into map.json (services/mapper/mapbuild.py)."""

import csv
import io
import json
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ...db import get_engine, get_session
from ...models import MapperProject
from ...services.csv_export import csv_cells
from ...services.mapper import context, institution, jobs, mapbuild, mapspec, projects
from ...services.mapper.mapbuild import harvest_price, load_artifact

router = APIRouter(tags=["mapper"])

SessionDep = Annotated[AsyncSession, Depends(get_session)]
ProjectDep = Annotated[MapperProject, Depends(context.mapper_context)]


class MapJob(BaseModel):
    job_id: str


class SpecValidateIn(BaseModel):
    spec: dict[str, Any]


class SpecValidateOut(BaseModel):
    errors: list[str]


class OverridesIn(BaseModel):
    overrides: dict[str, Any]


class CurationIn(BaseModel):
    curation: dict[str, Any]


# --- spec --------------------------------------------------------------


@router.post("/projects/{project_id}/map/spec/validate", response_model=SpecValidateOut)
async def validate_spec(body: SpecValidateIn) -> SpecValidateOut:
    """Problems with a map specification before saving or harvesting."""
    return SpecValidateOut(errors=mapspec.validate(body.spec))


# --- view --------------------------------------------------------------


def _harvest_summary(harvest: dict[str, Any], spec: dict[str, Any]) -> dict[str, Any]:
    return {
        "specHash": harvest.get("spec_hash"),
        "specChanged": harvest.get("spec_hash") != mapspec.spec_hash(spec),
        "cells": len(harvest.get("cells") or {}),
        "works": len(harvest.get("openalex_ids") or []),
        "instDois": len(harvest.get("inst_dois") or []),
    }


@router.get("/projects/{project_id}/map")
async def get_map(
    project: ProjectDep,
    session: SessionDep,
    include_map: bool = True,
) -> dict[str, Any]:
    """Spec, validation, harvest/build artifacts and the harvest price
    preview in one call. ``?include_map=false`` skips the (large)
    map.json payload, e.g. while a build job is still running."""
    spec = project.map_spec or mapspec.empty_spec()
    harvest = await load_artifact(session, project.id, "harvest")
    built = await load_artifact(session, project.id, "map.json") if include_map else None
    overrides = (await load_artifact(session, project.id, "overrides")) or {}
    inst = await institution.resolve(session, project.institution_code)
    return {
        "spec": spec,
        "errors": mapspec.validate(spec),
        "harvest": _harvest_summary(harvest, spec) if harvest else None,
        "map": built,
        "overrides": overrides,
        "curation": (project.settings or {}).get("curation") or {},
        "price": harvest_price(spec, with_institution=inst is not None),
    }


# --- jobs --------------------------------------------------------------


@router.post("/projects/{project_id}/map/harvest", response_model=MapJob)
async def start_harvest(project: ProjectDep, response: Response) -> MapJob:
    """Count rows, columns, cells and probes (a job; poll the job
    endpoint). Fails 400 without a usable spec; 402 when the daily
    OpenAlex budget is spent."""
    errors = mapspec.validate(project.map_spec or {})
    if errors:
        raise HTTPException(status_code=400, detail={"errors": errors})
    job_id = await jobs.start(
        project.id,
        "map-harvest",
        lambda handle: _harvest_job(handle, project.id),
    )
    response.status_code = 202
    return MapJob(job_id=job_id)


@router.post("/projects/{project_id}/map/build", response_model=MapJob)
async def start_build(project: ProjectDep, session: SessionDep, response: Response) -> MapJob:
    """Turn the stored harvest into map.json (a job). Fails 400 when no
    harvest artifact exists for the current spec."""
    spec = project.map_spec or {}
    errors = mapspec.validate(spec)
    if errors:
        raise HTTPException(status_code=400, detail={"errors": errors})
    harvest = await load_artifact(session, project.id, "harvest")
    if not harvest or harvest.get("spec_hash") != mapspec.spec_hash(spec):
        raise HTTPException(status_code=400, detail="harvest is missing or stale")
    job_id = await jobs.start(
        project.id,
        "map-build",
        lambda handle: _build_job(handle, project.id),
    )
    response.status_code = 202
    return MapJob(job_id=job_id)


async def _harvest_job(handle: Any, project_id: str) -> dict[str, Any]:
    """The job side of a harvest: own session, fresh project state."""
    maker = async_sessionmaker(get_engine(), expire_on_commit=False)
    async with maker() as session:
        project = await session.get(MapperProject, project_id)
        if project is None:
            raise LookupError(f"project {project_id} vanished")
        return await mapbuild.run_harvest(handle, project, project.map_spec or {})


async def _build_job(handle: Any, project_id: str) -> dict[str, Any]:
    maker = async_sessionmaker(get_engine(), expire_on_commit=False)
    async with maker() as session:
        project = await session.get(MapperProject, project_id)
        if project is None:
            raise LookupError(f"project {project_id} vanished")
        return await mapbuild.run_build(handle, project, project.map_spec or {})


# --- overrides ---------------------------------------------------------


@router.put("/projects/{project_id}/map/overrides")
async def put_overrides(
    project: ProjectDep, body: OverridesIn, session: SessionDep
) -> dict[str, Any]:
    """Per-cell view state (dismissed gaps, notes); the map reads it back
    on GET /map."""
    await projects.put_artifact(session, project.id, "map", "overrides", body.overrides)
    await projects.log_event(session, project.id, "map_overrides", {"cells": len(body.overrides)})
    return {"overrides": body.overrides}


@router.put("/projects/{project_id}/map/curation")
async def put_curation(
    project: ProjectDep, body: CurationIn, session: SessionDep
) -> dict[str, Any]:
    """Map curation (cluster renames, hidden and merged clusters, starred
    or hidden closest works and quotes, hidden matrix axes) merged into
    ``MapperProject.settings["curation"]``, so it survives reloads and
    feeds the report. Top-level sections are replaced wholesale; the
    browser sends every section it manages."""
    settings = dict(project.settings or {})
    merged = dict(settings.get("curation") or {})
    merged.update(body.curation)
    settings["curation"] = merged
    project.settings = settings
    await session.commit()
    await projects.log_event(
        session, project.id, "map_curation", {"sections": sorted(body.curation)}
    )
    return {"curation": merged}


# --- export ------------------------------------------------------------


@router.get("/projects/{project_id}/map/export")
async def export_map(
    project: ProjectDep, session: SessionDep, format: str = "csv"
) -> StreamingResponse:
    """The gap matrix as CSV, or the whole map.json as JSON download."""
    if format not in ("csv", "json"):
        raise HTTPException(status_code=400, detail="format must be csv or json")
    built = await load_artifact(session, project.id, "map.json")
    if built is None:
        raise HTTPException(status_code=404, detail="the map has not been built yet")
    spec = project.map_spec or mapspec.empty_spec()
    spec_rows = {row["id"]: row for row in mapspec.rows(spec)}
    spec_cols = {col["id"]: col for col in mapspec.columns(spec)}
    stem = f"journal-browser-map-{project.id}"

    if format == "json":
        payload = json.dumps(built, ensure_ascii=False, indent=2)
        return StreamingResponse(
            iter([payload]),
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="{stem}.json"'},
        )

    cells = {(cell["m"], cell["t"]): cell for cell in built.get("cells") or []}
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        [
            "row",
            "row label",
            "column",
            "column label",
            "total",
            "institution",
            "expected",
            "verdict",
            "gap",
            "modifier",
        ]
    )
    for row_id, row in spec_rows.items():
        for col_id, col in spec_cols.items():
            cell = cells.get((row_id, col_id), {})
            writer.writerow(
                csv_cells(
                    [
                        row_id,
                        row.get("label") or row_id,
                        col_id,
                        col.get("label") or col_id,
                        cell.get("total"),
                        cell.get("inst"),
                        cell.get("expected"),
                        cell.get("verdict") or "",
                        "yes" if cell.get("gap") else "",
                        cell.get("modifier") if cell.get("modifier") is not None else "",
                    ]
                )
            )
    return StreamingResponse(
        iter([buffer.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{stem}.csv"'},
    )
