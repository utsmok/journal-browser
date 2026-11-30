"""ISO 4 journal abbreviations from the ISSN LTWA word table.

One pass downloads the LTWA table (a public HTML table on the ISSN
Portal, walked page by page through bibliofabric's typed client) and
recomputes journals.short_title for every titled journal with
journal_browser.ltwa. The computation is a pure function over the table,
so a full recompute each run keeps every journal consistent after the
table or the algorithm changes. Titles the table cannot abbreviate
meaningfully keep NULL, never an empty string. Rerun freely.
"""

import logging
from typing import Any

from sqlalchemy import bindparam, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..ltwa import LtwaTable, abbreviate
from ..models import Journal
from .common import run_harvest

logger = logging.getLogger(__name__)

SOURCE = "issn_ltwa"
ENTITY_TYPE = "abbrev"

#: Rows one LTWA page carries; the table serves only 20/30/50/100, and 100
#: keeps the walk short.
PAGE_SIZE = 100


async def fetch_entries() -> list[tuple[str, str | None]]:
    """The whole LTWA word table as (word, abbreviation) rows.

    Runs outside the session: one paced request per page against the
    Portal, mailto-identified for the polite pool."""
    from bibliofabric.issn import IssnClient

    async with IssnClient(mailto=get_settings().contact_email) as client:
        entries = await client.ltwa.collect(page_size=PAGE_SIZE)
    if not entries:
        raise RuntimeError("issn_ltwa: the LTWA table came back empty")
    return [(entry.word, entry.abbreviation) for entry in entries]


async def harvest_ltwa_abbrevs(session: AsyncSession) -> dict[str, Any]:
    """Recompute journals.short_title from the current LTWA table."""

    async def body(ingest) -> dict[str, Any]:  # type: ignore[no-untyped-def]
        entries = await fetch_entries()
        await ingest.ingest_record("table", {"entries": entries})
        titles = (
            await session.execute(
                select(Journal.issn_l, Journal.title).where(Journal.title.is_not(None))
            )
        ).all()
        # One index over the word table for the whole run: rebuilding it per
        # title made a full recompute take hours.
        table = LtwaTable(entries)
        computed = {row.issn_l: abbreviate(row.title, table) for row in titles}
        # Only write rows that change, so the rerun stays cheap for Postgres.
        changed = [
            {"b_issn_l": issn_l, "b_title": short}
            for issn_l, short in sorted(computed.items())
            if short is not None
        ]
        current = (await session.execute(select(Journal.issn_l, Journal.short_title))).all()
        existing = {row.issn_l: row.short_title for row in current}
        updates = [row for row in changed if existing.get(row["b_issn_l"]) != row["b_title"]]
        cleared = [
            {"b_issn_l": issn_l}
            for issn_l, short in sorted(computed.items())
            if short is None and existing.get(issn_l) is not None
        ]
        if updates:
            await session.execute(
                Journal.__table__.update()
                .where(Journal.__table__.c.issn_l == bindparam("b_issn_l"))
                .values(short_title=bindparam("b_title")),
                updates,
            )
        if cleared:
            await session.execute(
                Journal.__table__.update()
                .where(Journal.__table__.c.issn_l == bindparam("b_issn_l"))
                .values(short_title=None),
                cleared,
            )
        return {
            "ltwa_entries": len(entries),
            "titled_journals": len(titles),
            "abbreviated": len(updates),
            "cleared": len(cleared),
        }

    return await run_harvest(SOURCE, ENTITY_TYPE, "all", {"page_size": PAGE_SIZE}, body, session)
