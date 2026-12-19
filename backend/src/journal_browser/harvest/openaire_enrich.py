"""Per-DOI OpenAIRE enrichment: Graph batch_get_by_doi -> openaire_enriched.

Works whose DOI never confirmed an openaire work_identity (the org sweep
only stores products it can attribute) still have Graph answers. For
every such DOI whose enrichment row is missing or older than the TTL,
one batched filter=pids.value query fetches the products; the verbatim
payload lands in source_records (entity 'work', deduped against the org
sweep's rows) and the works view's abstract and license land in
openaire_enriched, keyed by bare lowercase DOI. Unmatched DOIs store a
miss sentinel (source_pk NULL) so they rest for ttl_days and upgrade
cleanly if OpenAIRE later indexes them. Idempotent: fresh DOIs skip,
each batch stamps when it commits.
"""

import logging
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from bibliofabric.openaire import OpenAireClient
from sqlalchemy import Integer, bindparam, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..harvest.openaire import product_payload
from ..harvest.openaire_facts import facts_from_payload
from ..ingest import IngestSession
from ..models import OpenaireEnriched

logger = logging.getLogger(__name__)

#: DOIs per Graph query (the route takes an OR list; the client chunks
#: further by its MAX_OR_VALUES)
BATCH_SIZE = 200

#: DOIs of the works population without a confirmed openaire identity
#: and without a fresh enrichment row.
_ELIGIBLE_SQL = text(
    """
    SELECT DISTINCT w.doi_normalized
    FROM works w
    WHERE w.institution_id = :iid
      AND w.doi_normalized IS NOT NULL
      AND w.retired_at IS NULL
      AND NOT EXISTS (
          SELECT 1 FROM work_identity i
          WHERE i.institution_id = w.institution_id
            AND i.work_id = w.pure_uuid
            AND i.source = 'openaire' AND i.status = 'confirmed'
      )
      AND NOT EXISTS (
          SELECT 1 FROM openaire_enriched e
          WHERE e.doi = w.doi_normalized
            AND e.fetched_at >= :cutoff
      )
    ORDER BY 1
    LIMIT :max_dois
    """
).bindparams(bindparam("max_dois", type_=Integer))


async def _upsert(session: AsyncSession, rows: list[dict[str, Any]]) -> int:
    if not rows:
        return 0
    stmt = pg_insert(cast("Any", OpenaireEnriched.__table__)).values(rows)
    await session.execute(
        stmt.on_conflict_do_update(
            index_elements=["doi"],
            set_={
                "source_pk": stmt.excluded.source_pk,
                "abstract": stmt.excluded.abstract,
                "license": stmt.excluded.license,
                "fetched_at": text("now()"),
            },
        )
    )
    return len(rows)


async def harvest_openaire_enrich(
    session: AsyncSession, institution, *, ttl_days: int = 90, limit: int | None = None
) -> dict[str, Any]:
    """Upsert openaire_enriched for unconfirmed-identity DOI'd works whose
    rows are stale or missing. Idempotent; stats name the sweep's shape."""
    stats: dict[str, Any] = {
        "dois_eligible": 0,
        "dois_attempted": 0,
        "abstracts": 0,
        "rows_upserted": 0,
        "missing": 0,
    }

    cutoff = datetime.now(UTC) - timedelta(days=max(ttl_days, 0))
    dois = list(
        (
            await session.execute(
                _ELIGIBLE_SQL, {"cutoff": cutoff, "max_dois": limit, "iid": institution.id}
            )
        ).scalars()
    )
    stats["dois_eligible"] = len(dois)

    ingest = IngestSession(session)
    await ingest.start_run(
        "openaire", "work", "openaire_enrich", {"via": "batch-get-doi"}, institution.id
    )
    if not dois:
        logger.info("openaire_enrich: every eligible DOI was refreshed within %d days", ttl_days)
        await ingest.finish_run("completed", dict(stats))
        await session.commit()
        return stats

    async with OpenAireClient(mailto=get_settings().contact_email) as client:
        for batch_no, at in enumerate(range(0, len(dois), BATCH_SIZE), start=1):
            batch = dois[at : at + BATCH_SIZE]
            products = await client.research_products.batch_get_by_doi(batch)
            rows: list[dict[str, Any]] = []
            for doi in batch:
                product = products.get(doi)
                if product is None:
                    stats["missing"] += 1
                    rows.append(
                        {
                            "doi": doi,
                            "source_pk": None,
                            "abstract": None,
                            "license": None,
                        }
                    )
                    continue
                payload = product_payload(product)
                await ingest.ingest_record(product.id, payload)
                facts = facts_from_payload(payload)
                if facts["abstract"]:
                    stats["abstracts"] += 1
                rows.append(
                    {
                        "doi": doi,
                        "source_pk": product.id,
                        "abstract": facts["abstract"],
                        "license": facts["license"],
                    }
                )
            try:
                stats["rows_upserted"] += await _upsert(session, rows)
                await ingest.commit()
            except Exception as exc:
                raise RuntimeError(f"upsert: openaire enrich batch {batch_no}: {exc}") from exc
            stats["dois_attempted"] += len(batch)
            if batch_no % 20 == 0:
                logger.info("openaire_enrich: batch %d: %s", batch_no, stats)

    logger.info("openaire_enrich: %s", stats)
    final = await ingest.finish_run("completed", dict(stats))
    await session.commit()
    return final
