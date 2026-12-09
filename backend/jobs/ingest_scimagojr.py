"""Scimagojr yearly export ingest (files must exist in the landing store).

Missing exports are materialized from the tracked seeds in backend/data/
(scimagojr.com sits behind Cloudflare, so the CSVs cannot be downloaded).

Usage: uv run python jobs/ingest_scimagojr.py [year ...]
        [--follow [--upto SEQ]] [--allow-drop]
Default: the three most recent years with a seed or landing export, matched
against every journal. --follow matches only the journals stamped since the
last run, up to journals.ingest_seq SEQ (harvest/follow.py); the bootstrap
runs it beside the journals sweep. --allow-drop accepts a run whose
per-year row counts fell more than 30 percent below the last full run (the
drop guard).
"""

import argparse
import asyncio
import gzip
import json
import logging
from pathlib import Path

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.scimagojr import SOURCE, ingest_exports

SEED_DIR = Path(__file__).resolve().parent.parent / "data" / "scimagojr"


def materialize_seed(year: int, landing: Path) -> bool:
    """Expand a tracked seed export into the landing store on first use."""
    target = landing / SOURCE / f"export_{year}.csv"
    if target.exists():
        return True
    seed = SEED_DIR / f"export_{year}.csv.gz"
    if not seed.exists():
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(gzip.decompress(seed.read_bytes()))
    return True


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("years", nargs="*", type=int, help="export years (default: 3 newest)")
    parser.add_argument("--follow", action="store_true", help="match only newly stamped journals")
    parser.add_argument("--upto", type=int, default=None, help="journals.ingest_seq cap")
    parser.add_argument(
        "--allow-drop",
        action="store_true",
        help="accept a >30%% row-count drop against the last full run",
    )
    args = parser.parse_args()
    # Default to the three most recent exports we actually have; seeds
    # ship with the repo (scimagojr.com is Cloudflare-hard to download).
    landing = Path(get_settings().landing_dir)
    years = args.years
    if not years:
        have = {int(p.name[7:11]) for p in SEED_DIR.glob("export_*.csv.gz")}
        have |= {int(p.name[7:11]) for p in (landing / SOURCE).glob("export_*.csv")}
        years = sorted(have, reverse=True)[:3]
        if not years:
            print(json.dumps({"skipped": "no scimagojr exports available"}))
            return
    for year in years:
        materialize_seed(year, landing)
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        result = await ingest_exports(
            session,
            years,
            landing,
            follow=args.follow,
            upto=args.upto,
            allow_drop=args.allow_drop,
        )
    await engine.dispose()
    print(json.dumps(result, default=str))


if __name__ == "__main__":
    asyncio.run(main())
