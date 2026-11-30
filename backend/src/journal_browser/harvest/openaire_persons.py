"""OpenAIRE person records by ORCID (core-and-existing rec 9).

For every hosted author with an ORCID (Author.orcid or a stored ORCID
sync record), fetches the Graph person through
persons.batch_get_by_orcid and stores the payload twice: verbatim in
source_records through IngestSession (source 'openaire', entity
'person') and derived in openaire_persons for the author page's ORCID
block. Evidence only: nothing here overwrites a canonical author name.

Idempotent: rows younger than the TTL are skipped, and an ORCID without
a graph person record stays absent from the result and is retried on
the next pass.
"""

import logging
import time
from datetime import UTC, datetime, timedelta
from typing import Any

from bibliofabric.openaire import OpenAireClient, Person
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..ingest import IngestSession
from ..models import Author, AuthorOrcidRecord, Institution, OpenairePerson
from .common import run_harvest

logger = logging.getLogger(__name__)

SOURCE = "openaire"
#: Rows younger than this are considered current; the weekly source wave
#: re-reads the rest.
PERSON_REFRESH_DAYS = 30

AUTHOR_CHUNK = 200


async def _stale_orcids(session: AsyncSession, institution: Institution) -> dict[str, str]:
    """ORCIDs needing a fetch, mapped to the author uuid they belong to.

    Fresh rows are skipped; an ORCID seen on two authors resolves to the
    first uuid, so the derived row and the evidence stay consistent."""
    cutoff = datetime.now(UTC) - timedelta(days=PERSON_REFRESH_DAYS)
    fresh = set(
        (
            await session.execute(
                select(OpenairePerson.orcid).where(
                    OpenairePerson.institution_id == institution.id,
                    OpenairePerson.fetched_at >= cutoff,
                )
            )
        ).scalars()
    )
    wanted: dict[str, str] = {}
    author_orcids = (
        await session.execute(
            select(Author.pure_uuid, Author.orcid).where(
                Author.institution_id == institution.id, Author.orcid.is_not(None)
            )
        )
    ).all()
    sync_orcids = (
        await session.execute(
            select(AuthorOrcidRecord.author_pure_uuid, AuthorOrcidRecord.orcid).where(
                AuthorOrcidRecord.institution_id == institution.id,
                AuthorOrcidRecord.status == "ok",
            )
        )
    ).all()
    for uuid, orcid in list(author_orcids) + list(sync_orcids):
        if orcid and orcid not in fresh:
            wanted.setdefault(orcid, uuid)
    return wanted


def _display_name(person: Person) -> str | None:
    full = " ".join(part for part in (person.family_name, person.given_name) if part)
    return full or None


async def harvest_openaire_persons(
    session: AsyncSession,
    institution: Institution,
    *,
    client: OpenAireClient | None = None,
) -> dict[str, Any]:
    """Fetch OpenAIRE person records for the institution's stored ORCIDs."""
    started = time.monotonic()
    settings = get_settings()
    stats: dict[str, Any] = {"orcids": 0, "fetched": 0, "missing": 0, "errors": 0}

    async def body(ingest: IngestSession, orc: OpenAireClient) -> dict[str, Any]:
        wanted = await _stale_orcids(session, institution)
        stats["orcids"] = len(wanted)
        if not wanted:
            return stats
        orcids = sorted(wanted)
        for start in range(0, len(orcids), AUTHOR_CHUNK):
            chunk = orcids[start : start + AUTHOR_CHUNK]
            try:
                persons = await orc.persons.batch_get_by_orcid(chunk, batch_size=50, concurrency=4)
            except Exception as exc:
                stats["errors"] += 1
                logger.warning(
                    "openaire persons[%s]: batch for %d orcids failed: %s",
                    institution.code,
                    len(chunk),
                    exc,
                )
                continue
            for orcid in chunk:
                person = persons.get(orcid)
                if person is None:
                    stats["missing"] += 1
                    continue
                payload = person.model_dump(mode="json")
                await ingest.ingest_record(orcid, payload)
                display_name = _display_name(person)
                await session.merge(
                    OpenairePerson(
                        institution_id=institution.id,
                        orcid=orcid,
                        author_pure_uuid=wanted[orcid],
                        openaire_person_id=person.id,
                        display_name=display_name,
                        payload=payload,
                    )
                )
                stats["fetched"] += 1
            await ingest.commit()
        return stats

    async def run_pass(orc: OpenAireClient) -> dict[str, Any] | None:
        return await run_harvest(
            SOURCE,
            "person",
            f"inst:{institution.code}",
            {"ttl_days": PERSON_REFRESH_DAYS},
            lambda ingest: body(ingest, orc),
            session,
            institution_id=institution.id,
        )

    if client is not None:
        run = await run_pass(client)
    else:
        async with OpenAireClient(mailto=settings.contact_email or None) as client:
            run = await run_pass(client)
    if run:
        stats.update(run)
    stats["seconds"] = round(time.monotonic() - started, 1)
    return stats
