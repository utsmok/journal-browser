"""Host-organisation publisher typing for untyped journals.

Usage: uv run python jobs/harvest_journal_host_types.py [--limit N]

Reads host_organization from the stored OpenAlex source payloads of
journals that neither Jisc nor the publisher registry can type, resolves
it through bibliofabric (OpenAlex publishers/institutions, ROR records,
one batched Wikidata P31 SPARQL query) and stamps journals.host_ror_id,
host_ror_types and host_wikidata_class.
"""

import argparse
import asyncio
import json

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.journal_host_types import harvest_journal_host_types


async def main(limit: int | None) -> None:
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        stats = await harvest_journal_host_types(session, limit=limit)
        await session.commit()
    await engine.dispose()
    print(json.dumps(stats))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=None, help="max journals to try")
    asyncio.run(main(parser.parse_args().limit))
