"""OAI-PMH Identify harvester for jisc_repositories (JB-12).

OAI-PMH describes repositories, not journals, so it enriches
``jisc_repositories`` via ``bibliocanon.adapters.venue.oai.oai_venue``:
- Queries ``?verb=Identify`` on each ``jisc_repositories.oai_url`` endpoint
  not checked within ``OAI_TTL_DAYS``.
- Parses the XML response into ``bibliofabric.oai.OaiIdentifyResponse``
  (including ``<description>`` text in extra fields so ``oai_venue`` can
  extract re3data/OpenDOAR identifiers).
- Stores the raw Identify JSON and adapted venue record in
  ``source_records`` (source ``oai_pmh``, entity_type ``repository``).
- Fills ``jisc_repositories.name`` only when it is currently NULL.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any
from xml.etree import ElementTree as ET

from bibliocanon.adapters.venue.oai import oai_venue
from bibliofabric.oai import OAI_NAMESPACE, OaiIdentify, OaiIdentifyResponse
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import JiscRepository, SourceRecord
from .common import fetch_bytes, run_harvest

logger = logging.getLogger(__name__)

SOURCE = "oai_pmh"
ENTITY_TYPE = "repository"
OAI_TTL_DAYS = 90
CHUNK = 25


def _tag_text(parent: ET.Element, name: str) -> str | None:
    el = parent.find(f"{OAI_NAMESPACE}{name}")
    if el is None:
        el = parent.find(name)
    return el.text.strip() if el is not None and el.text and el.text.strip() else None


def parse_identify_xml(body: bytes) -> OaiIdentifyResponse:
    """Parse an OAI-PMH Identify XML payload into OaiIdentifyResponse."""
    root = ET.fromstring(body)
    ident_el = root.find(f"{OAI_NAMESPACE}Identify")
    if ident_el is None:
        ident_el = root.find("Identify")
    if ident_el is None:
        raise ValueError("missing <Identify> element")
    descriptions: list[str] = []
    for desc in ident_el.findall(f"{OAI_NAMESPACE}description"):
        txt = "".join(desc.itertext()).strip()
        if txt:
            descriptions.append(txt)
    extra: dict[str, Any] = {}
    if descriptions:
        extra["description"] = " ".join(descriptions)
    admin_emails = [
        el.text.strip()
        for el in ident_el.findall(f"{OAI_NAMESPACE}adminEmail")
        if el.text and el.text.strip()
    ]
    identify = OaiIdentify(
        repository_name=_tag_text(ident_el, "repositoryName"),
        base_url=_tag_text(ident_el, "baseURL"),
        protocol_version=_tag_text(ident_el, "protocolVersion"),
        earliest_datestamp=_tag_text(ident_el, "earliestDatestamp"),
        deleted_record=_tag_text(ident_el, "deletedRecord"),
        granularity=_tag_text(ident_el, "granularity"),
        admin_emails=admin_emails,
        **extra,
    )
    return OaiIdentifyResponse(
        identify=identify,
        response_date=_tag_text(root, "responseDate"),
    )


async def _recent_checks(session: AsyncSession, keys: list[str], ttl_days: int) -> set[str]:
    if not keys:
        return set()
    cutoff = datetime.now(UTC) - timedelta(days=ttl_days)
    rows = await session.execute(
        select(SourceRecord.source_pk, SourceRecord.harvested_at)
        .ext(distinct_on(SourceRecord.source_pk))
        .where(
            SourceRecord.source == SOURCE,
            SourceRecord.entity_type == ENTITY_TYPE,
            SourceRecord.source_pk.in_(keys),
        )
        .order_by(SourceRecord.source_pk, SourceRecord.harvested_at.desc(), SourceRecord.id.desc())
    )
    return {pk for pk, at in rows.all() if at is not None and at > cutoff}


async def harvest_oai_repositories(
    session: AsyncSession,
    *,
    limit: int | None = 200,
    ttl_days: int = OAI_TTL_DAYS,
) -> dict[str, Any]:
    """Probe OAI-PMH Identify for jisc_repositories rows with an oai_url."""

    async def body(ingest: Any) -> dict[str, Any]:
        stmt = (
            select(JiscRepository.id, JiscRepository.oai_url, JiscRepository.name)
            .where(JiscRepository.oai_url.is_not(None), JiscRepository.oai_url != "")
            .order_by(JiscRepository.id)
        )
        repos = list((await session.execute(stmt)).all())
        recent = await _recent_checks(session, [str(r.id) for r in repos], ttl_days)
        todo = [r for r in repos if str(r.id) not in recent]
        if limit is not None:
            todo = todo[:limit]
        stats: dict[str, Any] = {
            "total_with_oai": len(repos),
            "skipped_recent": len(recent),
            "selected": len(todo),
            "identified": 0,
            "names_filled": 0,
            "failed": 0,
        }
        if not todo:
            return stats

        for start in range(0, len(todo), CHUNK):
            chunk = todo[start : start + CHUNK]
            for repo_id, oai_url, current_name in chunk:
                endpoint = (oai_url or "").strip()
                if not endpoint.startswith(("http://", "https://")):
                    stats["failed"] += 1
                    continue
                sep = "&" if "?" in endpoint else "?"
                try:
                    # fetch_bytes routes the request through bibliofabric's
                    # client: retries on transient failures, typed errors,
                    # and the polite project user agent. Its typed
                    # OaiPmhResource.identify() drops <description>, which
                    # oai_venue needs for re3data/OpenDOAR ids, so the XML
                    # parse stays local (bibliofabric follow-up).
                    identify = parse_identify_xml(
                        await fetch_bytes(f"{endpoint}{sep}verb=Identify", timeout=15.0)
                    )
                except Exception as exc:
                    stats["failed"] += 1
                    logger.debug("oai_repositories: %s (%s) failed: %s", repo_id, endpoint, exc)
                    await ingest.ingest_record(
                        str(repo_id),
                        {"oai_url": endpoint, "error": type(exc).__name__},
                    )
                    continue
                now = datetime.now(UTC)
                record = oai_venue(identify, endpoint=endpoint, fetched_at=now)
                payload = {
                    "oai_url": endpoint,
                    "identify": identify.model_dump(mode="json", exclude_none=True),
                    "venue": record.model_dump(mode="json"),
                }
                await ingest.ingest_record(str(repo_id), payload)
                stats["identified"] += 1
                repo_name = getattr(record.facts, "name", None)
                if not current_name and repo_name:
                    await session.execute(
                        update(JiscRepository)
                        .where(JiscRepository.id == repo_id, JiscRepository.name.is_(None))
                        .values(name=repo_name)
                    )
                    stats["names_filled"] += 1
            await ingest.commit()
        return stats

    return await run_harvest(
        SOURCE,
        ENTITY_TYPE,
        "jisc_repositories",
        {"limit": limit, "ttl_days": ttl_days},
        body,
        session,
    )
