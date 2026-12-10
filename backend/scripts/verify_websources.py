"""Live check for the websources modules: fetch a small sample, parse it,
and report field fill rates and counts next to the reference counts from
the last good run. Read-only: nothing is written to the database or the
landing store.

Usage (from backend/):

    uv run python scripts/verify_websources.py --source openaccessnl --limit 5
    uv run python scripts/verify_websources.py --source oaforward --limit 5
    uv run python scripts/verify_websources.py --source peopleutwente --limit 5

Run it after a suspected site break and at the end of the weekly source
wave, as a report. Exit status 1 when the module raises a websources
error on the sample (SourceChangedError, AccessBlockedError).
"""

import argparse
import asyncio
from datetime import UTC, datetime

import httpx
from bibliofabric.exceptions import APIError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.common import _download_client, parse_csv_rows
from journal_browser.models import HarvestRun
from websources.core import Fetcher, RawPayload, ResourceRef, WebsourceError
from websources.oaforward import (
    INDEX_URL,
    OaForwardClient,
    parse_agreement_page,
    parse_registry,
)
from websources.openaccessnl import OpenAccessNlClient, Snapshot
from websources.peopleutwente import fetch_profile, rpc_search

# Per-source report config: which snapshot counts to print, and which
# source value to look up the reference run's stats with.
_SOURCES = {
    "openaccessnl": {
        "db_source": "openaccess.nl",
        "db_entity_type": "deal",
        # snapshot count key -> reference-run stats key
        "count_keys": {
            "publishers": "publishers",
            "deals": "deals_parsed",
            "needs_curation": "needs_curation",
            "failures": "parse_failures",
        },
        "deal_fields": (
            "summary",
            "conditions_text",
            "workflow_text",
            "article_types_text",
            "cap_text",
            "cap_numbers",
            "contract_url",
        ),
    },
    "oaforward": {
        "db_source": "oaforward",
        "db_entity_type": "deal",
        "count_keys": {"agreements": "agreements", "with_terms": "with_terms"},
    },
    "peopleutwente": {
        "db_source": "people-utwente",
        "db_entity_type": "persons",
        "count_keys": {"searched": "searched", "matched": "matched"},
    },
}


def _sample_fetcher(http) -> Fetcher:
    """Fetch without landing: the check writes nothing anywhere."""

    async def fetch(ref: ResourceRef) -> RawPayload:
        try:
            response = await http.request("GET", ref.url, retry=True)
        except APIError as exc:
            if exc.response is None:
                raise
            response = exc.response
        return RawPayload(
            ref=ref,
            body=response.content,
            status=response.status_code,
            content_type=response.headers.get("content-type"),
            etag=response.headers.get("etag"),
            last_modified=response.headers.get("last-modified"),
            fetched_at=datetime.now(UTC),
            cf_mitigated=response.headers.get("cf-mitigated", "").lower() == "challenge",
        )

    return fetch


def _fill_rate(values: list) -> str:
    if not values:
        return "n/a"
    known = sum(v is not None for v in values)
    return f"{known}/{len(values)} ({known / len(values):.0%})"


async def _reference_stats(db_source: str, db_entity_type: str) -> dict | None:
    """Stats of the last completed run, read-only; None when the database
    is unreachable or empty (the live report is still printed)."""
    try:
        engine = create_async_engine(get_settings().database_url)
        maker = async_sessionmaker(engine, expire_on_commit=False)
        async with maker() as session:
            run = await session.scalar(
                select(HarvestRun)
                .where(
                    HarvestRun.source == db_source,
                    HarvestRun.entity_type == db_entity_type,
                    HarvestRun.status == "completed",
                    HarvestRun.stats["limit"].astext.is_(None),
                )
                .order_by(HarvestRun.finished_at.desc(), HarvestRun.id.desc())
                .limit(1)
            )
        await engine.dispose()
        return run.stats if run is not None else None
    except Exception as exc:
        print(f"reference: unavailable ({type(exc).__name__}: {exc})")
        return None


async def _print_reference(spec: dict) -> None:
    reference = await _reference_stats(spec["db_source"], spec["db_entity_type"])
    if reference is None:
        return
    print(f"reference (last completed {spec['db_source']}/{spec['db_entity_type']} run):")
    for sample_key, stats_key in spec["count_keys"].items():
        value = reference.get(stats_key)
        print(f"  {sample_key}: {value if value is not None else 'n/a in reference stats'}")


async def verify_openaccessnl(limit: int, spec: dict) -> int:
    async with (
        _download_client(retries=2, timeout=60.0) as http,
        OpenAccessNlClient(fetch=_sample_fetcher(http)) as client,
    ):
        snapshot: Snapshot = await client.collect(limit=limit)

    needs_curation = sum(bool(deal.curation_reasons) for deal in snapshot.deals)
    counts = {
        "publishers": len(snapshot.publishers),
        "deals": len(snapshot.deals),
        "needs_curation": needs_curation,
        "failures": len(snapshot.failures),
    }
    print(
        f"sample: {counts['publishers']} publishers, {counts['deals']} deals "
        f"({counts['needs_curation']} need curation, {counts['failures']} failures)"
    )
    print("deal field fill rates:")
    for field in spec["deal_fields"]:
        values = [getattr(deal, field) for deal in snapshot.deals]
        print(f"  {field}: {_fill_rate(values)}")
    listing_counts = [deal.per_year_oa_counts or {} for deal in snapshot.deals]
    per_year_total = sum(len(counts_) for counts_ in listing_counts)
    print(f"  per-year OA counts: {per_year_total} year rows over {len(snapshot.deals)} deals")
    for failure in snapshot.failures:
        print(f"  failure: {failure['source_pk']}: {failure['reason']}")

    await _print_reference(spec)
    return 0


async def verify_oaforward(limit: int, spec: dict) -> int:
    """Parse the registry, then fetch and parse the first `limit` agreement
    pages that have a page link. The reference counts cover only the
    agreements of hosted institutions, so compare fill rates, not totals."""
    async with _download_client(retries=2, timeout=60.0) as http:
        index = await http.request("GET", INDEX_URL, retry=True)
        agreements = parse_registry(parse_csv_rows(index.content))
        sample = [a for a in agreements if a["page_url"]][:limit]
        pages = []
        async with OaForwardClient(fetch=_sample_fetcher(http)) as client:
            for agreement in sample:
                fetched = await client.fetch_agreement(agreement["esac_id"], agreement["page_url"])
                pages.append((fetched.kind, parse_agreement_page(fetched.html)))

    print(f"registry: {len(agreements)} agreements; sample: {len(pages)} agreement pages")
    routes = sorted({kind for kind, _ in pages})
    print(f"  routes used: {', '.join(routes) or 'none'}")
    for field in ("conditions_text", "article_types_text"):
        print(f"  {field}: {_fill_rate([page[field] for _, page in pages])}")

    await _print_reference(spec)
    return 0


async def verify_peopleutwente(limit: int, spec: dict) -> int:
    """Sample a small directory search and profile parse (read-only)."""
    queries = ("Jong", "Vries", "Bakker")
    tiles = []
    profiles = []
    async with httpx.AsyncClient(timeout=30) as client:
        for query in queries:
            if len(tiles) >= limit:
                break
            tiles.extend(await rpc_search(client, query))
        sample = tiles[:limit]
        for tile in sample:
            profile = await fetch_profile(client, tile)
            if profile is not None:
                profiles.append(profile)

    print(f"sample: {len(sample)} tiles fetched -> {len(profiles)} profiles parsed")
    if profiles:
        print(f"  portal_person_url: {_fill_rate([p.portal_person_url for p in profiles])}")
        print(f"  orgs (non-empty): {_fill_rate([p.orgs or None for p in profiles])}")

    await _print_reference(spec)
    return 0


_VERIFIERS = {
    "openaccessnl": verify_openaccessnl,
    "oaforward": verify_oaforward,
    "peopleutwente": verify_peopleutwente,
}


async def main_async(source: str, limit: int) -> int:
    try:
        return await _VERIFIERS[source](limit, _SOURCES[source])
    except WebsourceError as exc:
        print(f"FAIL: {type(exc).__name__}: {exc}")
        return 1


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--source", choices=sorted(_SOURCES), required=True)
    parser.add_argument("--limit", type=int, default=5, help="pages to sample")
    args = parser.parse_args()
    raise SystemExit(asyncio.run(main_async(args.source, args.limit)))


if __name__ == "__main__":
    main()
