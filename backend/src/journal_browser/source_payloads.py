"""Stored source payloads read back as bibliocanon SourceRecords.

Shared by the venue fusion pass (harvest/venue_fusion.py), which fuses
DOAJ, OpenAlex, Crossref, Wikidata, ISSN Portal, OpenAPC, JUFO, and JCT
payloads onto the journals, and the Opindx discrepancy pass
(services/opindx_discrepancies.py), which compares the Opindx row against
the journal's stored OpenAlex payload. The stored payload is the newest
source_records row of one (source, entity_type, key); each source maps
through bibliocanon's own venue adapter, so the fused facts match what a
live resolution would return. Lives at the top level because harvest and
services may not import each other.
"""

import logging
from datetime import datetime
from typing import Any

from bibliocanon.adapters.venue.crossref import crossref_venue
from bibliocanon.adapters.venue.issn import PortalRecord, issn_venue
from bibliocanon.adapters.venue.openalex import OpenAlexSource, openalex_venue
from bibliocanon.adapters.venue.opt_in import jct_venue, jufo_venue, openapc_venue
from bibliocanon.adapters.venue.wikidata import wikidata_venue
from bibliocanon.record import SourceRecord
from bibliofabric.crossref.models import Journal as CrossrefJournal
from bibliofabric.issn.models import IssnRecord
from bibliofabric.jct.models import AgreementSheetRow
from bibliofabric.jufo.models import Channel
from bibliofabric.openalex.models import Source
from bibliofabric.wikidata.models import SparqlBindingValue
from pydantic import ValidationError
from sqlalchemy import TextClause, text
from sqlalchemy.engine import Connection

logger = logging.getLogger(__name__)


def payload_sql(source: str, entity_type: str) -> TextClause:
    """The newest stored payload per key of one source."""
    return text(
        "SELECT DISTINCT ON (source_pk) source_pk, payload, harvested_at"
        " FROM source_records"
        f" WHERE source = '{source}' AND entity_type = '{entity_type}'"
        " AND source_pk = ANY(:ids)"
        " ORDER BY source_pk, harvested_at DESC"
    )


def stored_payloads(
    conn: Connection, source: str, entity_type: str, keys: list[str]
) -> dict[str, tuple[Any, datetime]]:
    """Newest stored (payload, harvested_at) per key; empty without keys.
    A run_sync target, not an async call."""
    if not keys:
        return {}
    rows = conn.execute(payload_sql(source, entity_type), {"ids": keys})
    return {pk: (payload, at) for pk, payload, at in rows}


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


def crossref_record(payload: Any, harvested_at: datetime) -> SourceRecord | None:
    """The stored Crossref journal payload through bibliocanon's adapter;
    None when the payload is missing or no longer parses."""
    if not isinstance(payload, dict):
        return None
    try:
        journal = CrossrefJournal.model_validate(payload)
    except ValidationError:
        logger.warning("crossref journal payload no longer parses: %s", payload.get("title"))
        return None
    return crossref_venue(journal, fetched_at=harvested_at)


def wikidata_record(payload: Any, harvested_at: datetime) -> SourceRecord | None:
    """The stored Wikidata SPARQL binding row through bibliocanon's adapter;
    None when the payload is missing or no longer parses."""
    if not isinstance(payload, dict):
        return None
    try:
        binding = {
            k: SparqlBindingValue.model_validate(v)
            for k, v in payload.items()
            if isinstance(v, dict) and "value" in v
        }
    except ValidationError:
        logger.warning("wikidata journal row no longer parses: %s", payload.get("item"))
        return None
    if not binding or "item" not in binding:
        return None
    return wikidata_venue(binding, fetched_at=harvested_at)


def issn_record(payload: Any, harvested_at: datetime) -> SourceRecord | None:
    """The stored ISSN Portal raw node through bibliocanon's adapter;
    None for unregistered/invalid verdict sentinels or unparseable payloads."""
    if not isinstance(payload, dict) or payload.get("portal") in ("unregistered", "invalid"):
        return None
    try:
        record = IssnRecord.model_validate(payload)
    except ValidationError:
        logger.warning("issn portal payload no longer parses: %s", payload.get("@id"))
        return None
    return issn_venue(PortalRecord(record=record, cluster=None), fetched_at=harvested_at)


def openapc_record(payload: Any, harvested_at: datetime) -> SourceRecord | None:
    """The stored per-journal OpenAPC aggregate row (the fields of one
    release CSV row the journal keyed on) through bibliocanon's adapter;
    None when the payload is missing or not a mapping."""
    if not isinstance(payload, dict):
        return None
    return openapc_venue(payload, fetched_at=harvested_at)


def jufo_record(payload: Any, harvested_at: datetime) -> SourceRecord | None:
    """The stored JUFO channel record (the massa dump's validated Channel)
    through bibliocanon's adapter; None when it no longer parses."""
    if not isinstance(payload, dict):
        return None
    try:
        channel = Channel.model_validate(payload)
    except ValidationError:
        logger.warning("jufo channel payload no longer parses: %s", payload.get("jufo_id"))
        return None
    return jufo_venue(channel, fetched_at=harvested_at)


def jct_record(payload: Any, harvested_at: datetime) -> SourceRecord | None:
    """One stored JCT sheet journal row (the columns jct_venue reads)
    through bibliocanon's adapter; None when it no longer parses."""
    if not isinstance(payload, dict):
        return None
    try:
        row = AgreementSheetRow.model_validate(payload)
    except ValidationError:
        logger.warning("jct sheet row no longer parses: %s", payload.get("Journal Name"))
        return None
    return jct_venue(row, fetched_at=harvested_at)
