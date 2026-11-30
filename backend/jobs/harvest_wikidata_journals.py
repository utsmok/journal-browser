"""Fill NULL homepage_url and language from Wikidata journal items.

Usage: uv run python jobs/harvest_wikidata_journals.py [--limit N]

Batched SPARQL by ISSN (P236) over query.wikidata.org, free, paced by the
bibliofabric client. Writes only into empty columns and stamps the
per-column provenance, so it can never overwrite OpenAlex or DOAJ values.
Journals Wikidata does not know stay in the pool; the per-run cap bounds
every run. Rerun freely.
"""

import asyncio
import json

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.wikidata_journals import DEFAULT_LIMIT, harvest_wikidata_journals


async def main(limit: int) -> None:
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        stats = await harvest_wikidata_journals(session, limit=limit)
        await session.commit()
    await engine.dispose()
    print(json.dumps(stats))


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT)
    asyncio.run(main(parser.parse_args().limit))
