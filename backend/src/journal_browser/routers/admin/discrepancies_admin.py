"""GET /admin/venue-discrepancies: where DOAJ and OpenAlex disagree about
a journal, grouped by the source to tell, with the agreement rate per
field; /{issn_l}/{field}/corrections returns the text to send each
dissenting source, and /{issn_l}/{field}/preview what pinning the field to
one source's value would change (services/venue_discrepancies.py
and harvest/venue_fusion.py)."""

from typing import Annotated

from bibliocanon.curation import compare_fusions
from fastapi import APIRouter, HTTPException, Query

from ...harvest.venue_fusion import preview_pin
from ...schemas import (
    CorrectionDraftsOut,
    OpindxDiscrepancyPageOut,
    PinPreviewOut,
    VenueDiscrepancyPageOut,
)
from ...services.opindx_discrepancies import opindx_discrepancies
from ...services.venue_discrepancies import correction_drafts, venue_discrepancies
from .auth import AdminDep, SessionDep

router = APIRouter(prefix="/admin", tags=["admin"])


@router.get("/venue-discrepancies", response_model=VenueDiscrepancyPageOut)
async def list_venue_discrepancies(
    session: SessionDep,
    _: AdminDep,
    source: Annotated[str | None, Query(max_length=32)] = None,
    field: Annotated[str | None, Query(max_length=64)] = None,
    include_minor: bool = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> VenueDiscrepancyPageOut:
    return await venue_discrepancies(
        session,
        source=source,
        field=field,
        include_minor=include_minor,
        limit=limit,
        offset=offset,
    )


@router.get("/venue-discrepancies/{issn_l}/{field}/corrections", response_model=CorrectionDraftsOut)
async def get_correction_drafts(
    session: SessionDep, _: AdminDep, issn_l: str, field: str
) -> CorrectionDraftsOut:
    drafts = await correction_drafts(session, issn_l, field)
    if drafts is None:
        raise HTTPException(404, f"{issn_l} has no disagreement on {field}")
    return CorrectionDraftsOut(issn_l=issn_l, field=field, drafts=drafts)


@router.get("/venue-discrepancies/{issn_l}/{field}/preview", response_model=PinPreviewOut)
async def get_pin_preview(
    session: SessionDep,
    _: AdminDep,
    issn_l: str,
    field: str,
    source: Annotated[str, Query(max_length=32)],
) -> PinPreviewOut:
    pair = await preview_pin(session, issn_l, field, source)
    if pair is None:
        raise HTTPException(404, f"No stored source record to fuse for {issn_l}")
    venue, pinned = pair
    return PinPreviewOut(
        issn_l=issn_l,
        field=field,
        source=source,
        changes=compare_fusions([venue], [pinned]),
        oa_model_before=venue.oa_model,
        oa_model_after=pinned.oa_model,
    )


@router.get("/opindx-discrepancies", response_model=OpindxDiscrepancyPageOut)
async def list_opindx_discrepancies(_: AdminDep) -> OpindxDiscrepancyPageOut:
    """Where the Opindx OJF scores and the stored OpenAlex record disagree
    about a journal, with the per-field agreement table, as harvest_opindx
    last stored it."""
    page = opindx_discrepancies()
    if page is None:
        raise HTTPException(404, "not built yet: jobs/harvest_opindx.py builds it weekly")
    return page
