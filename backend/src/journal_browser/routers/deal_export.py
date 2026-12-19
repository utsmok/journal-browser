"""/api/v1/deals/export: the national deal register as open data.

Unscoped on purpose (JB-17): the register describes agreements for the
whole country, not one institution, so the answer is the same for every
reader. The JSON route carries every participating institution's name;
the CSV mirror keeps spreadsheets away from the API console.
"""

import json
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import get_session
from ..models import Deal, DealInstitution, DealJournal, Institution, Publisher
from ..schemas import DealExportOut
from ..services.csv_export import csv_response, csv_stream

router = APIRouter(tags=["deals"])

SessionDep = Annotated[AsyncSession, Depends(get_session)]

#: Column order of the CSV mirror; the JSON model owns the same fields.
CSV_HEADER = [
    "id",
    "esac_id",
    "publisher_name",
    "consortium",
    "status",
    "start_year",
    "end_year",
    "duration_text",
    "corresponding_authors_only",
    "summary",
    "cap_text",
    "cap_numbers",
    "contract_url",
    "openaccess_nl_url",
    "jct_data_url",
    "needs_curation",
    "needs_curation_reason",
    "updated_at",
    "institutions",
    "n_shared_journals",
]

StatusQuery = Annotated[str, Query(pattern="^(current|archive|all)$")]


def _participating_names() -> Any:
    """'; '-joined names of the institutions with a deal_institutions row
    (any participation value: the row itself is the participation record,
    owner decision 2026-10-23)."""
    return (
        select(func.string_agg(Institution.name, "; "))
        .select_from(DealInstitution)
        .join(Institution, Institution.id == DealInstitution.institution_id)
        .where(DealInstitution.deal_id == Deal.id)
        .correlate(Deal)
        .label("institutions")
    )


def _shared_journal_count() -> Any:
    return (
        select(func.count())
        .select_from(DealJournal)
        .where(
            DealJournal.deal_id == Deal.id,
            DealJournal.institution_id.is_(None),
            DealJournal.excluded.is_(False),
        )
        .correlate(Deal)
        .label("n_shared_journals")
    )


def _export_stmt(status: str) -> Any:
    stmt = (
        select(
            Deal,
            Publisher.name,
            _participating_names(),
            func.coalesce(_shared_journal_count(), 0),
        )
        .outerjoin(Publisher, Publisher.id == Deal.publisher_id)
        .order_by(Publisher.name.nulls_last(), Deal.id)
    )
    if status != "all":
        stmt = stmt.where(Deal.status == status)
    return stmt


def _export_row(deal: Deal, publisher_name: str | None, names: str | None, n: int) -> DealExportOut:
    return DealExportOut(
        id=deal.id,
        esac_id=deal.esac_id,
        publisher_name=publisher_name,
        consortium=deal.consortium,
        status=deal.status,
        start_year=deal.start_year,
        end_year=deal.end_year,
        duration_text=deal.duration_text,
        corresponding_authors_only=deal.corresponding_authors_only,
        summary=deal.summary,
        cap_text=deal.cap_text,
        cap_numbers=deal.cap_numbers,
        contract_url=deal.contract_url,
        openaccess_nl_url=deal.openaccess_nl_url,
        jct_data_url=deal.jct_data_url,
        needs_curation=deal.needs_curation,
        needs_curation_reason=deal.needs_curation_reason,
        updated_at=deal.updated_at,
        institutions=names.split("; ") if names else [],
        n_shared_journals=int(n),
    )


@router.get("/deals/export", response_model=list[DealExportOut])
async def export_deals(session: SessionDep, status: StatusQuery = "current") -> list[DealExportOut]:
    rows = (await session.execute(_export_stmt(status))).all()
    return [_export_row(deal, pname, names, n) for deal, pname, names, n in rows]


@router.get("/deals/export.csv")
async def export_deals_csv(session: SessionDep, status: StatusQuery = "current"):
    """The same rows as CSV (deals-nl.csv); dict and list cells render as
    compact JSON."""
    stmt = _export_stmt(status)

    def to_row(row: Any) -> list[Any]:
        deal, pname, names, n = row
        return [
            deal.id,
            deal.esac_id,
            pname,
            deal.consortium,
            deal.status,
            deal.start_year,
            deal.end_year,
            deal.duration_text,
            deal.corresponding_authors_only,
            deal.summary,
            deal.cap_text,
            json.dumps(deal.cap_numbers) if deal.cap_numbers is not None else None,
            deal.contract_url,
            deal.openaccess_nl_url,
            deal.jct_data_url,
            deal.needs_curation,
            deal.needs_curation_reason,
            deal.updated_at,
            names.replace("; ", " | ") if names else None,
            int(n),
        ]

    return csv_response("deals-nl.csv", await csv_stream(session, stmt, to_row), CSV_HEADER)
