"""people.utwente.nl profile harvest: match authors, scrape, gap-fill.

Fetching and parsing live in :mod:`websources.peopleutwente` (stage 4
of docs/plans/web-sources-apis.md); this module owns the matching and
the storage side: it name-gates the tiles with the shared name keys,
verifies candidates against the author's pure uuid, and writes the
people rows, org edges and identity rows.

For each author of the institution the directory's own JSON-RPC search
is queried (the same call its search UI makes; no cookie wall), the
result tiles are name-gated, and the best candidates' profile pages are
scraped. The decisive signal is the profile's public Pure portal link:
research.utwente.nl/en/persons/<pure uuid> — when that uuid equals the
author's pure uuid the match is verified outright ('matched', served on
the author page). A same-named page whose portal uuid differs belongs to
someone else ('missed'). A name-gated page without a portal link cannot
be verified and lands as 'candidate' for admin review via
author_identities source='people'.

Scraped orgs of matched profiles are resolved onto pure_orgs into
people_utwente_person_orgs — gap-fill evidence only (the
pure_person_orgs contract): derive consults it through dedicated arms
after native CERIF resolution and never overrides a native result.

Portrait bytes (the tile is the only place the URL appears without a
detail fetch) are downloaded for matched/candidate rows only:
*.utwente.nl over https, ≤1 MB, magic-byte sniffed PNG/JPEG/AVIF — the
directory serves AVIF only (no content negotiation; probed 2026-10-02
in ea-cli-refactor, re-verified live 2026-11-09).

Idempotent: authors with any people row are skipped (--retry-missed
re-attempts missed rows, --refresh re-attempts all); candidate identity
rows never overwrite admin decisions.
"""

import asyncio
import logging
import re
from datetime import UTC
from typing import Any

import httpx
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from websources.core import AccessBlockedError, SourceChangedError
from websources.peopleutwente import (
    PersonProfile,
    PersonTile,
    fetch_photo,
    fetch_profile,
    portal_uuid,
    rpc_search,
)

from ..ingest import IngestSession
from ..models import (
    Author,
    AuthorIdentity,
    Institution,
    PeopleUtwentePerson,
    PeopleUtwentePersonOrg,
)
from .name_keys import match_org_name, name_key, org_bare_key, person_name_key, person_name_keys
from .org_closure import load_org_tree

logger = logging.getLogger(__name__)

#: Tile-title parenthesis pattern per the directory's SearchPersons
#: fragment ("Jong, J.J. de (Jan)").
_PARENS_RE = re.compile(r"\([^)]*\)")

#: Dutch name particles dropped before initials comparison (tile and
#: author names disagree on particle casing only).
_PARTICLES = frozenset({"de", "van", "den", "der", "het", "ter", "te", "ten", "van het"})

#: Name-gated candidates whose detail pages may be fetched per author.
MAX_DETAIL_FETCHES = 5

#: Author pipelines kept in flight (search + profile fetches + portrait
#: share one slot each). ea-cli-refactor hammers the same endpoint at
#: 20 concurrent requests by default; this matches that proven rate.
CONCURRENCY = 20


# ── Name match keys (harvest-side: journal_browser.harvest.name_keys
# ── must stay importable here, and websources cannot import it) ───────────


def tile_clean_name(raw: str) -> str:
    """Tile title "Jong, J.J. de (Jan)" → match key "jj de jong":
    parenthesized common name stripped, "Last, First" reordered, then the
    shared person name_key (folded, punct → space, lowercased)."""
    name = _PARENS_RE.sub("", raw).strip()
    if "," in name:
        parts = name.split(",")
        name = " ".join(part.strip() for part in reversed(parts) if part.strip())
    return person_name_key(name)


def tile_common_name(raw: str) -> str | None:
    """The parenthesized common name "Jan" from a tile title, or None."""
    match = re.search(r"\(([^)]+)\)", raw)
    return match.group(1).strip().casefold() if match else None


def _initials_key(key: str) -> tuple[str, str]:
    """(given-name initials, surname) after dropping particles.

    person_name_key keeps initials as single-char tokens ("J.J. de" →
    "j j de jong"), so given-name initials are the first letters of every
    token before the surname: "j j de jong" → ("jj", "jong"), "jan de
    jong" → ("j", "jong"), "a h boekhout" → ("ah", "boekhout")."""
    tokens = [t for t in key.split() if t not in _PARTICLES]
    if not tokens:
        return "", ""
    surname = tokens[-1]
    return "".join(t[0] for t in tokens[:-1]), surname


def name_match_tier(author_key: str, author_reversed_key: str, tile: dict[str, Any]) -> int:
    """0 = no name match, 1 = initials-compatible, 2 = exact key match.

    Initials tier: particle-stripped surname tails equal and the initials
    strings equal or the author's a prefix of the tile's (tiles may carry
    middle initials the roster name lacks). The parenthesized common name
    ("Jong, J.J. de (Jan)") must equal the author's first given token
    when the tile carries initials — "jj" alone would match any J.
    """
    tile_key = str(tile.get("name_clean") or "")
    if not tile_key:
        return 0
    if tile_key in (author_key, author_reversed_key):
        return 2
    tile_initials, tile_surname = _initials_key(tile_key)
    for key in (author_key, author_reversed_key):
        init, surname = _initials_key(key)
        if not surname or tile_surname != surname:
            continue
        # Tiles may carry middle initials the roster name lacks: the
        # author's given initials must equal the tile's or be its prefix.
        if tile_initials == init or (init and tile_initials.startswith(init)):
            common = tile.get("common_name")
            if common and init != tile_initials:
                # Initials differ beyond the author's name: only accept
                # when the tile's common name ("Jong, J.J. de (Jan)")
                # names the author's first given token.
                first = author_key.split()[0] if author_key else ""
                if common != first:
                    continue
            return 1
    return 0


# ── Harvest ────────────────────────────────────────────────────────────────


def resolve_org_uuids(
    orgs: list[dict[str, str]],
    org_candidates: dict[str, list[str]],
    org_candidates_bare: dict[str, list[str]],
    org_aliases: dict[str, str],
) -> dict[str, str]:
    """Scraped org name → pure_org uuid (unique matches only):
    curated alias → org-tree name_key → prefix-stripped fallback."""
    resolved: dict[str, str] = {}
    for org in orgs:
        name = (org.get("name") or "").strip()
        if not name:
            continue
        uuids = match_org_name(name, org_aliases, org_candidates, org_candidates_bare)
        if len(uuids) == 1:
            resolved[name] = uuids[0]
    return resolved


async def harvest_people_utwente(
    session: AsyncSession,
    institution: Institution,
    *,
    ingest: IngestSession,
    limit: int | None = None,
    retry_missed: bool = False,
    refresh: bool = False,
    confirmed_only: bool = False,
    concurrency: int = CONCURRENCY,
    dry_run: bool = False,
) -> dict[str, int]:
    """Walk the author roster, resolve people.utwente.nl profiles.

    Returns per-outcome stats (searched / matched / candidate / missed /
    photos / org_edges / identity_rows / skipped / errors)."""
    stats = {
        "searched": 0,
        "matched": 0,
        "candidate": 0,
        "missed": 0,
        "photos": 0,
        "org_edges": 0,
        "identity_rows": 0,
        "skipped": 0,
        "errors": 0,
    }

    # Author pool: existing people rows gate re-runs.
    existing = {
        row.person_uuid: row
        for row in (
            await session.execute(
                select(PeopleUtwentePerson).where(
                    PeopleUtwentePerson.institution_id == institution.id
                )
            )
        ).scalars()
    }
    pool: list[Author] = []
    for row in (
        await session.execute(
            select(Author)
            .where(Author.institution_id == institution.id)
            .order_by(Author.confirmed.desc(), Author.n_works.desc(), Author.pure_uuid)
        )
    ).scalars():
        prior = existing.get(row.pure_uuid)
        if prior is not None and not ((retry_missed and prior.status == "missed") or refresh):
            stats["skipped"] += 1
            continue
        if confirmed_only and not row.confirmed:
            # people.utwente.nl lists employees; the unconfirmed tail of
            # the roster is mostly external co-authors. Leave it out
            # unless the caller asks for the full sweep.
            continue
        pool.append(row)
        if limit is not None and len(pool) >= limit:
            break

    if not pool:
        return stats

    # Org resolution indexes (the portal-bind pattern: name_key exact,
    # prefix-stripped fallback, curated aliases pass-through).
    tree = await load_org_tree(session, institution)
    org_candidates: dict[str, list[str]] = {}
    org_candidates_bare: dict[str, list[str]] = {}
    for uuid, org in tree.orgs.items():
        org_candidates.setdefault(name_key(org.name), []).append(uuid)
        org_candidates_bare.setdefault(org_bare_key(org.name), []).append(uuid)
    org_aliases: dict[str, str] = {}

    async with httpx.AsyncClient(timeout=30) as client:
        semaphore = asyncio.Semaphore(concurrency)

        async def _worker(author: Author) -> tuple[Author, dict[str, Any] | None]:
            # HTTP only (search, profile fetches, portrait): the AsyncClient
            # is concurrent-safe; the shared AsyncSession is not, so every
            # DB write stays in the sequential store loop below.
            async with semaphore:
                try:
                    return author, await _resolve_author(client, author)
                except (AccessBlockedError, SourceChangedError):
                    raise
                except Exception as exc:
                    stats["errors"] += 1
                    logger.exception("people-utwente: author %s failed: %s", author.pure_uuid, exc)
                    return author, None

        stored = 0
        tasks = [asyncio.create_task(_worker(author)) for author in pool]
        try:
            for coro in asyncio.as_completed(tasks):
                author, outcome = await coro
                stats["searched"] += 1
                if outcome is None:
                    continue
                if not dry_run:
                    try:
                        async with session.begin_nested():
                            await _store_outcome(
                                session,
                                institution,
                                author,
                                outcome,
                                existing.get(author.pure_uuid),
                                refresh=refresh,
                                stats=stats,
                                org_candidates=org_candidates,
                                org_candidates_bare=org_candidates_bare,
                                org_aliases=org_aliases,
                                ingest=ingest,
                            )
                    except Exception:
                        # One bad outcome must not kill the run: the savepoint
                        # rolled back only that author's writes, so carry on.
                        stats["errors"] += 1
                        logger.exception("people-utwente: storing %s failed", author.pure_uuid)
                        continue
                    stored += 1
                    # Batched commit every 50 stored outcomes: a crash loses
                    # at most the last 50, and the run never holds an
                    # hours-long open transaction on the live db.
                    if stored % 50 == 0:
                        await ingest.commit()
                        logger.info(
                            "people-utwente: %d/%d (matched=%d candidate=%d missed=%d errors=%d)",
                            stored,
                            len(pool),
                            stats["matched"],
                            stats["candidate"],
                            stats["missed"],
                            stats["errors"],
                        )
                else:
                    stats[outcome["status"]] += 1
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    return stats


def _tile_dict(tile: PersonTile) -> dict[str, Any]:
    return {
        **tile.to_dict(),
        "name_clean": tile_clean_name(tile.name),
        "common_name": tile_common_name(tile.name),
    }


async def _resolve_author(client: httpx.AsyncClient, author: Author) -> dict[str, Any]:
    """Search + verify one author. Outcome dict: status
    (matched/candidate/missed), profile (when a page was scraped),
    tier (2 exact / 1 initials), reason (misses), candidates_seen."""
    author_key, author_reversed = person_name_keys(author.name)
    raw_tiles = await rpc_search(client, author.name)
    # Match keys are harvest-side (websources.peopleutwente returns page
    # facts only).
    tiles = [_tile_dict(tile) for tile in raw_tiles]
    if not tiles:
        return {"status": "missed", "profile": None, "tier": 0, "reason": "no_candidates"}

    ranked = sorted(
        (tile for tile in tiles if (tier := name_match_tier(author_key, author_reversed, tile))),
        key=lambda tile: -name_match_tier(author_key, author_reversed, tile),
    )
    if not ranked:
        return {"status": "missed", "profile": None, "tier": 0, "reason": "name_gate"}

    # Verify candidates in tier order; a portal uuid that differs from
    # the author's pure uuid disqualifies that candidate (someone else).
    best_unverified: tuple[int, dict[str, Any], dict[str, Any]] | None = None
    mismatch_seen = False
    for tile in ranked[:MAX_DETAIL_FETCHES]:
        parsed_profile: PersonProfile | None = await fetch_profile(client, tile)
        if parsed_profile is None:
            continue
        profile = parsed_profile.to_dict()
        uuid = portal_uuid(profile["portal_person_url"])
        if uuid is None:
            if (
                best_unverified is None
                or name_match_tier(author_key, author_reversed, tile) > best_unverified[0]
            ):
                best_unverified = (
                    name_match_tier(author_key, author_reversed, tile),
                    tile,
                    profile,
                )
            continue
        if uuid.lower() == author.pure_uuid.lower():
            return await _outcome_with_photo(
                client,
                {
                    "status": "matched",
                    "profile": profile,
                    "tier": name_match_tier(author_key, author_reversed, tile),
                    "reason": None,
                },
            )
        mismatch_seen = True

    if best_unverified is not None:
        tier, tile, profile = best_unverified
        return await _outcome_with_photo(
            client,
            {
                "status": "candidate",
                "profile": profile,
                "tier": tier,
                "reason": "no_portal_link",
            },
        )
    return {
        "status": "missed",
        "profile": None,
        "tier": 0,
        "reason": "uuid_mismatch" if mismatch_seen else "fetch_failed",
    }


async def _outcome_with_photo(client: httpx.AsyncClient, outcome: dict[str, Any]) -> dict[str, Any]:
    """Fetch the portrait alongside the profile (HTTP stays in the
    worker; the store phase is DB only). Served rows only: matched and
    candidate outcomes carry a profile, misses never reach here."""
    outcome["photo"] = None
    photo_url = (outcome.get("profile") or {}).get("photo_url")
    if photo_url:
        outcome["photo"] = await fetch_photo(client, photo_url)
    return outcome


async def _store_outcome(
    session: AsyncSession,
    institution: Institution,
    author: Author,
    outcome: dict[str, Any],
    prior: PeopleUtwentePerson | None,
    *,
    refresh: bool,
    stats: dict[str, int],
    org_candidates: dict[str, list[str]],
    org_candidates_bare: dict[str, list[str]],
    org_aliases: dict[str, str],
    ingest: IngestSession,
) -> None:
    """Persist one outcome: the people row, matched-org edges, the
    candidate identity row, and the verbatim profile in source_records."""
    from datetime import datetime

    status = outcome["status"]
    profile = outcome["profile"]
    stats[status] += 1

    row = prior or PeopleUtwentePerson(institution_id=institution.id, person_uuid=author.pure_uuid)
    row.status = status
    row.slug = profile["slug"] if profile else None
    if row.slug is not None:
        # Homonyms happen: two roster authors can match the same people
        # page (a fuzzy-name candidate whose page has no portal link).
        # The (institution, slug) unique constraint allows one claim; a
        # second author stores the same profile data slug-less.
        slug_owner = await session.scalar(
            select(PeopleUtwentePerson.person_uuid).where(
                PeopleUtwentePerson.institution_id == institution.id,
                PeopleUtwentePerson.slug == row.slug,
                PeopleUtwentePerson.person_uuid != author.pure_uuid,
            )
        )
        if slug_owner is not None:
            logger.warning(
                "people-utwente: slug %s already claimed by %s; storing %s without slug",
                row.slug,
                slug_owner,
                author.pure_uuid,
            )
            row.slug = None
    row.canonical_name = profile["canonical_name"] if profile else None
    row.email = profile["email"] if profile else None
    row.orgs = profile["orgs"] if profile else []
    row.faculty_abbr = profile["faculty_abbr"] if profile else None
    row.portal_person_url = profile["portal_person_url"] if profile else None
    row.photo_url = profile["photo_url"] if profile else None
    row.match_method = (
        "uuid" if status == "matched" else ("name" if status == "candidate" else None)
    )
    row.match_confidence = 1.0 if status == "matched" else (0.9 if status == "candidate" else None)
    row.reason = outcome.get("reason")
    row.synced_at = datetime.now(UTC)

    # Photo bytes arrive with the outcome (fetched in the worker); store
    # them when new or on --refresh.
    photo = outcome.get("photo")
    if photo is not None and (refresh or row.photo_bytes is None):
        row.photo_bytes, row.photo_media_type = photo
        stats["photos"] += 1

    session.add(row)

    if profile:
        await ingest.ingest_records([(profile["slug"], {**profile, "status": status})])

    if status == "matched" and profile:
        resolved = resolve_org_uuids(
            profile["orgs"], org_candidates, org_candidates_bare, org_aliases
        )
        await session.execute(
            delete(PeopleUtwentePersonOrg).where(
                PeopleUtwentePersonOrg.institution_id == institution.id,
                PeopleUtwentePersonOrg.person_uuid == author.pure_uuid,
            )
        )
        for org_name, org_uuid in resolved.items():
            abbr = next((o.get("abbr") for o in profile["orgs"] if o.get("name") == org_name), None)
            session.add(
                PeopleUtwentePersonOrg(
                    institution_id=institution.id,
                    person_uuid=author.pure_uuid,
                    org_uuid=org_uuid,
                    people_slug=profile["slug"],
                    org_abbr=abbr,
                )
            )
        stats["org_edges"] += len(resolved)

    if status == "candidate":
        # Admin-review row; never overwrite an admin decision
        # (confirmed/rejected rows are sticky across runs).
        identity = await session.scalar(
            select(AuthorIdentity).where(
                AuthorIdentity.institution_id == institution.id,
                AuthorIdentity.author_pure_uuid == author.pure_uuid,
                AuthorIdentity.source == "people",
                AuthorIdentity.external_id == profile["slug"],  # type: ignore[union-attr]
            )
        )
        if identity is None:
            session.add(
                AuthorIdentity(
                    institution_id=institution.id,
                    author_pure_uuid=author.pure_uuid,
                    source="people",
                    external_id=profile["slug"],
                    status="candidate",
                    method="name" if outcome["tier"] == 2 else "initials",
                    confidence=row.match_confidence,
                    evidence={
                        "canonical_name": profile["canonical_name"],
                        "portal_person_url": profile["portal_person_url"],
                        "org_abbrs": [o.get("abbr") for o in profile["orgs"] if o.get("abbr")],
                    },
                )
            )
            stats["identity_rows"] += 1
        elif identity.status == "candidate":
            identity.evidence = {
                "canonical_name": profile["canonical_name"],
                "portal_person_url": profile["portal_person_url"],
                "org_abbrs": [o.get("abbr") for o in profile["orgs"] if o.get("abbr")],
            }
