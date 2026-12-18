"""GET /admin/venue-discrepancies: where DOAJ and OpenAlex disagree about
a journal, grouped by the source to tell, with the agreement rate per
field; /{issn_l}/{field}/corrections returns the text to send each
dissenting source (services/venue_discrepancies.py)."""

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query

from ...schemas import CorrectionDraftsOut, VenueDiscrepancyPageOut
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
