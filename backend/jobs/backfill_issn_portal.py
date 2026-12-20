"""Idempotent, resumable ISSN Portal corpus backfill / incremental harvester (JB-12).

One-shot full backfill (launch AFTER ojb-links-backfill completes):
    uv run python jobs/backfill_issn_portal.py --only-unseen

Incremental on-demand harvest for newly added ISSNs:
    uv run python jobs/backfill_issn_portal.py --only-unseen --limit 500
"""

import argparse
import asyncio
import json

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.issn_portal import (
    PORTAL_ANSWER_TTL_DAYS,
    harvest_issn_portal_corpus,
)


async def main(limit: int | None, ttl_days: int, only_unseen: bool) -> None:
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        stats = await harvest_issn_portal_corpus(
            session,
            limit=limit,
            ttl_days=ttl_days,
            only_unseen=only_unseen,
        )
    await engine.dispose()
    print(json.dumps(stats))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=None, help="max ISSNs to query (None = all)")
    parser.add_argument(
        "--ttl-days",
        type=int,
        default=PORTAL_ANSWER_TTL_DAYS,
        help="rest window in days for stored Portal answers",
    )
    parser.add_argument(
        "--only-unseen",
        action="store_true",
        help="only probe ISSNs with no stored issn_portal record yet",
    )
    args = parser.parse_args()
    asyncio.run(main(args.limit, args.ttl_days, args.only_unseen))
