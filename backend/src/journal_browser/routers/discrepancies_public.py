"""GET /public/discrepancies: the verified venue disagreements anyone can
read, and /{issn_l}/{field}/corrections the report text for one of them.

Read-only by design: the rows come from the raw-payload re-check
(jobs/verify_discrepancies.py stores the outcome as one JSON artifact,
services/discrepancy_verification.py), so only rows whose stored values
still reproduce are listed — from the stored payloads, or for
``confirmed_absent`` rows from the DOAJ CSV feed's own journal columns
when the stored DOAJ record is absent; the summary counts the withheld
rows and why. No login, no curation actions, no pin
preview: the admin surface keeps those. Correction drafts are the one
write-shaped output, and they render read-only text for confirmed rows
only, for reports to the sources."""

from collections import Counter
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query

from ..schemas import (
    CorrectionDraftsOut,
    DataIssuesOut,
    PublicDiscrepancyOut,
    PublicDiscrepancyPageOut,
    VenueDiscrepancyGroupOut,
)
from ..services.data_issues import data_issues
from ..services.discrepancy_verification import load_verification
from ..services.venue_discrepancies import correction_channels, correction_drafts, homepage_links
from .admin.auth import SessionDep

router = APIRouter(prefix="/public", tags=["public"])


@router.get("/data-issues", response_model=DataIssuesOut)
async def list_data_issues(session: SessionDep) -> DataIssuesOut:
    """The data issues OJB finds in its sources, counted with a few
    examples each, for the public issue register."""
    return await data_issues(session)


@router.get("/discrepancies", response_model=PublicDiscrepancyPageOut)
async def list_public_discrepancies(
    session: SessionDep,
    source: Annotated[str | None, Query(max_length=32)] = None,
    field: Annotated[str | None, Query(max_length=64)] = None,
    include_minor: bool = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> PublicDiscrepancyPageOut:
    """The verified disagreements, optionally those where ``source``
    dissents on ``field``; minor ones only on request. Unverified rows
    never list; the summary says how many are withheld and why."""
    artifact = load_verification()
    if artifact is None:
        raise HTTPException(404, "not verified yet: jobs/verify_discrepancies.py writes the report")
    levels = {"conflict", "minor"} if include_minor else {"conflict"}
    listed = [
        row
        for row in artifact.rows
        if row.verification.status in ("confirmed", "confirmed_absent") and row.level in levels
    ]
    shown = [
        # The channels are bibliocanon's current CORRECTIONS, not job output.
        PublicDiscrepancyOut(
            **row.model_dump(exclude={"fix_at"}),
            fix_at=correction_channels(row.dissent),
            evidence=row.verification.evidence,
        )
        for row in listed
        if (source is None or source in row.dissent) and (field is None or row.field == field)
    ]
    # The filter menus count every listed row, whatever the filters select.
    groups = Counter((s, row.field, row.level) for row in listed for s in row.dissent)
    page = shown[offset : offset + limit]
    homepages = [row for row in page if row.field == "homepage"]
    links = await homepage_links(
        session, (value for row in homepages for value in row.values.values())
    )
    for row in homepages:
        row.links = {s: links[v] for s, v in row.values.items() if v in links}
    return PublicDiscrepancyPageOut(
        total=len(shown),
        items=page,
        groups=[
            VenueDiscrepancyGroupOut(source=s, field=f, level=level, count=n)
            for (s, f, level), n in sorted(groups.items())
        ],
        summary=artifact.summary,
    )


@router.get("/discrepancies/{issn_l}/{field}/corrections", response_model=CorrectionDraftsOut)
async def get_public_correction_drafts(
    session: SessionDep, issn_l: str, field: str
) -> CorrectionDraftsOut:
    """The text to send each dissenting source for one verified
    disagreement, in the shape its channel takes."""
    artifact = load_verification()
    confirmed = bool(artifact) and any(
        row.issn_l == issn_l
        and row.field == field
        and row.verification.status in ("confirmed", "confirmed_absent")
        for row in artifact.rows
    )
    if not confirmed:
        raise HTTPException(404, f"{issn_l} has no verified disagreement on {field}")
    drafts = await correction_drafts(session, issn_l, field)
    if drafts is None:
        raise HTTPException(404, f"{issn_l} has no disagreement on {field}")
    return CorrectionDraftsOut(issn_l=issn_l, field=field, drafts=drafts)
