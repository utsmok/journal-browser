"""ROR registry links for publishers.

Every publisher row without a ror_id is matched against ROR:

1. External ids first. The OpenAlex publisher payload carries the
   publisher's registry ids (ROR, Wikidata, GRID); the job asks ROR for
   the organizations behind the Wikidata and GRID ids
   (organizations.by_external_id), or fetches the OpenAlex ROR id
   directly when no other id matched. Exactly one organization means a
   confirmed match: the job stores the ROR record URL, the match method
   ``external_id``, the match time, and the record's country and types,
   so the page never calls ROR.
2. Name search only as a review candidate. When no external id leads to
   a match, the job searches ROR by name and keeps only organizations
   whose display name or label equals the publisher name after
   normalization (case, punctuation, "&" versus "and"). One such
   organization is still not written: publisher names are not unique
   ("Emerald" versus "Emerald Publishing"), and no admin review flow
   exists yet, so the candidate is logged and the row stays without a
   link. Two or more candidates are ambiguous and never written, even by
   a future review flow.

The job is idempotent: publishers with a ror_id are skipped, and a run
with no candidates makes no upstream calls at all.
"""

import logging
from datetime import UTC, datetime
from typing import Any

from bibliofabric.exceptions import NotFoundError
from bibliofabric.ids import normalize_ror, normalize_wikidata_qid
from bibliofabric.openalex import OpenAlexClient
from bibliofabric.ror import RorClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import OpenalexPublisher, Publisher
from .common import openalex_budget_ok, run_harvest
from .openalex_journals import payload_dict

logger = logging.getLogger(__name__)

SOURCE = "ror_publisher"
ENTITY = "publisher"

BATCH = 50  # OpenAlex pipe-filter maximum

#: External id schemes tried in order, with the OpenAlex payload key each
#: value comes from. The OpenAlex ROR id is handled after these, as a
#: direct record fetch.
EXTERNAL_ID_PATHS: tuple[tuple[str, str], ...] = (
    ("wikidata", "wikidata"),
    ("grid", "grid"),
)


def normalize_name(name: str) -> str:
    """Fold a name for the conservative exact-match rule: lowercase,
    "&" read as "and", punctuation stripped, whitespace collapsed."""
    folded = name.casefold().replace("&", " and ")
    cleaned = "".join(char if char.isalnum() else " " for char in folded)
    return " ".join(cleaned.split())


def org_names(org: Any) -> list[str]:
    """The names a ROR record is known by at label rank: display name plus
    every label. Aliases and acronyms are left out, because a publisher
    acronym alone is not a safe match."""
    names = [
        name.value
        for name in org.names or []
        if name.value and ("ror_display" in (name.types or []) or "label" in (name.types or []))
    ]
    display = org.display_name
    if display and display not in names:
        names.append(display)
    return names


async def _payloads(client: OpenAlexClient, ids: list[str]) -> dict[str, dict[str, Any] | None]:
    """Batched OpenAlex publisher lookups; ids absent from the response
    map to None (like harvest/publishers.py, a 404 is not an error)."""
    out: dict[str, dict[str, Any] | None] = {}
    for i in range(0, len(ids), BATCH):
        batch = ids[i : i + BATCH]
        found = await client.publishers.batch_get(batch, field="openalex_id")
        for pid in batch:
            entity = found.get(pid)
            out[pid] = payload_dict(entity) if entity is not None else None
    return out


async def _by_external_ids(ror: RorClient, ids: dict[str, Any]) -> list[Any] | None:
    """Organizations behind the OpenAlex registry ids, or None when no id
    produced a match. The Wikidata id is normalized to its bare QID
    before the call: ROR stores the QID, and the raw URL would make the
    query parser reject the request."""
    for id_type, payload_key in EXTERNAL_ID_PATHS:
        value = ids.get(payload_key)
        if not value:
            continue
        if id_type == "wikidata":
            value = normalize_wikidata_qid(str(value))
        matches = await ror.organizations.by_external_id(str(value), id_type=id_type)
        if matches:
            return matches
    openalex_ror = ids.get("ror")
    if openalex_ror:
        try:
            return [await ror.organizations.get(str(openalex_ror))]
        except NotFoundError:
            return None
    return None


async def _by_exact_name(ror: RorClient, name: str) -> list[Any]:
    """ROR organizations whose label-rank name equals the publisher name
    after normalization; the first search page is enough for an exact
    match candidate."""
    hits = await ror.organizations.search(query=name)
    wanted = normalize_name(name)
    return [
        org
        for org in (hits.results or [])
        if any(normalize_name(candidate) == wanted for candidate in org_names(org))
    ]


async def harvest_publisher_ror(
    session: AsyncSession, *, limit: int | None = None
) -> dict[str, Any]:
    """Match every publisher without a ror_id; returns run stats."""
    settings = get_settings()
    stats: dict[str, Any] = {
        "selected": 0,
        "external_id_matched": 0,
        "ambiguous_skipped": 0,
        "name_candidates": 0,
        "no_match": 0,
        "failed": 0,
    }

    async def body(ingest: Any) -> dict[str, Any]:
        stmt = select(Publisher).where(Publisher.ror_id.is_(None)).order_by(Publisher.id)
        if limit is not None:
            stmt = stmt.limit(limit)
        publishers = list((await session.execute(stmt)).scalars())
        stats["selected"] = len(publishers)
        if not publishers:
            return stats
        # Canonical OpenAlex publisher id per publisher name, from the
        # lineage cache; names without a cached lineage have no payload
        # and fall through to the name path.
        name_to_id = {
            row.canonical_name: row.openalex_id
            for row in (await session.execute(select(OpenalexPublisher))).scalars()
            if row.canonical_name
        }
        openalex_ids = sorted(
            {
                name_to_id[p.name]
                for p in publishers
                if p.name in name_to_id and name_to_id[p.name].startswith("P")
            }
        )
        payloads: dict[str, dict[str, Any] | None] = {}
        # The publisher batch lookups are pipe-filter (list-class, priced):
        # stop cleanly at the budget reserve, the name path stays free.
        if openalex_ids and await openalex_budget_ok("publisher-ror", stats):
            client_kwargs: dict[str, Any] = {}
            if settings.openalex_api_key:
                client_kwargs["api_key"] = settings.openalex_api_key
            async with OpenAlexClient(**client_kwargs) as oa:
                payloads = await _payloads(oa, openalex_ids)
        ror_kwargs: dict[str, Any] = {"mailto": settings.contact_email or None}
        if settings.ror_client_id:
            ror_kwargs["client_id"] = settings.ror_client_id
        async with RorClient(**ror_kwargs) as ror:
            for i, publisher in enumerate(publishers):
                try:
                    await _match_one(session, ror, publisher, payloads, name_to_id, stats)
                except Exception as exc:
                    stats["failed"] += 1
                    logger.warning("publisher_ror: %s failed: %s", publisher.name, exc)
                if i % 25 == 24:
                    await ingest.commit()
            await ingest.commit()
        return stats

    return await run_harvest(SOURCE, ENTITY, "missing", {"limit": limit}, body, session)


async def _match_one(
    session: AsyncSession,
    ror: RorClient,
    publisher: Publisher,
    payloads: dict[str, dict[str, Any] | None],
    name_to_id: dict[str, str],
    stats: dict[str, Any],
) -> None:
    """Resolve one publisher; writes only unambiguous external-id matches."""
    openalex_id = name_to_id.get(publisher.name, "")
    ids = (payloads.get(openalex_id) or {}).get("ids") or {}
    matches = await _by_external_ids(ror, ids)
    if matches is not None:
        if len(matches) != 1:
            stats["ambiguous_skipped"] += 1
            logger.info(
                "publisher_ror: %s: %d organizations share the OpenAlex registry ids, skipped",
                publisher.name,
                len(matches),
            )
            return
        _write_match(publisher, matches[0])
        stats["external_id_matched"] += 1
        return
    candidates = await _by_exact_name(ror, publisher.name)
    if not candidates:
        stats["no_match"] += 1
        return
    if len(candidates) != 1:
        stats["ambiguous_skipped"] += 1
        logger.info(
            "publisher_ror: %s: %d exact-name candidates, skipped: %s",
            publisher.name,
            len(candidates),
            sorted({org.id for org in candidates}),
        )
        return
    # A single exact normalized-name hit is a candidate for a person to
    # review, not a fact. No admin review flow exists yet, so the
    # candidate is logged and the row stays without a link.
    stats["name_candidates"] += 1
    logger.info(
        "publisher_ror: %s: name-match candidate %s needs review, not written",
        publisher.name,
        candidates[0].id,
    )


def _write_match(publisher: Publisher, org: Any) -> None:
    """Store the confirmed ROR link plus the record facts the page shows."""
    location = org.locations[0].geonames_details if org.locations else None
    publisher.ror_id = normalize_ror_id(org)
    publisher.ror_match_method = "external_id"
    publisher.ror_matched_at = datetime.now(UTC)
    publisher.ror_country_code = getattr(location, "country_code", None)
    publisher.ror_country_name = getattr(location, "country_name", None)
    publisher.ror_types = list(org.types or []) or None


def normalize_ror_id(org: Any) -> str | None:
    """The ROR record URL, or None when the record carries no id."""
    if not org.id:
        return None
    bare = normalize_ror(str(org.id))
    return f"https://ror.org/{bare}" if bare else None
