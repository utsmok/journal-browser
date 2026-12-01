"""Crossref journal records: deposit volumes and metadata coverage.

One paced ``/journals/{issn}`` call per journal stores the DOI counts per
issued year (a publication-volume trend independent of OpenAlex works
counts) and the metadata-coverage fractions (how complete Crossref's
license, affiliation, funder, and ORCID metadata are for the journal).
The pool is bounded to deal-covered and recommended journals: Crossref
does not know every journal (DOAJ-only titles answer 404 and stay NULL),
and one call per journal is too many for all 177k.

The job self-gates: each run takes the limit oldest journals (by
crossref_harvested_at, never-fetched first), so a nightly or weekly run
walks the pool over several runs instead of hammering the polite pool.
Rerun freely.
"""

import logging
from datetime import UTC, datetime
from typing import Any, cast

from bibliofabric.exceptions import NotFoundError
from sqlalchemy import Table, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import DealJournal, Journal
from .common import run_harvest
from .follow import journals_write_lock

logger = logging.getLogger(__name__)

SOURCE = "crossref_journals"
ENTITY_TYPE = "journal"

#: Journals per run; the pool refreshes over several runs.
DEFAULT_LIMIT = 1500


def pool_query() -> Any:
    """Journals worth a Crossref record: any deal journal, plus the
    vouched population the recommendation surfaces draw from (Scimago,
    DOAJ, a curated OpenAlex list). Ordered never-fetched first, then
    least recently fetched."""
    J = Journal
    DJ = DealJournal
    vouched = (
        J.in_scimago.is_(True)
        | J.doaj_in_doaj.is_(True)
        | J.is_in_doaj.is_(True)
        | (func.jsonb_array_length(func.coalesce(J.listed_in, text("'[]'::jsonb"))) > 0)
    )
    return (
        select(J.issn_l)
        .where(J.issn_l.in_(select(DJ.issn_l).where(DJ.issn_l.is_not(None)).distinct()) | vouched)
        .order_by(J.crossref_harvested_at.nulls_first(), J.issn_l)
    )


async def harvest_crossref_journals(
    session: AsyncSession, limit: int = DEFAULT_LIMIT
) -> dict[str, Any]:
    """Fetch Crossref journal records for the next slice of the pool."""

    async def body(ingest) -> dict[str, Any]:  # type: ignore[no-untyped-def]
        from bibliofabric.crossref import CrossrefClient

        issn_ls = (await session.execute(pool_query().limit(limit))).scalars().all()
        if not issn_ls:
            return {"journals": 0, "records": 0, "not_found": 0}
        records = not_found = 0
        pending: list[tuple[str, dict[str, Any]]] = []

        async def flush() -> None:
            # One short locked write per block: the HTTP calls stay outside
            # the journals write lock (harvest/follow.py).
            if not pending:
                return
            await journals_write_lock(session)
            for key, values in pending:
                await session.execute(
                    cast(Table, Journal.__table__)
                    .update()
                    .where(Journal.__table__.c.issn_l == key)
                    .values(**values)
                )
            pending.clear()
            await ingest.commit()

        async with CrossrefClient(mailto=get_settings().contact_email) as client:
            for issn_l in issn_ls:
                try:
                    journal = await client.journals.get(issn_l)
                except NotFoundError:
                    # Crossref does not know the journal; stamp the attempt
                    # so it does not retry every run.
                    not_found += 1
                    pending.append((issn_l, {"crossref_harvested_at": datetime.now(UTC)}))
                    continue
                dois_by_year = (
                    dict(journal.breakdowns.dois_by_issued_year) if journal.breakdowns else {}
                )
                coverage = journal.coverage or {}
                await ingest.ingest_record(
                    issn_l,
                    journal.model_dump(mode="json"),
                )
                pending.append(
                    (
                        issn_l,
                        {
                            "crossref_dois_by_year": {str(y): n for y, n in dois_by_year.items()},
                            "crossref_coverage": dict(coverage),
                            "crossref_harvested_at": datetime.now(UTC),
                        },
                    )
                )
                records += 1
                if len(pending) >= 100:
                    await flush()
            await flush()
        return {"journals": len(issn_ls), "records": records, "not_found": not_found}

    return await run_harvest(
        SOURCE, ENTITY_TYPE, "deal_recommended", {"limit": limit}, body, session
    )
