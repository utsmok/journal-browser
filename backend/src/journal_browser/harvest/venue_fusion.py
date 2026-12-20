"""Fused venue facts: bibliocanon's venue fusion over stored records.

The DOAJ CSV harvest denormalizes the DOAJ journal record onto journals
(doaj_* columns) and stores each matched journal's record in
source_records, where the OpenAlex sweep lands every source payload too.
This module maps both stored payloads through bibliocanon's own venue
adapters and runs the library's venue fusion offline (no network calls):
``fuse()`` clusters the records on shared ISSNs and applies its authority
rules, so the charge answer follows DOAJ and ``oa_model`` comes out
``diamond``/``gold``/``open``. This replaces the hand-rolled
DOAJ/OpenAlex charge cascade in services/search/classify.py. The
DOAJ-no-fee-beats-OpenAlex-price policy was adopted 2026-12-11 with the
switch to bibliocanon's venue fusion: the venue-model trial in
bibliocanon's docs/roadmap/venue-eval-journal-browser.md agreed with the
old values on every shared field except the two journals where OpenAlex
lists a price that DOAJ contradicts; those now read diamond.

Both records come from stored payloads through bibliocanon's own adapters:

- The DOAJ record is the payload the DOAJ harvest stores per journal
  (``harvest.doaj.journal_payload``): the ``bibjson`` shape of DOAJ's API,
  rebuilt from the CSV row. The CSV names the publisher country and the
  adapter takes ISO codes only, so that field stays with OpenAlex. A
  journal DOAJ lists whose stored record is missing (matched before the
  harvest kept records) or no longer parses is not fused at all: OpenAlex
  alone would turn DOAJ's no-fee answer into a price.
- The OpenAlex record is the payload the sweep normalized, so the fused
  facts match what a live resolution would return.

Only the OA-model fields are kept (open_access, in_doaj, has_apc, apc,
apc_prices), with their provenance: display titles and publishers stay
with the OpenAlex sweep, and the works-observed color, deal coverage and
OpenAIRE diamond flags stay with their own harvests, which bibliocanon
does not model.
"""

import logging
from datetime import UTC, datetime
from typing import Any, cast

from bibliocanon.adapters.venue.doaj import doaj_venue
from bibliocanon.curation import Pin, apply_pins
from bibliocanon.fusion import fuse
from bibliocanon.record import SourceRecord
from bibliofabric.doaj.models import Journal as DoajJournal
from pydantic import ValidationError
from sqlalchemy import Table, bindparam, func, or_, select
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Journal
from ..source_payloads import (
    crossref_record,
    issn_record,
    openalex_record,
    stored_payloads,
    wikidata_record,
)

logger = logging.getLogger(__name__)

#: journals rows per fusion batch. Each batch runs in its own transaction
#: under the journals write lock, so the sweep can interleave (jobs/
#: fuse_venues.py drives the loop).
BATCH = 2_000

#: Fused fields whose per-source provenance is stored on the journal
#: (journal detail endpoint and multi-source discrepancy checks).
PROVENANCE_FIELDS = (
    "open_access",
    "in_doaj",
    "has_apc",
    "apc",
    "apc_prices",
    "name",
    "publisher",
    "country",
    "homepage",
    "languages",
)

#: Oldest possible input stamp, for the greatest() comparison against
#: journals that only one of the two sources ever touched.
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


_UPDATE_COLUMNS = {
    "fused_has_apc": bindparam("b_has_apc"),
    "fused_oa_model": bindparam("b_oa_model"),
    "fused_provenance": bindparam("b_provenance"),
    "fused_at": bindparam("b_at"),
}


def doaj_record(payload: Any, harvested_at: datetime) -> SourceRecord | None:
    """The stored DOAJ journal payload through bibliocanon's adapter; None
    when the payload is missing or no longer parses."""
    if not isinstance(payload, dict):
        return None
    try:
        model = DoajJournal.model_validate(payload)
    except ValidationError:
        logger.warning("doaj journal payload no longer parses: %s", payload.get("id"))
        return None
    return doaj_venue(model, fetched_at=harvested_at)


def fuse_journal(
    issn_l: str,
    doaj: SourceRecord | None,
    openalex: SourceRecord | None,
    crossref: SourceRecord | None = None,
    wikidata: SourceRecord | None = None,
    issn: SourceRecord | None = None,
) -> Any | None:
    """Fuse one journal's records across DOAJ, OpenAlex, Crossref, Wikidata,
    and ISSN Portal; None without any record, leaving the fused columns NULL
    so classification falls back to raw evidence."""
    records = [
        record for record in (doaj, openalex, crossref, wikidata, issn) if record is not None
    ]
    if not records:
        return None
    if openalex is not None and doaj is not None:
        # The journal row is keyed on its ISSN-L. When the stored OpenAlex
        # payload re-keyed upstream, its ISSN-L differs, and fusing it
        # would answer for another key. Drop the stale payload then.
        carried = {link.pid.value for link in openalex.links if link.pid.scheme == "issnl"}
        if issn_l not in carried:
            logger.info("venue fusion: openalex payload re-keyed away from %s", issn_l)
            records = [r for r in records if r is not openalex]
    return fuse(records)[0]


async def _stored_payload(
    session: AsyncSession, source: str, entity_type: str, key: str
) -> tuple[Any, datetime] | None:
    """The newest stored (payload, harvested_at) of one record, read the
    way the fusion pass reads a batch."""
    conn = await session.connection()
    stored = await conn.run_sync(stored_payloads, source, entity_type, [key])
    return stored.get(key)


async def preview_pin(
    session: AsyncSession, issn_l: str, field: str, source: str
) -> tuple[Any, Any] | None:
    """The journal's venue as the fusion pass builds it from the stored
    records, and the same venue with ``field`` pinned to ``source``'s value
    (bibliocanon apply_pins). None when there is no stored record to fuse:
    like the pass, a DOAJ listing whose record has not landed keeps its last
    fusion."""
    row = (
        await session.execute(
            select(Journal.doaj_in_doaj, Journal.openalex_id).where(Journal.issn_l == issn_l)
        )
    ).one_or_none()
    if row is None:
        return None
    doaj = openalex = None
    if row.doaj_in_doaj is True:
        stored = await _stored_payload(session, "doaj", "journal", issn_l)
        doaj = doaj_record(*stored) if stored is not None else None
        if doaj is None:
            return None
    if row.openalex_id:
        stored = await _stored_payload(session, "openalex", "sources", row.openalex_id)
        openalex = openalex_record(*stored) if stored is not None else None
    cr_stored = await _stored_payload(session, "crossref_journals", "journal", issn_l)
    crossref = crossref_record(*cr_stored) if cr_stored is not None else None
    wd_stored = await _stored_payload(session, "wikidata", "journal", issn_l)
    wikidata = wikidata_record(*wd_stored) if wd_stored is not None else None
    issn_stored = await _stored_payload(session, "issn_portal", "issn", issn_l)
    issn = issn_record(*issn_stored) if issn_stored is not None else None
    venue = fuse_journal(issn_l, doaj, openalex, crossref, wikidata, issn)
    if venue is None:
        return None
    pin = Pin(kind=venue.KIND, canonical_id=venue.canonical_id, field=field, source=source)
    return venue, apply_pins(venue, [pin])


def venue_provenance(venue: Any) -> list[dict[str, Any]]:
    """The stored provenance entries for the OA-model fields: which source
    chose each value and what the other source said."""
    entries = []
    for field in PROVENANCE_FIELDS:
        provenance = venue.provenance.get(field)
        if provenance is None or not provenance.values:
            continue
        entries.append({"field": field, **provenance.model_dump(mode="json")})
    return entries


def fuse_venues(
    conn: Connection,
    *,
    after: str = "",
    limit: int = BATCH,
    full: bool = False,
    only: list[str] | None = None,
) -> tuple[dict[str, int], str | None]:
    """Fuse one batch of journals in ISSN-L order; returns counters and the
    cursor to continue from (None when the pass is done).

    Incremental by default: a journal is fused again when either input is
    newer than the last fusion stamp (the DOAJ follow and the OpenAlex
    sweep stamp their columns on every write). ``full`` refuses every
    journal; ``only`` restricts the pass to explicit ISSN-Ls. A journal
    DOAJ lists whose stored record is missing or unreadable is skipped and
    counted in ``skipped_without_doaj_record``, so its last fusion stands
    until the DOAJ harvest lands the record. Sync on purpose, like
    refresh_list_prices: the job calls it through run_sync.
    """
    cols = (Journal.issn_l, Journal.doaj_in_doaj, Journal.openalex_id)
    stmt = select(*cols)
    if only is not None:
        stmt = stmt.where(Journal.issn_l.in_(only))
    else:
        if not full:
            stmt = stmt.where(
                or_(
                    Journal.fused_at.is_(None),
                    Journal.fused_at
                    < func.greatest(
                        func.coalesce(Journal.doaj_harvested_at, _EPOCH),
                        func.coalesce(Journal.harvested_at, _EPOCH),
                        func.coalesce(Journal.crossref_harvested_at, _EPOCH),
                        func.coalesce(Journal.wikidata_checked_at, _EPOCH),
                        func.coalesce(Journal.issn_portal_checked_at, _EPOCH),
                    ),
                )
            )
        stmt = stmt.where(Journal.issn_l > after).order_by(Journal.issn_l).limit(limit)
    rows = conn.execute(stmt).all()
    if not rows:
        return (
            {
                "fused": 0,
                "with_charge_answer": 0,
                "with_oa_model": 0,
                "skipped_without_doaj_record": 0,
            },
            None,
        )
    all_issn_ls = [row.issn_l for row in rows]
    openalex_payloads = stored_payloads(
        conn, "openalex", "sources", [row.openalex_id for row in rows if row.openalex_id]
    )
    doaj_payloads = stored_payloads(
        conn, "doaj", "journal", [row.issn_l for row in rows if row.doaj_in_doaj is True]
    )
    crossref_payloads = stored_payloads(conn, "crossref_journals", "journal", all_issn_ls)
    wikidata_payloads = stored_payloads(conn, "wikidata", "journal", all_issn_ls)
    issn_payloads = stored_payloads(conn, "issn_portal", "issn", all_issn_ls)
    now = datetime.now(UTC)
    fused = charged = modeled = skipped = 0
    updates = []
    for row in rows:
        doaj = None
        if row.doaj_in_doaj is True:
            stored = doaj_payloads.get(row.issn_l)
            doaj = doaj_record(stored[0], stored[1]) if stored is not None else None
            if doaj is None:
                logger.info("venue fusion: no stored DOAJ record for %s", row.issn_l)
                skipped += 1
                continue
        openalex = None
        stored = openalex_payloads.get(row.openalex_id) if row.openalex_id else None
        if stored is not None:
            openalex = openalex_record(stored[0], stored[1])
        cr_stored = crossref_payloads.get(row.issn_l)
        crossref = crossref_record(*cr_stored) if cr_stored is not None else None
        wd_stored = wikidata_payloads.get(row.issn_l)
        wikidata = wikidata_record(*wd_stored) if wd_stored is not None else None
        is_stored = issn_payloads.get(row.issn_l)
        issn = issn_record(*is_stored) if is_stored is not None else None
        venue = fuse_journal(row.issn_l, doaj, openalex, crossref, wikidata, issn)
        if venue is None:
            continue
        fused += 1
        if venue.has_apc is not None:
            charged += 1
        if venue.oa_model is not None:
            modeled += 1
        provenance = venue_provenance(venue)
        updates.append(
            {
                "b_issn_l": row.issn_l,
                "b_has_apc": venue.has_apc,
                "b_oa_model": venue.oa_model,
                "b_provenance": provenance or None,
                "b_at": now,
            }
        )
    if updates:
        conn.execute(
            cast(Table, Journal.__table__)
            .update()
            .where(Journal.issn_l == bindparam("b_issn_l"))
            .values(**_UPDATE_COLUMNS),
            updates,
        )
    next_after = None if only is not None or len(rows) < limit else rows[-1].issn_l
    return {
        "fused": fused,
        "with_charge_answer": charged,
        "with_oa_model": modeled,
        "skipped_without_doaj_record": skipped,
    }, next_after
