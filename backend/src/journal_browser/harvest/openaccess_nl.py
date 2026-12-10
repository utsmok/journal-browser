"""openaccess.nl harvester: overview page -> publisher pages -> deal pages.

Drupal site without a JSON API. The crawl and the parsing live in
``websources.openaccessnl``; this module owns the storage side: it injects
the landing-store fetcher (every page is saved before it is parsed,
docs/plans/web-sources-apis.md section 3.4), records deal pages as
source_records, and upserts publishers and deals. JCT linking is
deliberately NOT done here (reconcile job owns that).

Error policy (websources module contract): a fetch/parse failure on the
overview or a publisher page fails the run; one deal page failing is
recorded as a parse failure and the others continue.
"""

import logging
from datetime import UTC, datetime
from typing import Any

from bibliofabric.exceptions import APIError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from websources.core import Fetcher, RawPayload, ResourceRef
from websources.openaccessnl import OVERVIEW_URL, OpenAccessNlClient, Snapshot
from websources.openaccessnl import Deal as CrawledDeal

from ..ingest import IngestSession, apply_overrides, store_raw_file
from ..models import Deal, Publisher
from .common import check_drop_guard, download_to_landing, run_harvest
from .deal_publishers import is_list_reason

logger = logging.getLogger(__name__)

# Deal fields this source rewrites on every scrape; ManualOverride rows
# (admin edits via /admin/deals) win over the scraped value. The curation
# columns are NOT here: needs_curation is harvest-owned, and the admin's
# dismissal is remembered in deals.curation_resolved_reason (reason-aware
# suppression in _upsert_deal) instead of a blanket False override.
_DEAL_FIELDS = [
    "status",
    "start_year",
    "end_year",
    "cap_text",
    "cap_numbers",
    "summary",
]

SOURCE = "openaccess.nl"
# Count keys the drop guard compares with the last full run (web-sources
# plan 4.3): pages built for people can silently state fewer rows while
# still parsing.
DROP_GUARD_KEYS = ("publishers", "deals_parsed")


def _landing_fetcher(ingest: IngestSession, session: AsyncSession) -> Fetcher:
    """Adapt ``download_to_landing`` to the websources Fetcher protocol:
    save the bytes, record the file, commit, and hand the client a
    RawPayload. Status errors carrying an HTTP response (403, 404, ...)
    are translated into RawPayload so the websources client decides
    between AccessBlockedError and SourceChangedError."""

    async def land(ref: ResourceRef) -> RawPayload:
        try:
            data, _ = await download_to_landing(
                session, ingest, SOURCE, ref.kind, ref.url, ".html", source_pk=ref.key
            )
            await ingest.commit()
            return RawPayload(
                ref=ref,
                body=data,
                status=200,
                content_type="text/html",
                etag=None,
                last_modified=None,
                fetched_at=datetime.now(UTC),
            )
        except APIError as exc:
            if exc.response is None:
                raise
            body = exc.response.content
            if body:
                await store_raw_file(
                    session,
                    SOURCE,
                    ref.kind,
                    ref.url,
                    body,
                    ".html",
                    source_pk=ref.key,
                    harvest_run_id=ingest.run_id,
                )
                await ingest.commit()
            return RawPayload(
                ref=ref,
                body=body,
                status=exc.response.status_code,
                content_type=exc.response.headers.get("content-type"),
                etag=exc.response.headers.get("etag"),
                last_modified=exc.response.headers.get("last-modified"),
                fetched_at=datetime.now(UTC),
                cf_mitigated=exc.response.headers.get("cf-mitigated", "").lower() == "challenge",
            )

    return land


def _listing_payload(deal: CrawledDeal) -> dict[str, Any]:
    """The listing facts of a publisher page, in the stored vocabulary."""
    return {
        "duration_text": deal.duration_text,
        "start_year": deal.start_year,
        "end_year": deal.end_year,
        "per_year_oa_counts": deal.per_year_oa_counts,
        "status": deal.status,
    }


def _page_payload(deal: CrawledDeal) -> dict[str, Any]:
    """The deal page payload, in the stored vocabulary. The keys are the
    source_records payload keys; changing them changes every record's
    content hash, so treat them as frozen."""
    return {
        "url": deal.url,
        "summary": deal.summary,
        "conditions_text": deal.conditions_text,
        "workflow_text": deal.workflow_text,
        "article_types_text": deal.article_types_text,
        "cap_text": deal.cap_text,
        "cap_numbers": deal.cap_numbers,
        "contract_url": deal.contract_url,
        "openaccess_nl_url": deal.openaccess_nl_url,
        "curation_reasons": deal.curation_reasons,
    }


async def _upsert_publisher(session: AsyncSession, slug: str, name: str) -> Publisher:
    pub = await session.scalar(select(Publisher).where(Publisher.openaccess_nl_slug == slug))
    if pub is None:
        pub = await session.scalar(select(Publisher).where(Publisher.name == name))
        if pub is None:
            pub = Publisher(name=name, openaccess_nl_slug=slug)
            session.add(pub)
        else:
            pub.openaccess_nl_slug = slug
        await session.flush()
    return pub


async def _upsert_deal(
    session: AsyncSession, publisher_id: int, item: dict[str, Any], page: dict[str, Any]
) -> bool:
    """Upsert by page URL first, then by natural key (publisher, duration).
    Returns needs_curation after suppression (False when the admin already
    dismissed exactly this reason).

    The URL is the global page identity: a canonical agreement may sit on a
    differently named publisher row (JCT placeholder code vs the
    openaccess.nl display name), and a duration-keyed lookup alone would
    fork a duplicate. A row the owner curated keeps its local period window
    when the page describes a wider programme (live case: the ACM deal is
    2026-2028 for Twente within the national 2021-2030 programme)."""
    deal = await session.scalar(
        select(Deal).where(Deal.openaccess_nl_url == page["openaccess_nl_url"])
    )
    if deal is None:
        deal = await session.scalar(
            select(Deal).where(
                Deal.publisher_id == publisher_id,
                Deal.duration_text == item["duration_text"],
            )
        )
    owner_curated = deal is not None and any(
        isinstance(entry, dict) and entry.get("source") == "owner_curation"
        for entry in (deal.provenance or [])
    )
    needs_curation = bool(page["curation_reasons"])
    reason = "; ".join(page["curation_reasons"]) or None
    # Reason-aware dismissal: the admin cleared this deal while the page
    # produced exactly this reason text. Keep it cleared until the source
    # produces a different (or additional) reason; also stop carrying the
    # marker once the page needs no curation at all.
    suppressed = bool(
        deal is not None
        and needs_curation
        and not deal.needs_curation
        and deal.curation_resolved_reason == reason
    )
    if suppressed:
        needs_curation = False
        reason = None
    # Refresh the openaccess.nl provenance entries; entries from other
    # sources (jct merges, owner curation docs) are history and stay.
    values = {
        "status": item["status"],
        "duration_text": item["duration_text"],
        "start_year": item["start_year"],
        "end_year": item["end_year"],
        "summary": page["summary"],
        "conditions_text": page["conditions_text"],
        "workflow_text": page["workflow_text"],
        "article_types_text": page["article_types_text"],
        "cap_text": page["cap_text"],
        "cap_numbers": page["cap_numbers"],
        "contract_url": page["contract_url"],
        "openaccess_nl_url": page["openaccess_nl_url"],
        "per_year_oa_counts": item["per_year_oa_counts"],
        "provenance": [
            *[
                entry
                for entry in ((deal.provenance or []) if deal is not None else [])
                if not (isinstance(entry, dict) and entry.get("source") == SOURCE)
            ],
            {
                "source": SOURCE,
                "url": page["url"],
                "fetched_at": datetime.now(UTC).isoformat(),
            },
        ],
        "needs_curation": needs_curation,
        "needs_curation_reason": reason,
    }
    if owner_curated:
        # Owner-pinned local window; the page's programme period must not
        # overwrite it (the old openaccess.nl entries are pruned above, the
        # owner_curation pointer stays and keeps re-asserting the pin).
        for field in ("duration_text", "start_year", "end_year"):
            del values[field]
    if not suppressed and not (deal is not None and is_list_reason(deal.curation_resolved_reason)):
        # Re-flagging voids any stale dismissal; a clean page retires it.
        # The exception is a dismissed journal-list flag (JCT ingest or
        # reconcile): that reason is not this page's, so the page leaves
        # the dismissal and reconcile retires it.
        values["curation_resolved_reason"] = None
    if deal is None:
        deal = Deal(publisher_id=publisher_id, **values)
        session.add(deal)
        await session.flush()  # id needed for the override row_key
    else:
        for key, value in values.items():
            setattr(deal, key, value)
    await apply_overrides(session, "deals", str(deal.id), deal, _DEAL_FIELDS)
    return needs_curation


def _harvest_body(session: AsyncSession, limit: int | None, allow_drop: bool):
    async def body(ingest: IngestSession) -> dict[str, Any]:
        stats = {"publishers": 0, "deals_parsed": 0, "needs_curation": 0}

        async with OpenAccessNlClient(fetch=_landing_fetcher(ingest, session)) as client:
            snapshot: Snapshot = await client.collect(limit=limit)
        stats["publishers"] = len(snapshot.publishers)
        if limit is None:
            await check_drop_guard(
                session,
                ingest,
                source=SOURCE,
                entity_type="deal",
                institution_id=None,
                keys=DROP_GUARD_KEYS,
                stats={"publishers": len(snapshot.publishers), "deals_parsed": len(snapshot.deals)},
                allow_drop=allow_drop,
            )
        for failure in snapshot.failures:
            await ingest.record_parse_failure(failure)

        # Publishers first, then their deals, so deal rows can name a
        # publisher row even when the crawl interleaved the pages.
        publishers: dict[str, Publisher] = {}
        for pub in snapshot.publishers:
            try:
                publishers[pub.slug] = await _upsert_publisher(session, pub.slug, pub.name)
            except Exception as exc:
                await ingest.record_parse_failure(
                    {"source_pk": pub.slug, "reason": f"publisher upsert: {exc}"}
                )
        for deal in snapshot.deals:
            publisher = publishers.get(deal.publisher_slug)
            if publisher is None:
                continue  # its publisher row failed above; the failure is recorded
            try:
                item = _listing_payload(deal)
                page = _page_payload(deal)
                await ingest.ingest_record(
                    deal.source_pk, {**page, "publisher_slug": deal.publisher_slug}
                )
                if await _upsert_deal(session, publisher.id, item, page):
                    stats["needs_curation"] += 1
                stats["deals_parsed"] += 1
            except Exception as exc:
                await ingest.record_parse_failure(
                    {"source_pk": deal.source_pk, "reason": f"deal page: {exc}"}
                )
        await ingest.commit()
        return stats

    return body


async def harvest(
    session: AsyncSession, limit: int | None = None, allow_drop: bool = False
) -> dict[str, Any]:
    """Run the full openaccess.nl scrape.

    ``allow_drop`` accepts a run whose publisher or deal counts fell more
    than 30 percent below the last full run (the drop guard, run_harvest;
    web-sources plan 4.3)."""
    return await run_harvest(
        SOURCE,
        "deal",
        "all",
        {"url": OVERVIEW_URL, "limit": limit},
        _harvest_body(session, limit, allow_drop),
        session,
        drop_guard_keys=list(DROP_GUARD_KEYS),
        allow_drop=allow_drop,
    )
