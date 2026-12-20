"""ORCID public-API evidence for authors (jobs/harvest_author_orcid.py).

Three arms over bibliofabric.orcid's OrcidClient, paced by the client's
own settings (4 requests per second, mailto polite pool through
settings.contact_email, optional registered-client token through
JB_ORCID_API_TOKEN):

Works + employments for authors with a stored ORCID. The raw sections
land in source_records (source 'orcid', entity 'person'); the DOI
matches against the institution's works go to author_orcid_works, the
employment affiliations (with ROR ids where ORCID disambiguated one) to
author_orcid_employments, and the counts plus the TTL stamp to
author_orcid_records. fetched_at older than orcid_refresh_days re-reads
an author, so a nightly pass reads at most stale_count / ttl_days
authors and never approaches the keyless 25,000 reads/day quota.

Discovery for authors without an ORCID. records.expanded_search runs
one given/family name query per author (the affiliation: field answered
HTTP 500 in the 2026-11-30 probe, so verification runs through
employments instead). Every hit lands as a candidate row in
author_orcid_candidates and as an author_identities row with
source='orcid' for the admin review queue. A name match never confirms
an identity: the storage constraint pins the candidate and an admin
decides. A candidate whose employments carry the institution's own ROR
gets ror_verified, which is stronger evidence but still not a
confirmation.

The identity cascade reads the landed work matches as its orcid-works
rung (harvest/author_ids.py); this module never writes identity
verdicts from its own matching.

Idempotent: per-author state is full-replaced, discovery candidates are
upserted, and admin decisions on identity rows stay sticky.
"""

import logging
import re
import time
from datetime import UTC, datetime, timedelta
from typing import Any

from bibliocanon.person_match import bare_orcid, decompose_person_name
from bibliofabric.orcid import OrcidClient
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..identifiers import normalize_doi, normalize_ror
from ..ingest import IngestSession
from ..models import (
    Author,
    AuthorIdentity,
    AuthorOrcidCandidate,
    AuthorOrcidEmployment,
    AuthorOrcidRecord,
    AuthorOrcidWork,
    Institution,
    Work,
)
from .common import run_harvest

logger = logging.getLogger(__name__)

SOURCE = "orcid"
_ORCID_RE = re.compile(r"^\d{4}-\d{4}-\d{4}-\d{3}[\dX]$", re.IGNORECASE)


def _valid_orcid(orcid: str) -> bool:
    """Shape + ISO 7064 MOD 11-2 checksum of a hyphenated ORCID iD, so a
    typo in a stored orcid never reaches the API as a real lookup. The
    check character X is case-insensitive: bare_orcid() lower-cases every
    stored iD, so about one in eleven arrives ending in "x"."""
    if not _ORCID_RE.match(orcid):
        return False
    digits = orcid.replace("-", "").upper()
    total = 0
    for ch in digits[:-1]:
        total = (total + int(ch)) * 2
    expected = (12 - (total % 11)) % 11
    last = digits[-1]
    return expected == (10 if last == "X" else int(last))


#: Authors fetched (and committed) per batch, mirroring the other
#: per-entity harvests: a crash loses at most the last batch.
COMMIT_CHUNK = 50
#: Expanded-search page size: bounded by the per-author candidate cap
#: plus headroom for the ranking the cap then applies.
SEARCH_PAGE_SIZE = 10


def works_dois(works: Any) -> list[tuple[int | None, str, str | None]]:
    """(put_code, normalized DOI, title) of every DOI-carrying work
    summary in a works section. The summaries are typed models; an
    entry without a usable DOI is skipped (the raw record keeps it)."""
    out: list[tuple[int | None, str, str | None]] = []
    for group in getattr(works, "group", None) or []:
        for summary in getattr(group, "work_summary", None) or []:
            doi: str | None = None
            for ext in getattr(summary.external_ids, "external_id", None) or []:
                if (ext.type or "").lower() != "doi":
                    continue
                doi = normalize_doi(ext.value)
                if doi:
                    break
            if not doi:
                continue
            title = summary.title.title.text if summary.title is not None else None
            out.append((summary.put_code, doi, title))
    return out


def employment_entries(section: Any) -> list[dict[str, Any]]:
    """The raw employment summary dicts of an employments section.

    The client models keep these as plain dicts (one key per summary
    kind), so this reads the wire shape directly instead of guessing
    which alias the client picked."""
    out: list[dict[str, Any]] = []
    for group in getattr(section, "affiliation_group", None) or []:
        for wrapper in getattr(group, "summaries", None) or []:
            if not isinstance(wrapper, dict):
                continue
            entry = wrapper.get("employment-summary")
            if entry is None:
                entry = next((v for v in wrapper.values() if isinstance(v, dict)), None)
            if isinstance(entry, dict):
                out.append(entry)
    return out


def _fuzzy_date(raw: Any) -> str | None:
    """'2020', '2020-06', or '2020-06-01' from a wire fuzzy date dict."""
    if not isinstance(raw, dict):
        return None
    parts: list[str] = []
    for key in ("year", "month", "day"):
        value = (raw.get(key) or {}).get("value")
        if not value:
            break
        parts.append(str(value))
    return "-".join(parts) or None


def employment_rows(
    institution_id: int, author_pure_uuid: str, entries: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """author_orcid_employments rows for one author's raw entries."""
    rows: list[dict[str, Any]] = []
    for index, entry in enumerate(entries):
        org = entry.get("organization") or {}
        if not org.get("name"):
            continue
        disambig = org.get("disambiguated-organization") or {}
        ror = (
            normalize_ror(disambig.get("disambiguated-organization-identifier"))
            if (disambig.get("disambiguation-source") or "").upper() == "ROR"
            else None
        )
        put_code = entry.get("put-code")
        rows.append(
            {
                "institution_id": institution_id,
                "author_pure_uuid": author_pure_uuid,
                "entry_index": index,
                "put_code": put_code if isinstance(put_code, int) else None,
                "org_name": org["name"],
                "org_ror": ror,
                "department_name": entry.get("department-name") or None,
                "role_title": entry.get("role-title") or None,
                "start_date": _fuzzy_date(entry.get("start-date")),
                "end_date": _fuzzy_date(entry.get("end-date")),
                "payload": entry,
            }
        )
    return rows


async def _work_uuids_by_doi(
    session: AsyncSession, institution_id: int, dois: set[str]
) -> dict[str, str]:
    """Local work uuid per DOI for the given DOIs (active works only)."""
    if not dois:
        return {}
    stmt = select(Work.pure_uuid, Work.doi_normalized).where(
        Work.institution_id == institution_id,
        Work.retired_at.is_(None),
        Work.doi_normalized.in_(dois),
    )
    return {doi: uuid for uuid, doi in (await session.execute(stmt)).all() if doi}


async def sync_author(
    client: OrcidClient,
    session: AsyncSession,
    ingest: IngestSession,
    institution: Institution,
    author: Author,
) -> dict[str, Any]:
    """Fetch + land one author's ORCID works and employments.

    A failed section read marks the record row 'error' (the TTL retries
    it next window) instead of failing the run."""
    orcid = bare_orcid(author.orcid or "")
    if not orcid or not _valid_orcid(orcid):
        # A malformed stored ORCID must not kill the whole nightly run.
        logger.warning(
            "orcid: skipping %s: stored value %r is not a valid ORCID",
            author.pure_uuid,
            author.orcid,
        )
        return {
            "orcid": orcid or "",
            "works_total": 0,
            "works_matched": 0,
            "employments": 0,
            "fetch_error": "invalid stored orcid",
        }
    iid = institution.id
    works = None
    employments = None
    error: str | None = None
    try:
        works = await client.activities.works(orcid)
        employments = await client.activities.employments(orcid)
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"[:200]
        logger.warning("orcid: fetch failed for %s (%s): %s", author.pure_uuid, orcid, error)
    matches = works_dois(works) if works is not None else []
    by_doi = await _work_uuids_by_doi(session, iid, {doi for _pc, doi, _t in matches})
    groups = getattr(works, "group", None) or []
    stats = {
        "orcid": orcid,
        "works_total": len(groups),
        "works_matched": 0,
        "employments": 0,
        "fetch_error": error,
    }
    if error is not None:
        # A transient fetch failure keeps the previous evidence tables:
        # full-replace only runs on a successful read, so the cascade
        # and the author page keep the last good data until the TTL
        # retries. Only the record row flips to 'error'.
        await session.merge(
            AuthorOrcidRecord(
                institution_id=iid,
                author_pure_uuid=author.pure_uuid,
                orcid=orcid,
                works_total=0,
                works_matched=0,
                status="error",
                reason=error,
            )
        )
        return stats
    # Full-replace per author: matches and affiliations that a changed
    # ORCID record no longer claims vanish with this run.
    for table in (AuthorOrcidWork, AuthorOrcidEmployment):
        await session.execute(
            delete(table).where(
                table.institution_id == iid, table.author_pure_uuid == author.pure_uuid
            )
        )
    work_rows = []
    seen: set[str] = set()
    for put_code, doi, title in matches:
        uuid = by_doi.get(doi)
        if uuid is None or uuid in seen:
            continue
        seen.add(uuid)
        work_rows.append(
            {
                "institution_id": iid,
                "author_pure_uuid": author.pure_uuid,
                "work_pure_uuid": uuid,
                "doi_normalized": doi,
                "orcid_put_code": put_code,
                "orcid_title": title,
            }
        )
    stats["works_matched"] = len(work_rows)
    emp_rows = employment_rows(iid, author.pure_uuid, employment_entries(employments))
    stats["employments"] = len(emp_rows)
    session.add_all([AuthorOrcidWork(**row) for row in work_rows])
    session.add_all([AuthorOrcidEmployment(**row) for row in emp_rows])
    await session.merge(
        AuthorOrcidRecord(
            institution_id=iid,
            author_pure_uuid=author.pure_uuid,
            orcid=orcid,
            works_total=stats["works_total"],
            works_matched=stats["works_matched"],
            status="empty" if not groups else "ok",
        )
    )
    await ingest.ingest_record(
        orcid,
        {
            "orcid": orcid,
            "author_pure_uuid": author.pure_uuid,
            "works": works.model_dump(mode="json") if works is not None else None,
            "employments": (
                employments.model_dump(mode="json") if employments is not None else None
            ),
            "fetched_at": datetime.now(UTC).isoformat(),
        },
    )
    return stats


#: An author whose last read failed (quota, outage) is retried after this,
#: not after the full refresh window.
ERROR_RETRY = timedelta(days=1)


async def _stale_orcid_authors(
    session: AsyncSession, institution: Institution, *, ttl: timedelta, refresh: bool
) -> list[Author]:
    """Authors with a stored ORCID whose record is absent, older than the
    TTL, or an error older than ERROR_RETRY: never-read authors first,
    then the oldest reads, uuid order within each."""
    now = datetime.now(UTC)
    stmt = (
        select(Author)
        .outerjoin(
            AuthorOrcidRecord,
            (AuthorOrcidRecord.institution_id == Author.institution_id)
            & (AuthorOrcidRecord.author_pure_uuid == Author.pure_uuid),
        )
        .where(
            Author.institution_id == institution.id,
            Author.orcid.isnot(None),
        )
    )
    if not refresh:
        stmt = stmt.where(
            AuthorOrcidRecord.fetched_at.is_(None)
            | (AuthorOrcidRecord.fetched_at < now - ttl)
            | (
                (AuthorOrcidRecord.status == "error")
                & (AuthorOrcidRecord.fetched_at < now - ERROR_RETRY)
            )
        )
    stmt = stmt.order_by(AuthorOrcidRecord.fetched_at.asc().nulls_first(), Author.pure_uuid)
    rows = (await session.execute(stmt)).scalars().unique().all()
    return list(rows)


def _rotating_slice(rows: list[Any], budget: int, *, day_ordinal: int | None = None) -> list[Any]:
    """A budget-sized slice of the ordered rows, rotating by UTC day so
    consecutive runs walk the whole pool instead of its head."""
    if budget <= 0 or not rows:
        return []
    if len(rows) <= budget:
        return list(rows)
    ordinal = day_ordinal if day_ordinal is not None else datetime.now(UTC).date().toordinal()
    offset = (ordinal * budget) % len(rows)
    return (rows[offset:] + rows[:offset])[:budget]


async def _discovery_pool(session: AsyncSession, institution: Institution) -> list[Author]:
    """Authors without an ORCID, no-external-id authors first: those are
    the roster members the discovery exists for."""
    rows = (
        (
            await session.execute(
                select(Author)
                .where(Author.institution_id == institution.id, Author.orcid.is_(None))
                .order_by(Author.pure_uuid)
            )
        )
        .scalars()
        .all()
    )
    return sorted(
        rows,
        key=lambda a: (
            not (a.openalex_author_id or a.openaire_person_id or a.crossref_orcid),
            a.pure_uuid,
        ),
    )


async def _discovery_fresh_uuids(
    session: AsyncSession, institution: Institution, pool: list[Author], ttl: timedelta
) -> set[str]:
    """Pure uuids whose discovery candidates are younger than the TTL.

    One grouped query for the whole institution, filtered by freshness in
    SQL and by the pool in Python: a per-author read would issue one
    SELECT per ORCID-less author, and an IN list of the pool (58,000 uuids
    on the live roster) exceeds asyncpg's 32,767 bind parameters. A search
    that found nothing updates no candidate row, so a no-hit author stays
    due and is re-searched (one cheap request)."""
    if not pool:
        return set()
    cutoff = datetime.now(UTC) - ttl
    rows = await session.execute(
        select(AuthorOrcidCandidate.author_pure_uuid)
        .where(AuthorOrcidCandidate.institution_id == institution.id)
        .group_by(AuthorOrcidCandidate.author_pure_uuid)
        .having(func.max(AuthorOrcidCandidate.updated_at) >= cutoff)
    )
    pool_uuids = {author.pure_uuid for author in pool}
    return {uuid for (uuid,) in rows.all() if uuid in pool_uuids}


async def discover_author_orcid(
    client: OrcidClient,
    session: AsyncSession,
    ingest: IngestSession,
    institution: Institution,
    author: Author,
) -> dict[str, Any]:
    """Run one author's expanded search and land the hits as candidates.

    ROR verification fetches each candidate's employments and sets
    ror_verified when an entry names the institution's own ROR.
    Existing admin decisions (confirmed or rejected identity rows for
    this author) are respected: the search still runs, but the verdict
    rows stay untouched."""
    settings = get_settings()
    max_candidates = max(1, settings.orcid_max_candidates_per_author)
    inst_ror = normalize_ror(institution.ror)
    stats = {"candidates": 0, "ror_verified": 0, "skipped_decided": 0, "no_candidates": 0}
    forms = decompose_person_name(author.name)
    family = " ".join(forms.family)
    if not family:
        return stats
    given = " ".join(forms.given[:2])
    query = f"family-name:{family}"
    if given:
        query += f" AND given-names:{given}"
    try:
        page = await client.records.expanded_search(query=query, page_size=SEARCH_PAGE_SIZE)
    except Exception as exc:
        logger.warning(
            "orcid discovery: search failed for %s (%s): %s",
            author.pure_uuid,
            author.name,
            exc,
        )
        return stats
    hits = list(page.results) if page is not None else []
    if not hits:
        return stats
    decided = {
        status
        for (status,) in (
            await session.execute(
                select(AuthorIdentity.status).where(
                    AuthorIdentity.institution_id == institution.id,
                    AuthorIdentity.author_pure_uuid == author.pure_uuid,
                    AuthorIdentity.source == SOURCE,
                )
            )
        ).all()
    }
    if decided & {"rejected", "confirmed"}:
        stats["skipped_decided"] += 1
        return stats
    for rank, hit in enumerate(hits[:max_candidates], start=1):
        orcid = bare_orcid(hit.orcid_id)
        if not orcid:
            continue
        ror_verified = False
        if inst_ror:
            try:
                employments = await client.activities.employments(orcid)
            except Exception as exc:
                logger.warning("orcid discovery: employments read failed for %s: %s", orcid, exc)
                employments = None
            for entry in employment_entries(employments):
                disambig = (entry.get("organization") or {}).get("disambiguated-organization") or {}
                if (disambig.get("disambiguation-source") or "").upper() == "ROR" and (
                    normalize_ror(disambig.get("disambiguated-organization-identifier")) == inst_ror
                ):
                    ror_verified = True
                    break
        row = await session.scalar(
            select(AuthorOrcidCandidate).where(
                AuthorOrcidCandidate.institution_id == institution.id,
                AuthorOrcidCandidate.author_pure_uuid == author.pure_uuid,
                AuthorOrcidCandidate.orcid == orcid,
            )
        )
        if row is None:
            row = AuthorOrcidCandidate(
                institution_id=institution.id,
                author_pure_uuid=author.pure_uuid,
                orcid=orcid,
            )
            session.add(row)
        row.given_names = hit.given_names
        row.family_names = hit.family_names
        row.ror_verified = ror_verified
        row.institution_names = list(hit.institution_name or [])
        row.search_query = query
        row.result_rank = rank
        row.updated_at = func.now()
        stats["candidates"] += 1
        stats["ror_verified"] += ror_verified
        # Review-queue row: always a candidate, never a confirmation.
        identity = await session.scalar(
            select(AuthorIdentity).where(
                AuthorIdentity.institution_id == institution.id,
                AuthorIdentity.author_pure_uuid == author.pure_uuid,
                AuthorIdentity.source == SOURCE,
                AuthorIdentity.external_id == orcid,
            )
        )
        if identity is None:
            session.add(
                AuthorIdentity(
                    institution_id=institution.id,
                    author_pure_uuid=author.pure_uuid,
                    source=SOURCE,
                    external_id=orcid,
                    status="candidate",
                    method="orcid-search",
                    confidence=0.5,
                    n_works=0,
                    orcid_corroborated=False,
                    evidence={
                        "discovery": True,
                        "query": query,
                        "rank": rank,
                        "ror_verified": ror_verified,
                        "institution_names": list(hit.institution_name or []),
                        "searched_name": hit.family_names
                        and f"{hit.given_names} {hit.family_names}",
                        "author_name": author.name,
                    },
                )
            )
        elif identity.status == "candidate":
            identity.evidence = {
                "discovery": True,
                "query": query,
                "rank": rank,
                "ror_verified": ror_verified,
                "institution_names": list(hit.institution_name or []),
                "author_name": author.name,
            }
            identity.updated_at = func.now()
    await ingest.ingest_record(
        f"search:{author.pure_uuid}",
        {
            "author_pure_uuid": author.pure_uuid,
            "author_name": author.name,
            "query": query,
            "hits": [h.model_dump(mode="json") for h in hits[:max_candidates]],
            "fetched_at": datetime.now(UTC).isoformat(),
        },
    )
    return stats


async def harvest_author_orcid(
    session: AsyncSession,
    institution: Institution,
    *,
    client: OrcidClient | None = None,
    refresh: bool = False,
    discover: bool = True,
) -> dict[str, Any]:
    """Full ORCID pass for one institution: works + employments for the
    TTL-stale ORCID authors, then bounded discovery over the ORCID-less
    roster. Runs through run_harvest, so a crash names itself in the
    run row and everything committed stays."""
    started = time.monotonic()
    settings = get_settings()
    ttl = timedelta(days=settings.orcid_refresh_days)
    stats: dict[str, Any] = {
        "orcid_authors": 0,
        "synced": 0,
        "errors": 0,
        "works_matched": 0,
        "employments": 0,
        "discovery_searched": 0,
        "discovery_candidates": 0,
        "discovery_ror_verified": 0,
        "discovery_skipped": 0,
    }
    discover_on = discover and settings.orcid_discovery_max_authors > 0

    async def body(ingest: IngestSession, orc: OrcidClient) -> dict[str, Any]:
        stale = await _stale_orcid_authors(session, institution, ttl=ttl, refresh=refresh)
        stats["orcid_authors"] = len(stale)
        # The first fill finds every author stale; the cap keeps one run
        # inside the daily read quota and the next run continues.
        stale = stale[: max(settings.orcid_max_authors_per_run, 0)]
        stats["orcid_authors_this_run"] = len(stale)
        for start in range(0, len(stale), COMMIT_CHUNK):
            for author in stale[start : start + COMMIT_CHUNK]:
                line = await sync_author(orc, session, ingest, institution, author)
                stats["synced"] += 1
                stats["works_matched"] += line["works_matched"]
                stats["employments"] += line["employments"]
                if line["fetch_error"]:
                    stats["errors"] += 1
            await ingest.commit()
        if discover_on:
            pool = await _discovery_pool(session, institution)
            fresh = await _discovery_fresh_uuids(session, institution, pool, ttl)
            due = [author for author in pool if author.pure_uuid not in fresh]
            for author in _rotating_slice(due, settings.orcid_discovery_max_authors):
                line = await discover_author_orcid(orc, session, ingest, institution, author)
                stats["discovery_searched"] += 1
                stats["discovery_candidates"] += line["candidates"]
                stats["discovery_ror_verified"] += line["ror_verified"]
                stats["discovery_skipped"] += line["skipped_decided"]
                await ingest.commit()
        return stats

    async def run_pass(orc: OrcidClient) -> dict[str, Any] | None:
        return await run_harvest(
            SOURCE,
            "person",
            f"inst:{institution.code}",
            {"ttl_days": settings.orcid_refresh_days, "discover": discover_on},
            lambda ingest: body(ingest, orc),
            session,
            institution_id=institution.id,
        )

    own_client = client is None
    if own_client:
        token = settings.orcid_api_token.strip() or None
        async with OrcidClient(access_token=token, mailto=settings.contact_email or None) as client:
            stats = await run_pass(client) or stats
    else:
        assert client is not None
        stats = await run_pass(client) or stats
    stats["seconds"] = round(time.monotonic() - started, 1)
    return stats
