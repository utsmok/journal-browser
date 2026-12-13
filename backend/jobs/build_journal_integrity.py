"""Build the per-journal integrity signals.

Usage: uv run python jobs/build_journal_integrity.py [--issn-l ISSN-L ...]

Recomputes journal_integrity: retraction rate per 10,000 works with a
per-year trend (work_retractions over openalex_works, same-store
denominator), the hyperprolific-author share (stored OpenAlex author
profiles), and the matches against the loaded watchlists
(hijacked_journal_entries, doaj_withdrawals). No API calls. Rerun
freely: every run overwrites the table's signals.
"""

import asyncio
import json
import logging

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.journal_integrity import build_integrity

logger = logging.getLogger(__name__)


async def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--issn-l", nargs="+", default=None, help="build only these ISSN-Ls")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    try:
        # build_integrity records its own harvest run and commits internally;
        # it writes only journal_integrity and takes no journals write lock.
        async with maker() as session:
            stats = await build_integrity(session, only=args.issn_l)
            await session.commit()
        print(json.dumps(stats, default=str))
    finally:
        await engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
