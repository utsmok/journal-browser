"""Copy-citation rendering: doi.org content negotiation, cached per style.

doi.org renders the citation itself (CSL styles over the registration
agency's metadata: ``apa``, ``bibtex``, or any other style name it
serves); this module negotiates one DOI through bibliofabric's
``DoiClient.citation`` and caches the rendered text in
``work_citation_cache``, so repeat copies never re-fetch. One DOI per
request — there is no bulk path that would want offline rendering, and
``DoiClient.citations`` covers that case if one appears.
"""

import logging
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from bibliofabric.doi import DoiClient
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import WorkCitationFormat

logger = logging.getLogger(__name__)

#: A cached citation older than this re-fetches from doi.org.
TTL_DAYS = 90


async def citation_for_doi(
    session: AsyncSession, doi: str, style: str, *, ttl_days: int = TTL_DAYS
) -> str | None:
    """The rendered citation for one DOI; None when doi.org has no
    metadata for it. Fresh cache rows answer from work_citation_cache;
    otherwise doi.org renders the style once and the text is cached (a
    bibliofabric APIError propagates; the router maps it to 502)."""
    cutoff = datetime.now(UTC) - timedelta(days=max(ttl_days, 0))
    cached = await session.scalar(
        select(WorkCitationFormat.citation).where(
            WorkCitationFormat.doi == doi,
            WorkCitationFormat.style == style,
            WorkCitationFormat.fetched_at >= cutoff,
        )
    )
    if cached is not None:
        return cached

    async with DoiClient(mailto=get_settings().contact_email) as client:
        rendered = str(await client.citation(doi, style))  # NotFoundError: no metadata

    stmt = pg_insert(cast("Any", WorkCitationFormat.__table__)).values(
        {"doi": doi, "style": style, "citation": rendered}
    )
    await session.execute(
        stmt.on_conflict_do_update(
            index_elements=["doi", "style"],
            set_={"citation": rendered, "fetched_at": text("now()")},
        )
    )
    return rendered
