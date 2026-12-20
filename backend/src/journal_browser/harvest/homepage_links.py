"""Link checks of journal homepages that sources disagree on.

The ISSN Portal, DOAJ, OpenAlex, Wikidata, and JUFO each name a homepage,
and fusion keeps the first by authority. An authority's homepage is often
an address the journal left years ago, so the kept value can be the broken
one and the dissent the working one. This module checks every homepage in a
homepage disagreement and gives fusion two link states:

- ``dead``: the host does not answer (DNS or connection failure), or the
  page answers 404 or 410;
- ``moved``: the redirects end on another site (``elsevier.com`` to
  ``sciencedirect.com``). A country variant of one site (``google.com`` to
  ``google.nl``) is not a move.

Anything else, including bot blocks (403, 429) and timeouts, gives no state:
the check cannot tell, so the authority order stands. ``fuse_journal`` ranks
a moved homepage after the working ones and a dead one last.

A failed connection is checked a second time at the end of the run, so a
short outage does not mark a homepage dead. When most checks of a run fail,
the run stops without writing: the network is down, not the homepages.
"""

import asyncio
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import httpx
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession

from ..homepage_links import CONNECT_ERROR, LinkState, link_state, site_of
from ..models import HomepageCheck
from .common import _polite_user_agent

CHECK_TTL_DAYS = 30
TIMEOUT_SECONDS = 20.0
CONCURRENCY = 32
PER_SITE = 2
#: Share of checks that may fail to connect before the run counts the
#: network, not the homepages, as down.
MAX_CONNECT_FAILURE_SHARE = 0.5
#: Rows per upsert statement (5 parameters a row, 65,535 per statement).
INSERT_CHUNK = 5_000


# Every homepage value of a homepage disagreement in the last fusion.
_DISPUTED_URLS = text(
    """
    SELECT DISTINCT v.value AS url
    FROM journals j,
         jsonb_array_elements(j.fused_provenance) p,
         jsonb_each_text(p->'values') v
    WHERE p->>'field' = 'homepage' AND p->>'conflict' <> 'none' AND v.value <> ''
    """
)

# Journals whose last fusion names one of :urls as a homepage; clearing
# fused_at makes the next incremental fusion pass fuse them again.
_REFUSE = text(
    """
    UPDATE journals j SET fused_at = NULL
    WHERE EXISTS (
        SELECT 1
        FROM jsonb_array_elements(j.fused_provenance) p,
             jsonb_each_text(p->'values') v
        WHERE p->>'field' = 'homepage' AND v.value = ANY(:urls)
    )
    """
)


async def _check(
    client: httpx.AsyncClient, url: str, gate: asyncio.Semaphore, site: asyncio.Semaphore
) -> dict[str, Any]:
    row: dict[str, Any] = {"url": url, "status": None, "final_url": None, "error": None}
    async with gate, site:
        try:
            target = url if "://" in url else f"http://{url}"
            async with client.stream("GET", target) as response:
                row["status"] = response.status_code
                row["final_url"] = str(response.url)
        except httpx.ConnectError:
            row["error"] = CONNECT_ERROR
        except (httpx.HTTPError, httpx.InvalidURL, ValueError) as exc:
            row["error"] = type(exc).__name__
    row["checked_at"] = datetime.now(UTC)
    return row


async def _check_all(urls: list[str]) -> list[dict[str, Any]]:
    gate = asyncio.Semaphore(CONCURRENCY)
    sites: dict[str, asyncio.Semaphore] = defaultdict(lambda: asyncio.Semaphore(PER_SITE))
    async with httpx.AsyncClient(
        headers={"User-Agent": _polite_user_agent()},
        follow_redirects=True,
        timeout=TIMEOUT_SECONDS,
        verify=False,  # a lapsed certificate still says where the journal lives
    ) as client:
        return await asyncio.gather(
            *(_check(client, url, gate, sites[site_of(url)]) for url in urls)
        )


async def check_homepages(
    session: AsyncSession, *, limit: int | None = None, ttl_days: int = CHECK_TTL_DAYS
) -> dict[str, int]:
    """Check the disputed homepages not checked within ``ttl_days``, store
    the results, and queue the journals whose link state changed for the
    next fusion pass."""
    disputed = {row.url for row in await session.execute(_DISPUTED_URLS)}
    cutoff = datetime.now(UTC) - timedelta(days=ttl_days)
    # The table holds only disputed homepages, so reading it whole is
    # cheaper than an IN list past asyncpg's 32,767-argument limit.
    previous = {
        row.url: row
        for row in (await session.execute(select(HomepageCheck))).scalars()
        if row.url in disputed
    }
    due = sorted(
        url for url in disputed if url not in previous or previous[url].checked_at < cutoff
    )
    if limit is not None:
        due = due[:limit]
    results = await _check_all(due)
    failed = [row["url"] for row in results if row["error"] == CONNECT_ERROR]
    if failed:
        retried = {row["url"]: row for row in await _check_all(failed)}
        results = [retried.get(row["url"], row) for row in results]
    connect_failures = sum(1 for row in results if row["error"] == CONNECT_ERROR)
    if results and connect_failures > MAX_CONNECT_FAILURE_SHARE * len(results):
        raise RuntimeError(
            f"{connect_failures} of {len(results)} homepage checks failed to connect; "
            "nothing written"
        )
    states = [link_state(r["url"], r["status"], r["final_url"], r["error"]) for r in results]
    changed = [
        row["url"]
        for row, state in zip(results, states, strict=True)
        if state != _previous_state(previous.get(row["url"]))
    ]
    for start in range(0, len(results), INSERT_CHUNK):
        stmt = insert(HomepageCheck).values(results[start : start + INSERT_CHUNK])
        await session.execute(
            stmt.on_conflict_do_update(
                index_elements=[HomepageCheck.url],
                set_={
                    name: stmt.excluded[name]
                    for name in ("status", "final_url", "error", "checked_at")
                },
            )
        )
    requeued = 0
    if changed:
        result = cast(CursorResult[Any], await session.execute(_REFUSE, {"urls": changed}))
        requeued = result.rowcount or 0
    return {
        "disputed": len(disputed),
        "checked": len(results),
        "dead": states.count(LinkState.DEAD),
        "moved": states.count(LinkState.MOVED),
        "state_changed": len(changed),
        "journals_requeued": requeued,
    }


def _previous_state(check: HomepageCheck | None) -> LinkState | None:
    if check is None:
        return None
    return link_state(check.url, check.status, check.final_url, check.error)
