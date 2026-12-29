"""Audit the landing store: every raw_files row against its file on disk.

  uv run python jobs/audit_landing.py              # report; exit 0
  uv run python jobs/audit_landing.py --strict     # report; exit 1 when it found a bad row
  uv run python jobs/audit_landing.py --repair     # delete the bad files and their rows
  uv run python jobs/audit_landing.py --limit 100  # the first 100 rows by id

The job rehashes each landed file and judges it ``ok``, ``missing``,
``lfs_pointer`` (a Git LFS pointer stub where the file should be),
``size_mismatch`` or ``hash_mismatch``. It reads files and the database
and makes no network request. It prints one line per bad row and the
counts per verdict. The exit status is 0 whatever the run found, unless
``--strict`` is given: then 1 when the run found a bad row.

The weekly source wave runs the plain report as its ``landing-audit``
stage, so a bad row shows in the wave log and never fails the wave.
``--strict`` is for a run by hand.

With ``--repair`` it deletes every bad file and every raw_files row that
points at one. The next harvest of that source then fetches the file
again, because a harvest skips a file whose row exists. A pointer stub
comes back when the source still serves it, so repair the download and
not only the store.
"""

import argparse
import asyncio
import json

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.logging_setup import configure_logging
from journal_browser.services import landing_audit


async def main(*, repair: bool = False, limit: int | None = None, strict: bool = False) -> int:
    configure_logging()
    engine = create_async_engine(get_settings().database_url)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        stats = await landing_audit.audit(session, repair=repair, limit=limit)
        await session.commit()
    await engine.dispose()
    for entry in stats["bad"]:
        print(
            f"{entry['verdict']:14} {entry['source']}/{entry['entity_type']} "
            f"{entry['source_pk']} {entry['path']}"
        )
    print(
        json.dumps(
            {
                "mode": "repair" if repair else "report",
                "rows": stats["rows"],
                "bad": len(stats["bad"]),
                **stats["counts"],
            },
            indent=2,
        )
    )
    return int(strict and bool(stats["bad"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--repair", action="store_true", help="delete the bad files and their rows")
    parser.add_argument("--strict", action="store_true", help="exit 1 when the run found a bad row")
    parser.add_argument("--limit", type=int, default=None, help="judge the first N rows by id")
    args = parser.parse_args()
    raise SystemExit(asyncio.run(main(repair=args.repair, limit=args.limit, strict=args.strict)))
