"""/api/v1/{code}/deals: one institution's deal register with journal counts.

The register is exactly the deals the institution participates in (a
deal_institutions row; owner decision 2026-10-23), counted by effective
coverage: the shared sheet list, or the institution's scoped override list
when its relation sets journal_override.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer

from ..db import get_session
from ..deps import InstitutionDep
from ..docs import parse_blocks
from ..models import Deal, DealInstitution, DealJournal, Publisher
from ..schemas import ContractTextIndexRow, ContractTextOut, DealOut, ReadDealOut
from ..services.deal_coverage import apc_agg, covered_join, deal_institution_join, portal_agg
from ..services.deals import deal_out, deals_list
from ..services.read_deals import read_deals_list

router = APIRouter(prefix="/deals", tags=["deals"])

SessionDep = Annotated[AsyncSession, Depends(get_session)]


@router.get("", response_model=list[DealOut])
async def list_deals(
    session: SessionDep,
    institution: InstitutionDep,
    status: Annotated[str, Query(pattern="^(current|archive|all)$")] = "current",
) -> list[DealOut]:
    return await deals_list(session, institution, status)


@router.get("/read", response_model=list[ReadDealOut])
async def list_read_deals(session: SessionDep, institution: InstitutionDep) -> list[ReadDealOut]:
    """The institution's read deals (full-text access), with match rules
    and cited stats of the last three complete citing years."""
    return await read_deals_list(session, institution)


@router.get("/contract-text-index", response_model=list[ContractTextIndexRow])
async def contract_text_index(
    session: SessionDep, institution: InstitutionDep
) -> list[ContractTextIndexRow]:
    """Stored contract text as plain markdown, one row per deal that has it.
    The deals page fetches this lazily once the reader searches, so the
    register list stays small."""
    rows = (
        await session.execute(
            select(Deal.id, Deal.contract_text)
            .join(DealInstitution, deal_institution_join(institution.id))
            .where(Deal.contract_text.is_not(None))
        )
    ).all()
    return [ContractTextIndexRow(deal_id=deal_id, text=text or "") for deal_id, text in rows]


@router.get("/{deal_id}", response_model=DealOut)
async def deal_detail(deal_id: int, session: SessionDep, institution: InstitutionDep) -> DealOut:
    covered = covered_join(institution.id)
    apc = apc_agg(institution)
    portal = portal_agg(institution.id)
    row = (
        await session.execute(
            covered(
                select(
                    Deal,
                    Publisher.name,
                    func.count(DealJournal.issn_l.distinct()),
                    func.coalesce(apc.c.apc_euro_total, 0),
                    func.coalesce(apc.c.apc_n, 0),
                    func.coalesce(portal.c.portal_n, 0),
                )
                .outerjoin(Publisher, Publisher.id == Deal.publisher_id)
                .outerjoin(apc, apc.c.deal_id == Deal.id)
                .outerjoin(portal, portal.c.deal_id == Deal.id)
                .where(Deal.id == deal_id)
                .group_by(
                    Deal.id,
                    Publisher.name,
                    apc.c.apc_euro_total,
                    apc.c.apc_n,
                    portal.c.portal_n,
                )
            )
        )
    ).first()
    if row is None:
        raise HTTPException(status_code=404, detail="deal not found")
    deal, name, count, euro, n, portal_n = row
    return deal_out(deal, name, int(count or 0), euro, n, int(portal_n or 0))


@router.get("/{deal_id}/contract-text", response_model=ContractTextOut)
async def deal_contract_text(
    deal_id: int, session: SessionDep, institution: InstitutionDep
) -> ContractTextOut:
    """The deal's contract PDF as markdown, parsed into the docs renderer's
    blocks. The stored text is the offline Docling conversion
    (jobs/extract_contract_text.py); 404 while none is stored."""
    row = (
        await session.execute(
            select(Deal, Publisher.name)
            .options(undefer(Deal.contract_text))
            .outerjoin(Publisher, Publisher.id == Deal.publisher_id)
            .join(DealInstitution, deal_institution_join(institution.id))
            .where(Deal.id == deal_id, Deal.contract_text.is_not(None))
        )
    ).first()
    if row is None:
        raise HTTPException(status_code=404, detail="contract text not found")
    deal, publisher_name = row
    blocks = []
    for i, block in enumerate(parse_blocks(deal.contract_text or "")):
        # The page's h1 is the deal; the contract document's own top
        # heading is a section like the rest (BlockContent drops level 1).
        if block.get("level") == 1:
            block["level"] = 2
        blocks.append({"key": f"b{i:03d}", **block, "edited": False})
    return ContractTextOut(
        deal_id=deal.id,
        publisher_name=publisher_name,
        contract_url=deal.contract_url,
        converted_at=deal.contract_text_at,
        blocks=blocks,
    )
