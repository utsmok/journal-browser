"""Offline Docling conversion of deal contract PDFs (RESEARCH_FOLLOWUPS 8).

Every deal with a contract_url has its PDF downloaded and hashed on each
run; new or changed PDFs are converted to Markdown with Docling and stored
on the deal (contract_text, contract_text_sha256, contract_text_at).
Failures land in contract_text_error and are retried on the next run; a
conversion that fails after a sha change leaves the old text and its old
hash in place, so the next run tries again.

Docling is heavy (torch plus layout models): it lives in the optional uv
group `docling`, is imported inside convert_pdf, and must never be
imported by services or routers. jobs/extract_contract_text.py is the only
entry point. Plain web file, not an academic API: a direct httpx download,
no bibliofabric client.
"""

import asyncio
import hashlib
import io
import logging
import re
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer

from ..models import Deal
from .common import run_harvest

logger = logging.getLogger(__name__)

# Contract PDFs are tens of MB behind a slow host; give the transfer room.
_TIMEOUT = httpx.Timeout(300.0, connect=15.0)
_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; open-journal-browser/1.0; contract-text job)"}
# Below this the PDF had no usable text layer (a scan or an image-only
# page set) and the OCR pass earns its cost.
_MIN_TEXT_LAYER_CHARS = 200


def _visible_chars(markdown: str) -> int:
    """Non-whitespace characters outside image placeholders: a scanned page
    converts to little but `<!-- image -->` comments, which must not count
    as a text layer."""
    cleaned = re.sub(r"<!--.*?-->", "", markdown, flags=re.DOTALL)
    return len(re.sub(r"\s+", "", cleaned))


Fetch = Callable[[str], Awaitable[bytes]]
Convert = Callable[[bytes], str]


async def download_pdf(url: str) -> bytes:
    """The contract file itself. openaccess.nl fronts a bot wall, so the
    job sends a browser-shaped User-Agent like the page scraper does."""
    async with httpx.AsyncClient(
        headers=_HEADERS, timeout=_TIMEOUT, follow_redirects=True
    ) as client:
        resp = await client.get(url)
        resp.raise_for_status()
        return resp.content


_CONVERTERS: dict[bool, Any] = {}


def convert_pdf(data: bytes) -> str:
    """PDF bytes to Markdown with Docling on CPU. OCR stays off unless the
    first pass found no text layer. Loads Docling inside the call: the
    default install (backend image, tests) has no docling."""
    from docling.datamodel.base_models import DocumentStream, InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions
    from docling.document_converter import DocumentConverter, PdfFormatOption

    def _converter(*, ocr: bool) -> Any:
        conv = _CONVERTERS.get(ocr)
        if conv is None:
            opts = PdfPipelineOptions()
            opts.do_ocr = ocr
            conv = DocumentConverter(
                allowed_formats=[InputFormat.PDF],
                format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=opts)},
            )
            _CONVERTERS[ocr] = conv
        return conv

    def _pdf() -> DocumentStream:
        return DocumentStream(name="contract.pdf", stream=io.BytesIO(data))

    result = _converter(ocr=False).convert(_pdf())
    markdown = result.document.export_to_markdown()
    if _visible_chars(markdown) < _MIN_TEXT_LAYER_CHARS:
        result = _converter(ocr=True).convert(_pdf())
        markdown = result.document.export_to_markdown()
    return markdown


def _stamp_error(deal: Deal, exc: Exception) -> None:
    deal.contract_text_error = f"{type(exc).__name__}: {exc}"[:2000]


async def harvest_contract_text(
    session: AsyncSession,
    *,
    limit: int | None = None,
    fetch: Fetch | None = None,
    convert: Convert | None = None,
) -> dict[str, int]:
    """Download, hash, and convert every deal contract PDF. Commits after
    each deal: a run over 60 contracts must resume where it stopped."""
    fetch_fn = fetch or download_pdf
    convert_fn = convert or convert_pdf

    async def _body(_ingest: Any) -> dict[str, Any]:
        deals = (
            (
                await session.execute(
                    select(Deal)
                    .options(undefer(Deal.contract_text))
                    .where(Deal.contract_url.is_not(None))
                    .order_by(Deal.id)
                )
            )
            .scalars()
            .all()
        )
        if limit is not None:
            deals = deals[:limit]
        stats = {"scanned": 0, "unchanged": 0, "converted": 0, "failed": 0}
        for deal in deals:
            stats["scanned"] += 1
            assert deal.contract_url is not None  # narrowed by the select
            try:
                data = await fetch_fn(deal.contract_url)
            except Exception as exc:
                _stamp_error(deal, exc)
                await session.commit()
                stats["failed"] += 1
                logger.warning("contract fetch failed deal=%s: %s", deal.id, exc)
                continue
            sha = hashlib.sha256(data).hexdigest()
            if deal.contract_text is not None and deal.contract_text_sha256 == sha:
                if deal.contract_text_error is not None:
                    deal.contract_text_error = None
                    await session.commit()
                stats["unchanged"] += 1
                continue
            try:
                markdown = await asyncio.to_thread(convert_fn, data)
            except Exception as exc:
                _stamp_error(deal, exc)
                await session.commit()
                stats["failed"] += 1
                logger.warning("contract conversion failed deal=%s: %s", deal.id, exc)
                continue
            deal.contract_text = markdown
            deal.contract_text_sha256 = sha
            deal.contract_text_at = datetime.now(UTC)
            deal.contract_text_error = None
            await session.commit()
            stats["converted"] += 1
            logger.info("contract text stored deal=%s sha=%s", deal.id, sha[:12])
        return stats

    return await run_harvest(
        "contract_text",
        "deal",
        "extract",
        {"limit": limit},
        _body,
        session,
    )
