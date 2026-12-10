"""Harvest OpenAIRE research products for UT via bibliofabric.openaire (phase 9).

Full sweep of the Graph's research products linked to the home institution
(affiliations.organization_id filter), stored verbatim in source_records; DOI matches
against works become confirmed work_identity rows.
"""

import logging
from typing import Any

from bibliofabric import ValidationError
from bibliofabric.openaire import OpenAireClient, ResearchProduct, ResearchProductsFilters
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..ingest import IngestSession
from ..models import WORK_IDENTITY_UQ, Work, WorkIdentity
from .common import record_validation_failures, run_harvest

logger = logging.getLogger(__name__)

SOURCE = "openaire"
PAGE_SIZE = 100  # OpenAIRE Graph v3 pageSize maximum

#: Convenience properties stored top-level next to the wire fields. The
#: aireloom models serialized them through model_dump; the stored payload
#: shape (and the JSONB paths that read it, e.g. openaire_facts) keeps them.
_PRODUCT_PROPERTIES = (
    "doi",
    "all_dois",
    "is_open_access",
    "open_access_url",
    "citation_count",
    "publication_year",
    "journal_name",
    "author_names",
    "license",
)


def _org_id(institution) -> str | None:
    """OpenAIRE organization id for one institution's harvest.

    The OpenAIRE id is NOT derivable from the ROR — it is a lookup, not a
    transformation. Unset means the harvest is off for this institution
    (find yours at api.openaire.eu/graph/v3/organizations?pid=<ROR URL>).
    """
    return institution.openaire_org_id or None


def _settings() -> Any:
    return get_settings()


def _strip_nuls(payload: dict[str, Any]) -> dict[str, Any]:
    """Drop NUL characters that break Postgres TEXT (ut-metadata rule)."""
    import json

    text = json.dumps(payload, default=str).replace("\\u0000", "")
    return json.loads(text)


def product_payload(product: ResearchProduct) -> dict[str, Any]:
    """Stored payload for one research product: the wire (camelCase) fields
    plus the convenience properties, NUL-stripped."""
    payload = product.model_dump(mode="json", by_alias=True)
    for name in _PRODUCT_PROPERTIES:
        payload[name] = getattr(product, name)
    return _strip_nuls(payload)


def _extract_doi(product: Any) -> str | None:
    """Best-effort DOI from an OpenAIRE product's pids."""
    from ..harvest.pure import extract_doi

    pids = getattr(product, "pids", None)
    if isinstance(pids, list):
        for pid in pids:
            scheme = (getattr(pid, "scheme", None) or "").lower()
            value = getattr(pid, "value", None) or ""
            if scheme == "doi":
                doi = extract_doi(str(value))
                if doi:
                    return doi
    dois = getattr(product, "dois", None)
    if dois:
        for value in dois:
            doi = extract_doi(str(value))
            if doi:
                return doi
    return None


async def harvest_openaire_products(
    session: AsyncSession,
    institution,
    *,
    limit: int | None = None,
) -> dict[str, Any]:
    """Sweep OpenAIRE research products for one institution; store verbatim.

    DOI matches become confirmed work_identity rows (source='openaire').
    """
    org_id = _org_id(institution)
    if org_id is None:
        return {"skipped": f"institution {institution.code!r} has no openaire_org_id"}
    filter_set = f"affiliations.organization_id={org_id}"
    config = {"filter_set": filter_set, "page_size": PAGE_SIZE, "limit": limit}

    doi_to_work = dict(
        (
            await session.execute(
                select(Work.doi_normalized, Work.pure_uuid).where(
                    Work.institution_id == institution.id,
                    Work.doi_normalized.is_not(None),
                    Work.retired_at.is_(None),
                )
            )
        ).all()
    )

    async def body(ingest: IngestSession) -> dict[str, Any]:
        stats: dict[str, Any] = {"matched_doi": 0, "no_doi": 0}
        mailto = get_settings().contact_email or None
        async with OpenAireClient(mailto=mailto) as client:
            failures: list[ValidationError] = []
            async for item in client.research_products.iterate(
                filters=ResearchProductsFilters(organizations_id=org_id),
                page_size=PAGE_SIZE,
                on_error="skip",
                failures=failures,
            ):
                payload = product_payload(item)
                _kind, _ = await ingest.ingest_record(item.id, payload)
                doi = _extract_doi(item)
                if doi and (uuid := doi_to_work.get(doi)):
                    await confirm(
                        session,
                        institution_id=institution.id,
                        source_pk=item.id,
                        work_id=uuid,
                    )
                    stats["matched_doi"] += 1
                elif not doi:
                    stats["no_doi"] += 1
                if ingest.records_seen % 500 == 0:
                    await ingest.commit()
                if limit is not None and ingest.records_seen >= limit:
                    break
            await record_validation_failures(ingest, failures)
        await ingest.commit()
        return stats

    return await run_harvest(
        SOURCE, "work", filter_set, config, body, session, institution_id=institution.id
    )


async def confirm(
    session: AsyncSession, *, institution_id: int, source_pk: str, work_id: str
) -> None:
    stmt = (
        pg_insert(WorkIdentity)
        .values(
            institution_id=institution_id,
            source=SOURCE,
            source_pk=source_pk,
            work_id=work_id,
            matched_by="doi",
            confidence=1.0,
            status="confirmed",
        )
        .on_conflict_do_nothing(constraint=WORK_IDENTITY_UQ)
    )
    await session.execute(stmt)
