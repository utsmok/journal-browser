"""Mapper work routes for the inspector: merged citation links with
version roll-up, and the free enrichment calls (iCite RCR, DataCite
related identifiers). The work record itself lives in platform.py.
"""

from typing import Any

from fastapi import APIRouter, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from ...models.mapper import MapperWork
from ...services.mapper import edges as edges_service
from ...services.mapper import works as works_service
from ...services.mapper.context import SessionDep
from . import schemas

router = APIRouter(tags=["mapper"])


async def _work_or_404(session: AsyncSession, work_id: int) -> MapperWork:
    work = await session.get(MapperWork, work_id)
    if work is None:
        raise HTTPException(status_code=404)
    return work


@router.get("/works/{work_id}/links", response_model=schemas.WorkLinksOut)
async def work_links(work_id: int, session: SessionDep) -> schemas.WorkLinksOut:
    """Merged citation links touching one work ("found by N sources")
    and its version groups (preprint and version of record together)."""
    await _work_or_404(session, work_id)
    report: dict[str, Any] = await edges_service.inspector_network(session, work_id)
    return schemas.WorkLinksOut(
        edges=[schemas.WorkEdgeOut(**edge) for edge in report["edges"]],
        versions=[
            schemas.VersionGroupOut(
                primary=group["primary"],
                members=[schemas.VersionMemberOut(**member) for member in group["members"]],
                member_ids=group["member_ids"],
            )
            for group in report["versions"]
        ],
    )


@router.post("/works/{work_id}/enrich", response_model=schemas.EnrichOut)
async def enrich_work(work_id: int, session: SessionDep) -> schemas.EnrichOut:
    """Run the free enrichment calls (iCite RCR for the PubMed id,
    DataCite related identifiers for the DOI) and store the values in
    the work's per_source. Makes no paid call; OpenAlex fwci and
    percentiles ride in the stored record already."""
    row = await works_service.enrich(session, work_id)
    if row is None:
        raise HTTPException(status_code=404)
    return schemas.EnrichOut(work_id=row.id, per_source=row.per_source or {})
