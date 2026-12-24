"""Delete author-sweep payloads that no reader needs.

  uv run python jobs/oneoff/prune_sweep_payloads.py                    # dry run
  uv run python jobs/oneoff/prune_sweep_payloads.py --institution rug
  uv run python jobs/oneoff/prune_sweep_payloads.py --apply            # delete

The weekly author sweep used to harvest every author with a confirmed
OpenAlex identity, external co-authors included, and their works filled most
of source_records. A works_stats payload of one institution is useless when
all four hold:

- it does not name the institution's ROR (no authorship institution
  carries it),
- none of its authors has a confirmed affiliation (authors.confirmed),
- its DOI is not a work of the institution,
- it lists fewer than 100 authors. OpenAlex listings cut the author list at
  100, so a longer one can hide the institution's own author.

The default is a dry run that prints the rows --apply would delete and the
stored size of their payloads. --apply deletes one id range at a time and
commits after each, so an interrupted run leaves a consistent table and the
next run deletes what is left. A version that apc_evidence points at stays.

Run jobs/build_openalex_works.py afterwards: openalex_works keeps the
deleted works until the next rebuild. Run this after a nightly wave, so
authors.openalex_ids already holds every confirmed identity.

Deleted rows free space inside the table files. Run
`VACUUM (ANALYZE) source_records;` afterwards so new versions reuse it.
The files only shrink for the OS with VACUUM FULL, which takes an ACCESS
EXCLUSIVE lock; DEPLOYMENT.md ("source_records retention") has the steps.
"""

import argparse
import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy import Text, bindparam, func, select, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.common import resolve_institution
from journal_browser.identifiers import normalize_ror
from journal_browser.logging_setup import configure_logging
from journal_browser.models import Author, Institution, SourceRecord
from journal_browser.retention import BATCH_IDS, LOCK_TIMEOUT, delete_versions

logger = logging.getLogger("journal_browser.jobs.oneoff.prune_sweep_payloads")

#: The institution's works_stats payloads that fail all four keep rules.
#: The bare ROR id is matched like authorship.own_institution_gates; a DOI
#: is compared in the form normalize_doi stores.
_USELESS_SQL = text(
    """
    SELECT sr.id, pg_column_size(sr.payload)
    FROM source_records sr
    JOIN harvest_runs r ON r.id = sr.harvest_run_id
    WHERE sr.source = 'openalex' AND sr.entity_type = 'works_stats'
      AND sr.id > :after_id AND sr.id <= :after_id + :batch
      AND r.institution_id = :iid
      AND coalesce(jsonb_array_length(sr.payload -> 'authorships'), 0) < 100
      AND NOT EXISTS (
          SELECT 1
          FROM jsonb_array_elements(sr.payload -> 'authorships') AS a
          CROSS JOIN LATERAL jsonb_array_elements(a.value -> 'institutions') AS i
          WHERE i.value ->> 'ror' LIKE '%' || :ror || '%'
      )
      AND NOT EXISTS (
          SELECT 1
          FROM jsonb_array_elements(sr.payload -> 'authorships') AS a
          WHERE lower(substring(a.value -> 'author' ->> 'id' FROM '[^/]+$')) = ANY(:aids)
      )
      AND NOT EXISTS (
          SELECT 1
          FROM works w
          WHERE w.institution_id = :iid
            AND w.doi_normalized =
                lower(regexp_replace(sr.payload ->> 'doi', '^https?://(dx\\.)?doi\\.org/', ''))
      )
    ORDER BY sr.id
    """
).bindparams(bindparam("aids", type_=ARRAY(Text)))


async def prune_sweep_payloads(
    session: AsyncSession,
    institution: Institution,
    *,
    apply: bool = False,
    batch: int = BATCH_IDS,
    on_batch: Callable[[int, int, int], Awaitable[None]] | None = None,
) -> dict[str, Any]:
    """Report or delete the institution's useless sweep payloads.

    Scans source_records in id order through the primary key, so memory
    holds one range at a time. Without `apply` nothing is written; with it
    each range is deleted and committed before the next one is scanned.
    `on_batch(last_id, useless, deleted)` runs after every range. Returns
    the totals; payload_bytes is the compressed size of the selected
    payloads.
    """
    iid, code, ror = institution.id, institution.code, normalize_ror(institution.ror)
    if ror is None:
        raise SystemExit(
            f"institution {code!r} has no ROR: its own payloads cannot be told from sweep payloads"
        )
    aids = sorted(
        {
            aid.lower()
            for (ids,) in (
                await session.execute(
                    select(Author.openalex_ids).where(
                        Author.institution_id == iid, Author.confirmed.is_(True)
                    )
                )
            ).all()
            for aid in (ids or [])
            if aid
        }
    )
    max_id = (await session.execute(select(func.max(SourceRecord.id)))).scalar_one()
    # The batch loop opens its own short transactions per range.
    await session.rollback()
    stats: dict[str, Any] = {
        "mode": "apply" if apply else "dry-run",
        "institution": code,
        "confirmed_author_ids": len(aids),
        "rows": 0,
        "deleted": 0,
        "payload_bytes": 0,
        "batches": 0,
    }
    after_id = 0
    while after_id < (max_id or 0):
        rows = (
            await session.execute(
                _USELESS_SQL,
                {"after_id": after_id, "batch": batch, "iid": iid, "ror": ror, "aids": aids},
            )
        ).all()
        deleted = 0
        if apply and rows:
            await session.execute(select(func.set_config("lock_timeout", LOCK_TIMEOUT, True)))
            deleted = await delete_versions(session, [row[0] for row in rows])
        if apply:
            await session.commit()
        else:
            await session.rollback()
        stats["rows"] += len(rows)
        stats["deleted"] += deleted
        stats["payload_bytes"] += sum(row[1] for row in rows)
        stats["batches"] += 1
        after_id += batch
        if on_batch is not None:
            await on_batch(after_id, len(rows), deleted)
    return stats


async def main(apply: bool, batch: int, code: str | None) -> None:
    configure_logging()
    started = time.monotonic()
    engine = create_async_engine(get_settings().database_url)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async def on_batch(last_id: int, useless: int, deleted: int) -> None:
        if useless:
            logger.info("scanned to id %d: %d useless, %d deleted", last_id, useless, deleted)

    async with session_factory() as session:
        inst = await resolve_institution(session, code)
        stats = await prune_sweep_payloads(
            session, inst, apply=apply, batch=batch, on_batch=on_batch
        )
    await engine.dispose()
    stats["seconds"] = round(time.monotonic() - started, 1)
    logger.info(
        "%s finished: %d rows, %d payload bytes in %s s",
        stats["mode"],
        stats["rows"],
        stats["payload_bytes"],
        stats["seconds"],
    )
    print(json.dumps(stats, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--institution", default=None, help="institution code (default: env home)")
    parser.add_argument(
        "--apply", action="store_true", help="delete the useless payloads (default: report only)"
    )
    parser.add_argument(
        "--batch",
        type=int,
        default=BATCH_IDS,
        help="ids scanned and deleted per committed step (default: 10000)",
    )
    args = parser.parse_args()
    asyncio.run(main(args.apply, args.batch, args.institution))
