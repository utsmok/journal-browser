"""ECB euro foreign-exchange reference rates: one zip download.

The ECB republishes the full daily history every working day at
https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist.zip (about
645 KB). The file lands verbatim and nothing parses it here:
journal_browser.currency reads the newest landed copy through
CurrencyConverter(currency_file=...) when it converts APC prices, so the
rates follow the ECB instead of the table bundled in the
currencyconverter wheel, which ends at its 2026-10-30 release. Rerun
freely: a re-fetch of the same version touches the landed file, and a
changed version lands beside it as a new content-addressed copy.
"""

import logging
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ..currency import ECB_ENTITY, ECB_SOURCE
from .common import download_to_landing, run_harvest

logger = logging.getLogger(__name__)

URL = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist.zip"
SUFFIX = ".zip"


async def fetch_ecb_rates(session: AsyncSession) -> dict[str, Any]:
    """Land the ECB history zip; the download is the whole harvest."""

    async def body(ingest) -> dict[str, Any]:  # type: ignore[no-untyped-def]
        data, is_new = await download_to_landing(
            session, ingest, ECB_SOURCE, ECB_ENTITY, URL, SUFFIX, source_pk=URL
        )
        await ingest.commit()
        return {"bytes": len(data), "new_version": is_new}

    return await run_harvest(ECB_SOURCE, ECB_ENTITY, "all", {"url": URL}, body, session)


async def main(session: AsyncSession, limit: int | None = None) -> dict[str, Any]:
    """Land the zip (--limit accepted for the shared runner, unused)."""
    return await fetch_ecb_rates(session)
