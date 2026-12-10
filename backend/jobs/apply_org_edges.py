"""Apply the tracked org-edges file (data/org_edges/<code>.yaml) to
pure_org_parents: the owner-approved parent edges for units the Pure OAI
orgunits snapshot lists parentless (see
journal_browser.harvest.org_edges for the full contract). Runs as the
weekly wave stage org-edges:<code>, directly after pure-entities — the
orgs rebuild deletes pure_org_parents through the foreign-key cascade,
so this stage puts the file's edges back every week.

An institution without a file is a clean no-op (the stage list is the
same for every institution). --dry-run reports the stats without
writing (DB reads only).

uv run python jobs/apply_org_edges.py [--institution ut] [--dry-run]
"""

import asyncio
import json
from pathlib import Path

import yaml
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.common import HarvestDataError, resolve_institution, run_harvest
from journal_browser.harvest.name_keys import name_key
from journal_browser.harvest.org_edges import apply_portal_tree, curated_unit
from journal_browser.ingest import IngestSession

EDGE_DIR = Path(__file__).resolve().parent.parent / "data" / "org_edges"


def load_edges(path: Path) -> list:
    """The file's edges as PortalUnits; a malformed entry fails loud."""
    rows = yaml.safe_load(path.read_text())
    if not isinstance(rows, list) or not rows:
        raise HarvestDataError(f"{path}: expected a non-empty list of edges")
    units = []
    seen_keys: set[str] = set()
    for row in rows:
        if not isinstance(row, dict) or not row.get("unit") or not row.get("parent"):
            raise HarvestDataError(f"{path}: each edge needs 'unit' and 'parent' keys: {row!r}")
        unit_name = str(row["unit"]).strip()
        key = name_key(unit_name)
        if key in seen_keys:
            raise HarvestDataError(f"{path}: duplicate unit {unit_name!r}")
        seen_keys.add(key)
        units.append(
            curated_unit(
                unit_name,
                str(row["parent"]).strip(),
                str(row["parent_uuid"]).strip() if row.get("parent_uuid") else None,
            )
        )
    return units


async def run(session, institution, *, dry_run: bool) -> bool:
    # Capture before the dry-run rollback expires the ORM object.
    code = institution.code
    path = EDGE_DIR / f"{code}.yaml"
    if not path.is_file():
        print(f"org-edges[{code}]: no {path.name}; nothing to do")
        return True
    units = load_edges(path)
    config = {"file": str(path.relative_to(path.parent.parent.parent)), "edges": len(units)}

    if dry_run:
        # Read-only: compute the same stats without writing or ingesting
        # payloads; apply_portal_tree's pending writes are rolled back.
        stats = await apply_portal_tree(
            session, institution, units, IngestSession(session), store_payloads=False
        )
        await session.rollback()
    else:
        stats = await run_harvest(
            "org-edges",
            "organisations",
            f"inst:{code}",
            config,
            lambda ingest: apply_portal_tree(session, institution, units, ingest),
            session,
            institution_id=institution.id,
        )
    print(f"org-edges[{code}]: {json.dumps(stats)}")
    return True


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--institution", default=None, help="institution code (default: env)")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="report stats without writing (DB reads only)",
    )
    args = parser.parse_args()

    async def main() -> None:
        engine = create_async_engine(get_settings().database_url)
        maker = async_sessionmaker(engine, expire_on_commit=False)
        async with maker() as session:
            institution = await resolve_institution(session, args.institution)
            await run(session, institution, dry_run=args.dry_run)
        await engine.dispose()

    asyncio.run(main())
