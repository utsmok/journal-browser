"""Backfill deal_journals.issn_l from the harvested issn_map.

Runs after the OpenAlex sources sweep (which indexes every variant ISSN
to its linking ISSN). Deal rows that still cannot resolve are flagged
needs_curation instead of being dropped (limitation: issn-mapping).
"""

import logging
from typing import Any, cast

from sqlalchemy import exists, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Deal, DealJournal
from .common import lookup_issn_l, run_harvest

logger = logging.getLogger(__name__)


async def backfill_deal_issn_l(session: AsyncSession) -> dict[str, int]:
    """Resolve deal_journals.issn_l from the harvested issn_map and flag
    rows that still cannot resolve; records the harvest run (source
    issn_backfill, entity deal)."""

    async def body(ingest: Any) -> dict[str, int]:
        rows = (
            (await session.execute(select(DealJournal).where(DealJournal.issn_l.is_(None))))
            .scalars()
            .all()
        )
        resolved = 0
        unresolved = 0
        for row in rows:
            issn_l = await lookup_issn_l(session, row.issn)
            if issn_l:
                row.issn_l = issn_l
                row.needs_curation = False
                # The check constraint pairs the flag with its reason: a row
                # flagged by an earlier run still carries that run's reason.
                row.needs_curation_reason = None
                resolved += 1
            else:
                row.needs_curation = True
                row.needs_curation_reason = "issn could not be resolved to ISSN-L"
                unresolved += 1
        # Deals with no journal rows at all need curation (JCT lists are never
        # empty; scraper-only deals without a resolvable list are the gap).
        no_journals = ~exists(select(DealJournal.deal_id).where(DealJournal.deal_id == Deal.id))
        result = cast(
            CursorResult[Any],
            await session.execute(
                update(Deal)
                .where(no_journals, Deal.needs_curation.is_(False))
                .values(needs_curation=True, needs_curation_reason="no journal list resolved")
            ),
        )
        stats = {
            "resolved": resolved,
            "unresolved": unresolved,
            "empty_deals": result.rowcount or 0,
        }
        logger.info("issn backfill: %s", stats)
        return stats

    return await run_harvest("issn_backfill", "deal", "unresolved", {}, body, session)
