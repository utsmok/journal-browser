"""Tag journal scope with GLiClass zero-shot labels (RESEARCH_FOLLOWUPS 7).

Needs the optional `scope-tags` dependency group (torch + gliclass;
`uv sync --group scope-tags`) and a host that can download or already
cached the checkpoint. Run it from that host against the live database
over an SSH tunnel, for example from the workstation:

    uv run python jobs/tag_journal_scope.py --device cuda \
        --database-url postgresql+asyncpg://journal:<pw>@localhost:5432/journalbrowser

The full sweep (~178k journals) took 20.7 s per 1k on the workstation's
RTX 4060 Ti (batch 16) and 247.8 s per 1k on CPU (16 threads, batch 8),
so plan for roughly an hour on GPU and half a day on CPU. Idempotent:
each run rewrites journal_scope_tags from the current scores and drops
labels that no longer ship (harvest/journal_scope_tags.py SCOPE_LABELS).
"""

import argparse
import asyncio
import json

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.journal_scope_tags import tag_journals


async def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--database-url",
        default=None,
        help="postgresql+asyncpg://... URL; defaults to the JB_DATABASE_URL setting",
    )
    ap.add_argument("--device", default="cpu", help="cuda / cuda:0 / cpu")
    ap.add_argument("--batch-size", type=int, default=16)
    ap.add_argument("--threads", type=int, default=None, help="torch CPU thread count")
    ap.add_argument("--limit", type=int, default=None, help="tag only the first N journals")
    args = ap.parse_args()

    url = args.database_url or get_settings().database_url
    engine = create_async_engine(url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        stats = await tag_journals(
            session,
            device=args.device,
            batch_size=args.batch_size,
            threads=args.threads,
            limit=args.limit,
        )
        await session.commit()
    await engine.dispose()
    print(json.dumps(stats, default=str))


if __name__ == "__main__":
    asyncio.run(main())
