"""Fused venue facts: bibliocanon's venue fusion over stored records.

The DOAJ CSV harvest denormalizes the DOAJ journal record onto journals
(doaj_* columns) and the OpenAlex sweep lands every source payload in
source_records. This module rebuilds both as bibliocanon
:class:`SourceRecord`s and runs the library's venue fusion offline (no
network calls): ``fuse()`` clusters the records on shared ISSNs and
applies its authority rules, so the charge answer follows DOAJ and
``oa_model`` comes out ``diamond``/``gold``/``open``. This replaces the
hand-rolled DOAJ/OpenAlex charge cascade in services/search/classify.py.
The DOAJ-no-fee-beats-OpenAlex-price policy was adopted 2026-12-11 with
the switch to bibliocanon's venue fusion: the venue-model trial in
bibliocanon's docs/roadmap/venue-eval-journal-browser.md agreed with the
old values on every shared field except the two journals where OpenAlex
lists a price that DOAJ contradicts; those now read diamond.

Two mappings are local:

- The DOAJ record is built from the denormalized columns because the CSV
  rows themselves are not kept. ``open_access=True`` mirrors bibliocanon's
  own adapter comment that DOAJ lists fully OA journals only, so a listed
  journal without a charge declaration is diamond even when its BOAI cell
  is empty.
- The OpenAlex record goes through ``bibliocanon.adapters.venue.openalex``
  over the stored payload, the same payload the sweep normalized, so the
  fused facts match what a live resolution would return.

Only the OA-model fields are fused (open_access, in_doaj, has_apc, apc,
apc_prices): display titles and publishers stay with the OpenAlex sweep,
and the works-observed color, deal coverage and OpenAIRE diamond flags
stay with their own harvests, which bibliocanon does not model.
"""

import logging
from datetime import UTC, datetime
from typing import Any, cast

from bibliocanon.adapters.venue.openalex import OpenAlexSource, openalex_venue
from bibliocanon.fusion import fuse
from bibliocanon.model import Amount, Link, LinkKind, Pid
from bibliocanon.record import SourceRecord
from bibliocanon.venue import VenueFacts
from bibliofabric.openalex.models import Source
from pydantic import ValidationError
from sqlalchemy import Table, bindparam, func, or_, select, text
from sqlalchemy.engine import Connection

from ..models import Journal

logger = logging.getLogger(__name__)

#: journals rows per fusion batch. Each batch runs in its own transaction
#: under the journals write lock, so the sweep can interleave (jobs/
#: fuse_venues.py drives the loop).
BATCH = 2_000

#: Fused fields whose per-source provenance is stored on the journal
#: (journal detail endpoint). Everything else bibliocanon fuses for
#: venues is display data journal-browser keeps from the sweep.
PROVENANCE_FIELDS = ("open_access", "in_doaj", "has_apc", "apc", "apc_prices")

#: Oldest possible input stamp, for the greatest() comparison against
#: journals that only one of the two sources ever touched.
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)

_PAYLOAD_SQL = text(
    "SELECT DISTINCT ON (source_pk) source_pk, payload, harvested_at"
    " FROM source_records"
    " WHERE source = 'openalex' AND entity_type = 'sources'"
    " AND source_pk = ANY(:ids)"
    " ORDER BY source_pk, harvested_at DESC"
)

_UPDATE_COLUMNS = {
    "fused_has_apc": bindparam("b_has_apc"),
    "fused_oa_model": bindparam("b_oa_model"),
    "fused_provenance": bindparam("b_provenance"),
    "fused_at": bindparam("b_at"),
}


def _links(issn_l: str, issns: Any) -> list[Link]:
    """The ISSN-L and every variant ISSN as ``same`` links; both records of
    one journal carry the ISSN-L, so the fusion clusters them together."""
    links: dict[str, Link] = {}
    for pid in (Pid.of("issnl", issn_l), *(Pid.of("issn", str(i)) for i in issns or [])):
        if pid is not None:
            links.setdefault(str(pid), Link(kind=LinkKind.SAME, pid=pid))
    return list(links.values())


def doaj_record(row: Any) -> SourceRecord | None:
    """The stored DOAJ journal record; None when DOAJ does not list the
    journal. The charge columns mirror bibliocanon's DOAJ adapter: the
    maximum APC as the apc amount, nothing when DOAJ declares no charges
    without a currency."""
    if row.doaj_in_doaj is not True:
        return None
    apc = None
    if row.doaj_has_apc is True and row.doaj_apc_max is not None and row.doaj_apc_currency:
        apc = Amount(value=float(row.doaj_apc_max), currency=str(row.doaj_apc_currency))
    return SourceRecord(
        source="doaj",
        record_id=row.issn_l,
        fetched_at=row.doaj_harvested_at or datetime.now(UTC),
        links=_links(row.issn_l, row.issns),
        facts=VenueFacts(
            open_access=True,
            in_doaj=True,
            has_apc=row.doaj_has_apc,
            apc=apc,
        ),
    )


def openalex_record(payload: Any, harvested_at: datetime) -> SourceRecord | None:
    """The stored OpenAlex source payload through bibliocanon's adapter;
    None when the payload is missing or no longer parses."""
    if not isinstance(payload, dict):
        return None
    try:
        source = Source.model_validate(payload)
    except ValidationError:
        logger.warning("openalex source payload no longer parses: %s", payload.get("id"))
        return None
    return openalex_venue(OpenAlexSource(source=source, host=None), fetched_at=harvested_at)


def fuse_journal(
    issn_l: str,
    doaj: SourceRecord | None,
    openalex: SourceRecord | None,
) -> Any | None:
    """Fuse one journal's records; None without any record, leaving the
    fused columns NULL so classification falls back to raw evidence."""
    records = [record for record in (doaj, openalex) if record is not None]
    if not records:
        return None
    if openalex is not None and doaj is not None:
        # bibliocanon clusters on shared identifiers. The DOAJ record is
        # built with the journal's own ISSN-L; when the stored OpenAlex
        # payload re-keyed upstream, its ISSN-L can differ, and fusing
        # the two would yield two venues. Drop the stale payload then.
        carried = {link.pid.value for link in openalex.links if link.pid.scheme == "issnl"}
        if issn_l not in carried:
            logger.info("venue fusion: openalex payload re-keyed away from %s", issn_l)
            records = [doaj]
    return fuse(records)[0]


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
    journal; ``only`` restricts the pass to explicit ISSN-Ls. Sync on
    purpose, like refresh_list_prices: the job calls it through run_sync.
    """
    cols = (
        Journal.issn_l,
        Journal.issns,
        Journal.doaj_in_doaj,
        Journal.doaj_has_apc,
        Journal.doaj_apc_max,
        Journal.doaj_apc_currency,
        Journal.doaj_harvested_at,
        Journal.openalex_id,
    )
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
                    ),
                )
            )
        stmt = stmt.where(Journal.issn_l > after).order_by(Journal.issn_l).limit(limit)
    rows = conn.execute(stmt).all()
    if not rows:
        return {"fused": 0, "with_charge_answer": 0, "with_oa_model": 0}, None
    payload_ids = [row.openalex_id for row in rows if row.openalex_id]
    payloads = (
        {pk: (payload, at) for pk, payload, at in conn.execute(_PAYLOAD_SQL, {"ids": payload_ids})}
        if payload_ids
        else {}
    )
    now = datetime.now(UTC)
    fused = charged = modeled = 0
    updates = []
    for row in rows:
        openalex = None
        stored = payloads.get(row.openalex_id) if row.openalex_id else None
        if stored is not None:
            openalex = openalex_record(stored[0], stored[1])
        venue = fuse_journal(row.issn_l, doaj_record(row), openalex)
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
    return {"fused": fused, "with_charge_answer": charged, "with_oa_model": modeled}, next_after
