"""OpenAIRE person records by ORCID, per institution or all hosted ones.

Fetches the Graph person for every stored author ORCID through
persons.batch_get_by_orcid, stores the payload verbatim (source_records,
source 'openaire', entity 'person') and derives the openaire_persons
rows the author page reads. Weekly via source_wave.sh; also staged in
bootstrap for fresh installs.

uv run python jobs/harvest_openaire_persons.py [--institution rug]
"""

import asyncio
import json

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.common import resolve_institution
from journal_browser.harvest.openaire_persons import harvest_openaire_persons
from journal_browser.queries import get_active_institutions


async def main(code: str | None = None) -> None:
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        if code:
            institutions = [await resolve_institution(session, code)]
        else:
            institutions = await get_active_institutions(session)
        stats = {}
        for institution in institutions:
            stats[institution.code or str(institution.id)] = await harvest_openaire_persons(
                session, institution
            )
    await engine.dispose()
    print(json.dumps(stats))


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--institution", default=None, help="institution code (default: all)")
    args = parser.parse_args()
    asyncio.run(main(args.institution))
