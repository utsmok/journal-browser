"""Probe AI-training and TDM policies for every publisher-platform host.

Usage: uv run python jobs/probe_ai_policies.py [--limit N] [--concurrency N]
                              [--max-age-days N] [--delay SECONDS]

One run derives the platform hosts from the journals' homepages (and
stamps publishers.platform_host), then probes the hosts whose last
probe is older than --max-age-days: robots.txt (agent groups, aipref
Content-Usage, RSL License), /.well-known/tdmrep.json, the homepage's
TDMRep headers/meta tags, and /ai.txt. Idempotent; the weekly wave
runs it without flags (16 workers, 1 s between hosts, 28-day freshness).
"""

import asyncio
import json
import sys

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.ai_policies import probe_ai_policies


def _args(argv: list[str]) -> dict:
    out = {}
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == "--limit":
            out["limit"] = int(argv[i + 1])
            i += 2
        elif arg == "--concurrency":
            out["concurrency"] = int(argv[i + 1])
            i += 2
        elif arg == "--max-age-days":
            out["max_age_days"] = int(argv[i + 1])
            i += 2
        elif arg == "--delay":
            out["host_delay"] = float(argv[i + 1])
            i += 2
        else:
            raise SystemExit(f"unknown argument {arg!r} (usage in module docstring)")
    return out


async def main() -> None:
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        stats = await probe_ai_policies(session, **_args(sys.argv[1:]))
        await session.commit()
    await engine.dispose()
    print(json.dumps(stats, default=str))


if __name__ == "__main__":
    asyncio.run(main())
