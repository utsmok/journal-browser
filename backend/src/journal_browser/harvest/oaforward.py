"""OA Forward registry of open publishing agreements (formerly the ESAC registry).

The registry is one published Google Sheet with a row per agreement
reported to OA Forward, national and local, plus one page per agreement
with the reported terms. openaccess.nl and JCT already cover the
Dutch national (UKB/SURF) deals, so this harvest keeps only the agreements
a hosted institution signed itself: rows whose "Consortium / Institution"
cell is a name of an active institution (its name, its short name, or a
name on its ROR record).

The crawl and the parsing live in ``websources.oaforward``: agreement
pages are read over the WordPress REST route by slug, with the public
HTML page as fallback (docs/plans/web-sources-apis.md section 6.2). This
module owns the storage side: it injects the landing-store fetcher (every
document is saved before it is parsed, section 3.4), records each
agreement as a source_record, and upserts the deals.

The registry has no journal list. A current agreement from it covers no
journals until an admin adds them in the deal editor, and stays flagged
for curation until then. Reconcile never merges these rows: an
institution's own agreement is not the narrative of a national
openaccess.nl deal.
"""

import logging
from datetime import UTC, date, datetime
from typing import Any

from bibliofabric.exceptions import APIError
from bibliofabric.ror import RorClient
from sqlalchemy import ColumnElement, exists, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from websources.core import AccessBlockedError, Fetcher, RawPayload, ResourceRef
from websources.oaforward import (
    INDEX_URL,
    KIND_REST,
    OaForwardClient,
    parse_agreement_page,
    parse_registry,
)

from ..config import get_settings
from ..identifiers import normalize_ror
from ..ingest import IngestSession, apply_overrides, store_raw_file
from ..models import Deal, DealInstitution, DealJournal, Institution, ManualOverride, Publisher
from .common import (
    check_drop_guard,
    download_to_landing,
    parse_csv_rows,
    run_harvest,
)
from .deal_publishers import CODE_ALIASES, code_of
from .jct import split_esac_id

logger = logging.getLogger(__name__)

SOURCE = "oaforward"
# Count keys the drop guard compares with the last full run (web-sources
# plan 4.3). `with_terms` catches pages that still parse but lost their
# terms, the failure mode the agreement count alone misses.
DROP_GUARD_KEYS = ("agreements", "with_terms")

#: Curation reason on a current agreement that has no journal list yet.
NO_JOURNALS_REASON = "OA Forward lists no journals for this agreement; add its journal list"

# Deal fields this source owns; ManualOverride rows win over re-ingestion.
_DEAL_FIELDS = ["publisher_id", "status", "start_year", "end_year", "summary"]


def is_oaforward_deal() -> ColumnElement[bool]:
    """SQL test for a deal this harvest wrote (its provenance names it)."""
    return Deal.provenance.contains([{"source": SOURCE}])


def _ours(entry: Any) -> bool:
    return isinstance(entry, dict) and entry.get("source") == SOURCE


def from_oaforward(provenance: list[Any] | None) -> bool:
    return any(_ours(e) for e in provenance or [])


async def institution_names(session: AsyncSession) -> dict[str, int]:
    """Casefolded name -> institution id for every active institution: its
    name, short name, and the names on its ROR record."""
    names: dict[str, int] = {}
    institutions = (
        await session.scalars(select(Institution).where(Institution.active.is_(True)))
    ).all()
    rors = [(inst, normalize_ror(inst.ror)) for inst in institutions]
    settings = get_settings()
    ror_names: dict[str, list[str]] = {}
    if any(r for _, r in rors):
        ror_kwargs: dict[str, Any] = {"mailto": settings.contact_email or None}
        if settings.ror_client_id:
            ror_kwargs["client_id"] = settings.ror_client_id
        async with RorClient(**ror_kwargs) as client:
            for _inst, ror in rors:
                if ror and ror not in ror_names:
                    org = await client.organizations.get(f"https://ror.org/{ror}")
                    ror_names[ror] = [n.value for n in org.names if n.value]
    for inst, ror in rors:
        candidates: list[str | None] = [inst.name, inst.short_name]
        if ror:
            candidates.extend(ror_names.get(ror, ()))
        for name in candidates:
            if name and name.strip():
                names[name.strip().casefold()] = inst.id
    return names


async def _publisher_id(session: AsyncSession, esac_id: str, name: str) -> int:
    """The publisher row the deal sits on: the openaccess.nl name the ESAC
    code maps to, else the row with the registry's exact name, else a new
    row. Fuzzy matching is out: "The Royal Society" is not the Royal Society
    of Chemistry."""
    for candidate in (CODE_ALIASES.get(code_of(esac_id) or ""), name):
        if candidate:
            pid = await session.scalar(select(Publisher.id).where(Publisher.name == candidate))
            if pid is not None:
                return pid
    pub = Publisher(name=name)
    session.add(pub)
    await session.flush()
    return pub.id


async def _store_agreement(
    session: AsyncSession,
    agreement: dict[str, Any],
    page: dict[str, str | None],
    institution_id: int,
    today: date,
    fetched_at: str,
) -> Deal:
    existing = await session.scalar(select(Deal).where(Deal.esac_id == agreement["esac_id"]))
    start, end = agreement["start"], agreement["end"]
    start_year = start.year if start else None
    end_year = end.year if end else None
    links = [{"url": agreement["page_url"], "text": "OA Forward registry", "category": "registry"}]
    values: dict[str, Any] = {
        "publisher_id": await _publisher_id(session, agreement["esac_id"], agreement["publisher"]),
        "consortium": split_esac_id(agreement["esac_id"])[2],
        "status": "archive" if end is not None and end < today else "current",
        "start_year": start_year,
        "end_year": end_year,
        "duration_text": "-".join(str(y) for y in (start_year, end_year) if y is not None) or None,
        "summary": agreement["labeling"],
        "conditions_text": page["conditions_text"],
        "article_types_text": page["article_types_text"],
        "provenance": [
            *[e for e in (existing.provenance or [] if existing else []) if not _ours(e)],
            {"source": SOURCE, "url": INDEX_URL, "fetched_at": fetched_at},
            {"source": SOURCE, "url": agreement["page_url"], "fetched_at": fetched_at},
        ],
    }
    if existing is None:
        deal = Deal(esac_id=agreement["esac_id"], links=links, **values)
        session.add(deal)
        await session.flush()
    else:
        deal = existing
        for key, value in values.items():
            setattr(deal, key, value)
        other_links = [link for link in deal.links or [] if link.get("category") != "registry"]
        deal.links = [*other_links, *links]
    await apply_overrides(session, "deals", str(deal.id), deal, _DEAL_FIELDS)

    removed = await session.scalar(
        select(ManualOverride.id).where(
            ManualOverride.table_name == "deal_institutions",
            ManualOverride.row_key == f"{deal.id}:{institution_id}",
            ManualOverride.field == "removed",
        )
    )
    if removed is None:
        await session.execute(
            pg_insert(DealInstitution)
            .values(
                deal_id=deal.id,
                institution_id=institution_id,
                participation="named",
                participation_note="Licensee in the OA Forward registry",
            )
            .on_conflict_do_update(
                index_elements=["deal_id", "institution_id"],
                set_={"participation": "named"},
            )
        )

    has_journals = await session.scalar(
        select(exists().where(DealJournal.deal_id == deal.id, DealJournal.excluded.is_not(True)))
    )
    if deal.status == "current" and not has_journals:
        dismissed = not deal.needs_curation and deal.curation_resolved_reason == NO_JOURNALS_REASON
        if not deal.needs_curation and not dismissed:
            deal.needs_curation = True
            deal.needs_curation_reason = NO_JOURNALS_REASON
            deal.curation_resolved_reason = None
    elif deal.needs_curation_reason == NO_JOURNALS_REASON:
        deal.needs_curation = False
        deal.needs_curation_reason = None
    if deal.curation_resolved_reason == NO_JOURNALS_REASON and (
        deal.status != "current" or has_journals
    ):
        deal.curation_resolved_reason = None
    return deal


def _landing_fetcher(ingest: IngestSession, session: AsyncSession) -> Fetcher:
    """Adapt ``download_to_landing`` to the websources Fetcher protocol:
    save the bytes, record the file, commit, and hand the client a
    RawPayload. Status errors carrying an HTTP response are translated
    into RawPayload so the websources client decides between
    AccessBlockedError, SourceChangedError, and REST->HTML fallback."""

    async def land(ref: ResourceRef) -> RawPayload:
        is_json = ref.kind == KIND_REST
        suffix = ".json" if is_json else ".html"
        content_type = "application/json" if is_json else "text/html"
        try:
            data, _ = await download_to_landing(
                session,
                ingest,
                SOURCE,
                ref.kind,
                ref.url,
                suffix,
                source_pk=ref.key,
            )
            await ingest.commit()
            return RawPayload(
                ref=ref,
                body=data,
                status=200,
                content_type=content_type,
                etag=None,
                last_modified=None,
                fetched_at=datetime.now(UTC),
            )
        except APIError as exc:
            if exc.response is None:
                raise
            body = exc.response.content
            if body:
                await store_raw_file(
                    session,
                    SOURCE,
                    ref.kind,
                    ref.url,
                    body,
                    suffix,
                    source_pk=ref.key,
                    harvest_run_id=ingest.run_id,
                )
                await ingest.commit()
            return RawPayload(
                ref=ref,
                body=body,
                status=exc.response.status_code,
                content_type=exc.response.headers.get("content-type"),
                etag=exc.response.headers.get("etag"),
                last_modified=exc.response.headers.get("last-modified"),
                fetched_at=datetime.now(UTC),
                cf_mitigated=exc.response.headers.get("cf-mitigated", "").lower() == "challenge",
            )

    return land


async def main(
    session: AsyncSession, limit: int | None = None, allow_drop: bool = False
) -> dict[str, Any]:
    """Store every registry agreement a hosted institution signed itself.

    ``allow_drop`` accepts a run whose agreement counts fell more than 30
    percent below the last full run (the drop guard, run_harvest)."""

    async def body(ingest: IngestSession) -> dict[str, Any]:
        fetched_at = datetime.now(UTC).isoformat()
        today = datetime.now(UTC).date()
        index_data, _ = await download_to_landing(
            session, ingest, SOURCE, "index", INDEX_URL, suffix=".csv"
        )
        agreements = parse_registry(parse_csv_rows(index_data))
        names = await institution_names(session)
        matched = [
            (a, names[a["institution"].casefold()])
            for a in agreements
            if a["institution"].casefold() in names
        ]
        if limit is not None:
            matched = matched[:limit]
        stats: dict[str, Any] = {
            "registry_rows": len(agreements),
            "agreements": 0,
            "current": 0,
            "with_terms": 0,
            "failed": [],
        }
        parsed: list[tuple[dict[str, Any], int, dict[str, str | None]]] = []
        async with OaForwardClient(fetch=_landing_fetcher(ingest, session)) as client:
            for agreement, institution_id in matched:
                esac_id = agreement["esac_id"]
                try:
                    page: dict[str, str | None] = {
                        "conditions_text": None,
                        "article_types_text": None,
                    }
                    if agreement["page_url"]:
                        fetched = await client.fetch_agreement(esac_id, agreement["page_url"])
                        page = parse_agreement_page(fetched.html)
                except AccessBlockedError:
                    raise
                except Exception as exc:
                    stats["failed"].append({"esac_id": esac_id, "error": str(exc)[:200]})
                    async with session.begin_nested():
                        await ingest.record_parse_failure(
                            {"source_pk": esac_id, "reason": str(exc)[:200]}
                        )
                    continue
                parsed.append((agreement, institution_id, page))

        if limit is None:
            await check_drop_guard(
                session,
                ingest,
                source=SOURCE,
                entity_type="deal",
                institution_id=None,
                keys=DROP_GUARD_KEYS,
                stats={
                    "agreements": len(parsed),
                    "with_terms": sum(1 for _, _, p in parsed if p["conditions_text"] is not None),
                },
                allow_drop=allow_drop,
            )

        for agreement, institution_id, page in parsed:
            esac_id = agreement["esac_id"]
            try:
                async with session.begin_nested():
                    await ingest.ingest_record(
                        esac_id, payload={"index_row": agreement["raw"], "page": page}
                    )
                    deal = await _store_agreement(
                        session, agreement, page, institution_id, today, fetched_at
                    )
            except Exception as exc:
                stats["failed"].append({"esac_id": esac_id, "error": str(exc)[:200]})
                await ingest.record_parse_failure({"source_pk": esac_id, "reason": str(exc)[:200]})
                continue
            stats["agreements"] += 1
            stats["current"] += deal.status == "current"
            stats["with_terms"] += page["conditions_text"] is not None
            await ingest.commit()
        return stats

    stats = await run_harvest(
        SOURCE,
        "deal",
        "all",
        {"index_url": INDEX_URL, "limit": limit},
        body,
        session,
        drop_guard_keys=list(DROP_GUARD_KEYS),
        allow_drop=allow_drop,
    )
    print(
        f"oaforward: registry_rows={stats.get('registry_rows')} "
        f"agreements={stats.get('agreements')} current={stats.get('current')} "
        f"failed={stats.get('failed')}"
    )
    return stats
