"""FundRef -> ROR funder map -> funder_ror_map + canonical ror backfill.

Usage: uv run python jobs/harvest_funder_ror_map.py [--dump PATH]

Without --dump the job refreshes the stored Zenodo ROR dump first
(skipping releases it already stored, like jobs/harvest_ror.py --dump-latest)
and builds the map from the newest landed copy. With --dump PATH it builds
from that file and makes no dump download. Either way it indexes the FundRef
external ids into funder_ror_map, backfills the NULL ror columns of
jisc_funders / openalex_funders, and rebuilds funder_links through ROR.
"""

import argparse
import asyncio
import json
from pathlib import Path

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.funder_ror_map import build_funder_ror_map, refresh_funder_ror_map
from journal_browser.logging_setup import configure_logging


async def main(dump: Path | None) -> None:
    configure_logging()
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        stats = (
            await build_funder_ror_map(session, dump)
            if dump is not None
            else await refresh_funder_ror_map(session)
        )
        await session.commit()
    await engine.dispose()
    print(json.dumps(stats, default=str))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dump", type=Path, help="build from this ROR dump file (zip or JSON)")
    opts = parser.parse_args()
    asyncio.run(main(opts.dump))
