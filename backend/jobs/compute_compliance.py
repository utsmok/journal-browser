"""Rebuild funder_compliance_answers from local OPF, DOAJ, and deal data.

Usage (from backend/):
    uv run python jobs/compute_compliance.py [--all-funders] [--only-inst-works]
"""

import argparse
import asyncio

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.models import JiscFunder
from journal_browser.services.compliance import (
    PRIORITY_FUNDER_IDS,
    refresh_compliance_answers,
)


async def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--all-funders", action="store_true", help="Compute for all jisc_funders")
    parser.add_argument(
        "--only-inst-works",
        action="store_true",
        help="Restrict to journals with institution works_count > 0",
    )
    args = parser.parse_args(argv)
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with maker() as session:
            if args.all_funders:
                funder_ids = list((await session.execute(select(JiscFunder.id))).scalars())
            else:
                funder_ids = list(PRIORITY_FUNDER_IDS)
            stats = await refresh_compliance_answers(
                session,
                funder_ids=funder_ids,
                only_inst_works=args.only_inst_works,
            )
    finally:
        await engine.dispose()
    print(
        f"compute_compliance: institutions={stats['institutions']} "
        f"funders={stats['funders']} rows={stats['rows']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
