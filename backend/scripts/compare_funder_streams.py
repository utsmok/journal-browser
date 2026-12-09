"""Compare recorded OpenAIRE facet top-tens with the stored funding streams.

Usage (from backend/):
    uv run python scripts/compare_funder_streams.py dump.json

The dump maps funder short name to its facet counts, in the shape the
harvest reads from projects.facets("funding.level0.id"):
    {"NWO": {"nwo_________::NWO::Open Competitie": 151, ...}}

Read-only DB access: SELECTs openaire_funder_streams (with the funder
short names from openaire_funders) and compares, per funder, the stored
rows with the top ten of the dump. Counts may differ by upstream drift;
the rule under test is membership: a level0_id present on only one side
is a mismatch unless its count ties with the count of the tenth ranked
row on the side it is missing from (the tie-break by level0_id may then
pick a different member).

Exit status 0 when every funder matches, 1 otherwise; prints one line
per funder.
"""

import asyncio
import json
import sys
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

sys.path.insert(0, ".")
from journal_browser.config import get_settings

TOP_N = 10


def _ranked(counts: dict[str, int]) -> list[tuple[str, int]]:
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:TOP_N]


async def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    dump: dict[str, dict[str, int]] = json.loads(Path(sys.argv[1]).read_text())

    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    ok = True
    try:
        async with maker() as session:
            stored = (
                await session.execute(
                    text(
                        "select f.short_name, s.level0_id, s.n_projects "
                        "from openaire_funder_streams s "
                        "join openaire_funders f on f.openaire_id = s.funder_openaire_id "
                        "where f.short_name = any(:codes)"
                    ),
                    {"codes": list(dump)},
                )
            ).all()
        by_code: dict[str, dict[str, int]] = {code: {} for code in dump}
        for short_name, level0_id, n_projects in stored:
            by_code[short_name][level0_id] = int(n_projects)

        for code in sorted(dump):
            new_rank = _ranked(dump[code])
            old_rank = _ranked(by_code[code])
            new = dict(new_rank)
            old = dict(old_rank)
            # The tie allowance uses the tenth count before truncation.
            tenth_new = new_rank[TOP_N - 1][1] if len(new_rank) == TOP_N else None
            tenth_old = old_rank[TOP_N - 1][1] if len(old_rank) == TOP_N else None
            extra = sorted(set(new) - set(old))
            missing = sorted(set(old) - set(new))
            if not extra and not missing:
                print(f"{code}: OK ({len(old)} streams)")
                continue
            # A changed member is acceptable only when it ties with the
            # tenth count on the side it is missing from.
            problems: list[str] = [
                f"{lvl} (dump count {new[lvl]}, tenth {tenth_old})"
                for lvl in extra
                if tenth_old is None or new[lvl] != tenth_old
            ] + [
                f"{lvl} (stored count {old[lvl]}, tenth {tenth_new})"
                for lvl in missing
                if tenth_new is None or old[lvl] != tenth_new
            ]
            if problems:
                ok = False
                print(f"{code}: MISMATCH")
                for p in problems:
                    print(f"  {p}")
            else:
                print(f"{code}: OK (tie at rank {TOP_N} changed membership)")
    finally:
        await engine.dispose()
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
