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
from pathlib import Path
from typing import Any
from uuid import uuid4

from currency_converter import CurrencyConverter
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..currency import ECB_ENTITY, ECB_SOURCE
from ..ingest import store_raw_file
from .common import HarvestDataError, _download_client, download_with_retry, run_harvest

logger = logging.getLogger(__name__)

URL = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist.zip"
SUFFIX = ".zip"


async def fetch_ecb_rates(session: AsyncSession) -> dict[str, Any]:
    """Download, validate, and land the ECB history zip."""

    async def body(ingest) -> dict[str, Any]:  # type: ignore[no-untyped-def]
        landing = Path(get_settings().landing_dir) / "downloads"
        landing.mkdir(parents=True, exist_ok=True)
        tmp = landing / f"ecb-{uuid4().hex}{SUFFIX}"
        try:
            async with _download_client(retries=3) as client:
                await download_with_retry(
                    lambda: client.download(URL, tmp),
                    tmp,
                    retries=3,
                    label=f"{ECB_SOURCE}/{ECB_ENTITY}",
                )
            try:
                CurrencyConverter(
                    currency_file=str(tmp),
                    fallback_on_missing_rate=True,
                    fallback_on_wrong_date=True,
                )
            except Exception as exc:
                raise HarvestDataError(f"ecb-rates: invalid zip payload ({exc})") from exc
            data = tmp.read_bytes()
        finally:
            tmp.unlink(missing_ok=True)
        _, _, is_new = await store_raw_file(
            session,
            ECB_SOURCE,
            ECB_ENTITY,
            URL,
            data,
            SUFFIX,
            source_pk=URL,
            harvest_run_id=ingest.run_id,
        )
        await ingest.commit()
        return {"bytes": len(data), "new_version": is_new}

    return await run_harvest(ECB_SOURCE, ECB_ENTITY, "all", {"url": URL}, body, session)


async def main(session: AsyncSession, limit: int | None = None) -> dict[str, Any]:
    """Land the zip (--limit accepted for the shared runner, unused)."""
    return await fetch_ecb_rates(session)
