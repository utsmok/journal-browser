"""Datasets and software around the institution's research outputs.

Two independent entrypoints:

`harvest_research_outputs` (weekly, per institution) fills
`research_outputs` from records whose creators carry an author's ORCID:
a DataCite search over the institution's name and a Zenodo search over the
same name. The ORCID join is exact — a record without a matching creator
ORCID is dropped, because affiliation text in these sources is free-form
and far too noisy to match on. The payloads land in source_records, the
canonical rows in research_outputs, and every matched author becomes a
research_output_authors row.

`harvest_scholix_links` (nightly, self-gating) asks Scholexplorer for
dataset/software links of institution work DOIs: never-checked works first,
then works whose last check is older than settings.scholix_ttl_days, because
datasets are often deposited long after the paper. It creates the linked
output rows it needs (source "scholix") and the work_research_links edges,
and stamps works.scholix_checked_at. A re-check adds new links and never
removes one. A linked record joins an author's section when one of its
creators carries a confirmed ORCID of an institution author; OpenAIRE's
inferred identifiers (orcid_pending) do not count. Bare DOIs only: a
resolver URL or doi: prefix answers zero links.
"""

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..ingest import IngestSession
from ..models import Author, ResearchOutput, ResearchOutputAuthor, Work, WorkResearchLink
from .common import openaire_client, run_harvest

logger = logging.getLogger(__name__)

ENTITY_TYPE = "dataset"
LINK_ENTITY_TYPE = "link"
#: Records per source per run. The searches are cheap; the cap bounds a
#: single run and keeps idempotent reruns short.
DATACITE_LIMIT = 5000
ZENODO_LIMIT = 5000
#: Links kept per DOI and target type; a paper citing twenty datasets is
#: already a lot.
SCHOLIX_LINK_CAP = 20
#: Works between per-chunk commits.
COMMIT_EVERY = 25
#: Scholexplorer target types the browser shows. The run asks for each
#: type separately: most work DOIs carry dozens or hundreds of citation
#: links to publications, which an unfiltered, capped read would return
#: first. The API answers the type in lower case ("dataset").
LINK_TYPES = ("Dataset", "Software")
LINK_TYPE_NAMES = frozenset(name.lower() for name in LINK_TYPES)


def _contact_email() -> str | None:
    from ..config import get_settings

    return get_settings().contact_email or None


async def _author_orcids(session: AsyncSession, institution_id: int) -> dict[str, str]:
    """orcid -> author pure_uuid for one institution; dashed ORCIDs only."""
    from bibliofabric.ids import normalize_orcid

    rows = (
        await session.execute(
            select(Author.pure_uuid, Author.orcid).where(
                Author.institution_id == institution_id,
                Author.orcid.is_not(None),
            )
        )
    ).all()
    out: dict[str, str] = {}
    for pure_uuid, orcid in rows:
        # orcid is NOT NULL in the query; the guard keeps the type honest.
        if orcid is None:
            continue
        normalized = normalize_orcid(orcid)
        if normalized:
            out[normalized] = pure_uuid
    return out


async def _upsert_output(
    session: AsyncSession,
    *,
    doi: str,
    source: str,
    item_type: str,
    title: str,
    publisher: str | None,
    publication_year: int | None,
    landing_url: str | None,
    creators: list[dict[str, Any]],
) -> None:
    """Insert the output or refresh its display fields.

    The first source that created a row keeps it; item_type moves away from
    "other" when a later source knows better, and otherwise stays.
    """
    from sqlalchemy import case

    await session.execute(
        pg_insert(ResearchOutput)
        .values(
            doi=doi,
            source=source,
            item_type=item_type,
            title=title,
            publisher=publisher,
            publication_year=publication_year,
            landing_url=landing_url,
            creators=creators,
        )
        .on_conflict_do_update(
            index_elements=["doi"],
            set_={
                "title": title,
                "publisher": publisher,
                "publication_year": publication_year,
                "landing_url": landing_url,
                "creators": creators,
                "item_type": case(
                    (ResearchOutput.item_type == "other", item_type),
                    else_=ResearchOutput.item_type,
                ),
            },
        )
    )


def _datacite_creators(record: Any) -> list[dict[str, Any]]:
    """[{name, orcid}] from a DataCite record's creators."""
    creators = []
    for creator in record.creators or []:
        orcid = None
        for identifier in creator.nameIdentifiers or []:
            scheme = (identifier.nameIdentifierScheme or "").lower()
            if scheme == "orcid" and identifier.nameIdentifier:
                orcid = identifier.nameIdentifier
                break
        creators.append({"name": creator.name, "orcid": orcid})
    return creators


def _record_orcids(creators: list[dict[str, Any]]) -> list[str]:
    """Dashed ORCIDs of the creators, deduplicated and normalized."""
    from bibliofabric.ids import normalize_orcid

    out = []
    for creator in creators:
        normalized = normalize_orcid(creator.get("orcid") or "")
        if normalized:
            out.append(normalized)
    return out


def _item_type_datacite(record: Any) -> str:
    general = (record.resource_type or "").lower()
    if general == "dataset":
        return "dataset"
    if general == "software":
        return "software"
    return "other"


def _item_type_zenodo(record: Any) -> str:
    """The legacy Zenodo records API puts the type in resource_type.type
    ("dataset", "software", "publication", ...) and leaves id null; id is
    only a fallback for the newer API shape."""
    type_id = ""
    if record.metadata is not None and record.metadata.resource_type is not None:
        resource_type = record.metadata.resource_type
        type_id = (resource_type.type or resource_type.id or "").lower()
    if type_id == "dataset":
        return "dataset"
    if type_id == "software":
        return "software"
    return "other"


#: Item types the datasets-and-software canon keeps. Papers, slides and
#: posters deposited in Zenodo or DataCite are publications, which the
#: works corpus already covers.
KEPT_ITEM_TYPES = frozenset({"dataset", "software"})


def _zenodo_creators(record: Any) -> list[dict[str, Any]]:
    """[{name, orcid}] from a Zenodo record's metadata."""
    if record.metadata is None:
        return []
    return [
        {"name": creator.name, "orcid": getattr(creator, "orcid", None)}
        for creator in record.metadata.creators or []
    ]


async def _write_author_edges(
    session: AsyncSession,
    *,
    institution_id: int,
    doi: str,
    creators: list[dict[str, Any]],
    orcids: dict[str, str],
) -> int:
    """research_output_authors rows for the institution authors among a
    record's creators, matched on an exact ORCID. Returns the number of
    authors matched."""
    edges = {(orcid, orcids[orcid]) for orcid in _record_orcids(creators) if orcid in orcids}
    for orcid, pure_uuid in sorted(edges):
        await session.execute(
            pg_insert(ResearchOutputAuthor)
            .values(
                institution_id=institution_id,
                output_doi=doi,
                author_pure_uuid=pure_uuid,
                orcid=orcid,
            )
            .on_conflict_do_nothing()
        )
    return len(edges)


def _scholix_creators(target: Any) -> list[dict[str, Any]]:
    """[{name, orcid}] from a Scholexplorer target's creators.

    Only a confirmed orcid identifier counts. OpenAIRE also emits
    orcid_pending, an identifier it inferred from co-authorship, which
    author_ids.openaire_author_orcid keeps out of exact matches too.
    """
    creators = []
    for creator in target.creator or []:
        orcid = None
        for identifier in creator.identifier or []:
            if (identifier.id_scheme or "").lower() == "orcid" and identifier.id_val:
                orcid = identifier.id_val
                break
        creators.append({"name": creator.name, "orcid": orcid})
    return creators


def _publication_year(date_text: str | None) -> int | None:
    if not date_text:
        return None
    try:
        return int(str(date_text)[:4])
    except ValueError:
        return None


async def _matched_rows(
    *,
    session: AsyncSession,
    ingest: IngestSession,
    source: str,
    source_pk: str,
    doi: str,
    payload: dict[str, Any],
    item_type: str,
    title: str | None,
    publisher: str | None,
    year: int | None,
    landing_url: str | None,
    creators: list[dict[str, Any]],
    orcids: dict[str, str],
    stats: dict[str, Any],
) -> None:
    """One candidate record: land the payload, upsert the row when at
    least one creator ORCID belongs to an institution author, and write
    the author edges."""
    await ingest.ingest_record(source_pk, payload)
    stats["scanned"] += 1
    matched_uuids = sorted({orcids[o] for o in _record_orcids(creators) if o in orcids})
    if not matched_uuids or not title:
        return
    if item_type not in KEPT_ITEM_TYPES:
        # A paper, slide deck or poster: the payload stays in
        # source_records, the canon keeps datasets and software only.
        stats["skipped_type"] = stats.get("skipped_type", 0) + 1
        return
    await _upsert_output(
        session,
        doi=doi,
        source=source,
        item_type=item_type,
        title=title,
        publisher=publisher,
        publication_year=year,
        landing_url=landing_url,
        creators=creators,
    )
    await _write_author_edges(
        session,
        institution_id=stats["institution_id"],
        doi=doi,
        creators=creators,
        orcids=orcids,
    )
    stats["kept"] += 1


async def harvest_research_outputs(
    session: AsyncSession, institution_id: int, institution_name: str, limit: int | None = None
) -> dict[str, Any]:
    """DataCite + Zenodo creator-ORCID sweep for one institution."""
    stats = {
        "institution_id": institution_id,
        "datacite": await _datacite_pass(session, institution_id, institution_name, limit),
        "zenodo": await _zenodo_pass(session, institution_id, institution_name, limit),
    }
    await session.commit()
    return stats


async def _datacite_pass(
    session: AsyncSession, institution_id: int, institution_name: str, limit: int | None
) -> dict[str, Any]:
    from bibliofabric.datacite import DataCiteClient, DoiFilters

    async def body(ingest: IngestSession) -> dict[str, Any]:
        s = ingest.session
        stats: dict[str, Any] = {
            "institution_id": institution_id,
            "scanned": 0,
            "kept": 0,
        }
        orcids = await _author_orcids(s, institution_id)
        mailto = _contact_email()
        async with DataCiteClient(mailto=mailto) as client:
            async for record in client.dois.iterate(
                DoiFilters(),
                query=f'"{institution_name}"',
                page_size=100,
                limit=limit or DATACITE_LIMIT,
            ):
                if not record.doi:
                    continue
                from bibliofabric.ids import normalize_doi

                doi = normalize_doi(record.doi)
                creators = _datacite_creators(record)
                await _matched_rows(
                    session=s,
                    ingest=ingest,
                    source="datacite",
                    source_pk=doi,
                    doi=doi,
                    payload=record.model_dump(mode="json"),
                    item_type=_item_type_datacite(record),
                    title=record.title,
                    publisher=_publisher_name(record.publisher),
                    year=record.publicationYear,
                    landing_url=record.url,
                    creators=creators,
                    orcids=orcids,
                    stats=stats,
                )
                if stats["scanned"] % COMMIT_EVERY == 0:
                    await ingest.commit()
        return stats

    return await run_harvest(
        "datacite",
        ENTITY_TYPE,
        "institution",
        {"query": institution_name},
        body,
        session,
        institution_id=institution_id,
    )


def _publisher_name(publisher: Any) -> str | None:
    name = getattr(publisher, "name", None) or publisher
    return str(name) if name else None


async def _zenodo_pass(
    session: AsyncSession, institution_id: int, institution_name: str, limit: int | None
) -> dict[str, Any]:
    from bibliofabric.ids import normalize_doi
    from bibliofabric.zenodo import ZenodoClient

    async def body(ingest: IngestSession) -> dict[str, Any]:
        s = ingest.session
        stats: dict[str, Any] = {
            "institution_id": institution_id,
            "scanned": 0,
            "kept": 0,
        }
        orcids = await _author_orcids(s, institution_id)
        async with ZenodoClient() as client:
            async for record in client.records.iterate(
                query=f'"{institution_name}"',
                page_size=25,
                limit=limit or ZENODO_LIMIT,
            ):
                raw_doi = record.doi
                if record.metadata is not None and record.metadata.doi:
                    raw_doi = raw_doi or record.metadata.doi
                if not raw_doi:
                    continue
                doi = normalize_doi(raw_doi)
                creators = _zenodo_creators(record)
                year = None
                title = record.title
                landing_url = None
                if record.metadata is not None:
                    year = _publication_year(record.metadata.publication_date)
                    title = title or record.metadata.title
                if isinstance(record.links, dict):
                    html = record.links.get("self_html")
                    landing_url = str(html) if html else None
                await _matched_rows(
                    session=s,
                    ingest=ingest,
                    source="zenodo",
                    source_pk=doi,
                    doi=doi,
                    payload=record.model_dump(mode="json"),
                    item_type=_item_type_zenodo(record),
                    title=title,
                    publisher=None,
                    year=year,
                    landing_url=landing_url,
                    creators=creators,
                    orcids=orcids,
                    stats=stats,
                )
                if stats["scanned"] % COMMIT_EVERY == 0:
                    await ingest.commit()
        return stats

    return await run_harvest(
        "zenodo",
        ENTITY_TYPE,
        "institution",
        {"query": institution_name},
        body,
        session,
        institution_id=institution_id,
    )


async def harvest_scholix_links(
    session: AsyncSession, institution_id: int, limit: int | None = None
) -> dict[str, Any]:
    """Scholix links for the institution's works that are due for a check:
    never checked, or last checked longer ago than settings.scholix_ttl_days
    (at most `limit` works, never-checked first, then the oldest check)."""
    settings = get_settings()
    limit = limit or settings.scholix_limit

    async def body(ingest: IngestSession) -> dict[str, Any]:
        s = ingest.session
        now = datetime.now(UTC)
        stale_before = now - timedelta(days=settings.scholix_ttl_days)
        works = list(
            (
                await s.execute(
                    select(Work)
                    .where(
                        Work.institution_id == institution_id,
                        Work.doi_normalized.is_not(None),
                        or_(
                            Work.scholix_checked_at.is_(None),
                            Work.scholix_checked_at < stale_before,
                        ),
                    )
                    # Never-checked works first, then the oldest check, so a
                    # capped run always spends its budget on the most stale.
                    .order_by(Work.scholix_checked_at.asc().nulls_first(), Work.pure_uuid)
                    .limit(limit)
                )
            )
            .scalars()
            .all()
        )
        stats: dict[str, Any] = {
            "institution_id": institution_id,
            "works": len(works),
            "links": 0,
            "targets": 0,
            "without_doi_target": 0,
            "author_edges": 0,
        }
        stored: set[str] = set()
        if not works:
            return stats

        from bibliofabric.openaire import OpenAireClient, ScholixFilters

        orcids = await _author_orcids(s, institution_id)
        async with openaire_client(client_cls=OpenAireClient) as client:
            for n, work in enumerate(works, start=1):
                doi = work.doi_normalized or ""
                links = []
                try:
                    for link_type in LINK_TYPES:
                        async for link in client.scholix.iterate(
                            ScholixFilters(source_pid=doi, target_type=link_type),
                            limit=SCHOLIX_LINK_CAP,
                        ):
                            links.append(link)
                except Exception as exc:
                    # One DOI's answer must not stop the sweep; the work
                    # stays unstamped and is retried next run.
                    logger.warning("scholix: %s failed: %s", doi, exc)
                    stats["failed"] = stats.get("failed", 0) + 1
                    continue
                for link in links:
                    target = link.target
                    if target is None:
                        continue
                    # The filter asks for these two types; Scholexplorer
                    # answers in mixed case and sometimes adds others.
                    item_type = (target.type or "").lower()
                    if item_type not in LINK_TYPE_NAMES:
                        continue
                    target_doi = _entity_doi(target)
                    if not target_doi:
                        stats["without_doi_target"] += 1
                        continue
                    relation = "related"
                    if link.relationship_type is not None and link.relationship_type.name:
                        relation = str(link.relationship_type.name)
                    creators = _scholix_creators(target)
                    await _upsert_output(
                        s,
                        source="scholix",
                        doi=target_doi,
                        item_type=item_type,
                        title=target.title or target_doi,
                        publisher=_publisher_name(
                            target.publisher[0].name if target.publisher else None
                        ),
                        publication_year=_publication_year(target.publication_date),
                        landing_url=None,
                        creators=creators,
                    )
                    stored.add(target_doi)
                    stats["author_edges"] += await _write_author_edges(
                        s,
                        institution_id=institution_id,
                        doi=target_doi,
                        creators=creators,
                        orcids=orcids,
                    )
                    await s.execute(
                        pg_insert(WorkResearchLink)
                        .values(
                            institution_id=institution_id,
                            work_pure_uuid=work.pure_uuid,
                            output_doi=target_doi,
                            relation=relation,
                        )
                        .on_conflict_do_nothing()
                    )
                    await ingest.ingest_record(
                        f"{doi}->{target_doi}",
                        link.model_dump(mode="json"),
                    )
                    stats["links"] += 1
                work.scholix_checked_at = now
                if n % COMMIT_EVERY == 0:
                    await ingest.commit()
        stats["targets"] = len(stored)
        return stats

    return await run_harvest(
        "scholix",
        LINK_ENTITY_TYPE,
        "institution",
        {"limit": limit, "ttl_days": settings.scholix_ttl_days},
        body,
        session,
        institution_id=institution_id,
    )


def _entity_doi(entity: Any) -> str | None:
    """The DOI of a Scholix entity, lowercased and bare."""
    from bibliofabric.ids import normalize_doi

    for identifier in entity.identifier or []:
        scheme = (identifier.id_scheme or "").lower()
        value = identifier.id_val or ""
        if scheme == "doi" or value.lower().startswith("10."):
            try:
                return normalize_doi(value)
            except Exception:
                return None
    return None
