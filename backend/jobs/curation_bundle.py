"""Export and import all manual curation state as a portable JSON bundle.

Covers curated deals (Deal, DealJournal including excluded flags,
DealInstitution mapped by institution code, annual caps and cap usage),
ManualOverride rows, ignored_issns in settings.yaml, confirmed/rejected
AuthorIdentity rows, curated WorkIdentity rows, DocEdit rows, and the
literature mapper projects with their papers, decisions, and event log.
A mapper project id gives access to the project, so keep a bundle private.
Maps, topic links, and embeddings are left out: the mapper builds them again.

Usage (a name that ends in .gz is compressed):
    uv run python jobs/curation_bundle.py export --out curation.json
    uv run python jobs/curation_bundle.py import --in curation.json
"""

import argparse
import asyncio
import gzip
import json
import os
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import DateTime, or_, select, text, tuple_
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from journal_browser.config import (
    get_settings,
    load_settings_yaml,
    reset_settings_cache,
    settings_yaml_path,
)
from journal_browser.harvest.common import normalize_issn
from journal_browser.models import (
    AuthorIdentity,
    Base,
    Deal,
    DealInstitution,
    DealJournal,
    DocEdit,
    Institution,
    ManualOverride,
    MapperProject,
    MapperProjectEvent,
    MapperProjectPaper,
    MapperWork,
    Publisher,
    StatusChangeLog,
    Work,
    WorkIdentity,
)
from journal_browser.queries import bump_cache_epoch

BUNDLE_VERSION = 1


def _iso_dt(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _parse_dt(value: str | None) -> datetime:
    if not value:
        return datetime.now(UTC)
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def _parse_date(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


def _write_settings_yaml(doc: dict[str, Any]) -> None:
    """Truncate-and-write settings.yaml in place (compose bind-mount safe)."""
    path = settings_yaml_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        yaml.safe_dump(doc, fh, sort_keys=True)
        fh.flush()
        os.fsync(fh.fileno())
    os.chmod(path, 0o600)


def _is_curated_deal(deal: Deal, curated_deal_ids: set[int]) -> bool:
    """A deal someone curated by hand. Harvested fields (last_reviewed comes
    from JCT, the URLs from the harvesters) do not count."""
    if deal.id in curated_deal_ids or deal.esac_id is None:
        return True
    if deal.curation_resolved_reason is not None or deal.cap_usage is not None:
        return True
    return any(_is_owner_curation(entry) for entry in (deal.provenance or []))


def _is_owner_curation(entry: Any) -> bool:
    return isinstance(entry, dict) and entry.get("source") == "owner_curation"


#: Deal columns the admin sets; the harvesters own the rest of a harvested deal.
_CURATION_FIELDS = (
    "cap_usage",
    "needs_curation",
    "needs_curation_reason",
    "curation_resolved_reason",
)


async def _export_deals(
    session: AsyncSession, overrides: list[ManualOverride]
) -> tuple[list[dict[str, Any]], dict[int, str]]:
    """Export manual/curated deals plus their DealJournal and DealInstitution rows."""
    curated_ids: set[int] = set()
    for ov in overrides:
        if ov.table_name == "deals" and ov.row_key.isdigit():
            curated_ids.add(int(ov.row_key))
        elif ov.table_name == "deal_institutions" and ":" in ov.row_key:
            head = ov.row_key.split(":", 1)[0]
            if head.isdigit():
                curated_ids.add(int(head))

    journal_curated_ids = (
        await session.scalars(
            select(DealJournal.deal_id)
            .where(
                (DealJournal.source == "manual")
                | DealJournal.excluded.is_(True)
                | DealJournal.institution_id.is_not(None)
            )
            .distinct()
        )
    ).all()
    curated_ids.update(journal_curated_ids)

    inst_curated_ids = (
        await session.scalars(
            select(DealInstitution.deal_id)
            .where(
                DealInstitution.journal_override.is_(True)
                | DealInstitution.participation_note.is_not(None)
            )
            .distinct()
        )
    ).all()
    curated_ids.update(inst_curated_ids)

    all_deals = (await session.scalars(select(Deal).order_by(Deal.id))).all()
    selected = [d for d in all_deals if _is_curated_deal(d, curated_ids)]
    if not selected:
        return [], {}

    pub_ids = {d.publisher_id for d in selected if d.publisher_id is not None}
    publishers = (
        {
            p.id: p
            for p in (
                await session.scalars(select(Publisher).where(Publisher.id.in_(pub_ids)))
            ).all()
        }
        if pub_ids
        else {}
    )
    insts_by_id = {inst.id: inst for inst in (await session.scalars(select(Institution))).all()}

    selected_ids = [d.id for d in selected]
    all_djs = (
        await session.scalars(
            select(DealJournal)
            .where(DealJournal.deal_id.in_(selected_ids))
            .order_by(DealJournal.deal_id, DealJournal.issn, DealJournal.institution_id)
        )
    ).all()
    djs_by_deal: dict[int, list[DealJournal]] = {}
    for dj in all_djs:
        djs_by_deal.setdefault(dj.deal_id, []).append(dj)

    all_dis = (
        await session.scalars(
            select(DealInstitution)
            .where(DealInstitution.deal_id.in_(selected_ids))
            .order_by(DealInstitution.deal_id, DealInstitution.institution_id)
        )
    ).all()
    dis_by_deal: dict[int, list[DealInstitution]] = {}
    for di in all_dis:
        dis_by_deal.setdefault(di.deal_id, []).append(di)

    exported_deals: list[dict[str, Any]] = []
    deal_refs: dict[int, str] = {}
    for idx, deal in enumerate(selected):
        ref = f"esac:{deal.esac_id}" if deal.esac_id else f"manual:{idx}"
        deal_refs[deal.id] = ref
        pub = publishers.get(deal.publisher_id) if deal.publisher_id is not None else None
        is_manual_deal = deal.esac_id is None
        journals_out: list[dict[str, Any]] = []
        for dj in djs_by_deal.get(deal.id, []):
            if (
                not is_manual_deal
                and dj.source != "manual"
                and not dj.excluded
                and dj.institution_id is None
            ):
                continue
            inst = insts_by_id.get(dj.institution_id) if dj.institution_id is not None else None
            if dj.institution_id is not None and (inst is None or not inst.code):
                continue
            journals_out.append(
                {
                    "institution_code": inst.code if inst is not None else None,
                    "issn": dj.issn,
                    "issn_l": dj.issn_l,
                    "journal_name": dj.journal_name,
                    "first_seen": dj.first_seen,
                    "last_seen": dj.last_seen,
                    "source": dj.source,
                    "needs_curation": dj.needs_curation,
                    "needs_curation_reason": dj.needs_curation_reason,
                    "excluded": dj.excluded,
                }
            )
        insts_out: list[dict[str, Any]] = []
        for di in dis_by_deal.get(deal.id, []):
            inst = insts_by_id.get(di.institution_id)
            if inst is None or not inst.code:
                continue
            insts_out.append(
                {
                    "institution_code": inst.code,
                    "participation": di.participation,
                    "participation_note": di.participation_note,
                    "journal_override": di.journal_override,
                    "first_seen": di.first_seen,
                    "last_seen": di.last_seen,
                }
            )
        exported_deals.append(
            {
                "ref": ref,
                "esac_id": deal.esac_id,
                "publisher": (
                    {
                        "name": pub.name,
                        "openaccess_nl_slug": pub.openaccess_nl_slug,
                        "aliases": pub.aliases,
                    }
                    if pub is not None
                    else None
                ),
                "consortium": deal.consortium,
                "status": deal.status,
                "start_year": deal.start_year,
                "end_year": deal.end_year,
                "duration_text": deal.duration_text,
                "corresponding_authors_only": deal.corresponding_authors_only,
                "summary": deal.summary,
                "conditions_text": deal.conditions_text,
                "workflow_text": deal.workflow_text,
                "article_types_text": deal.article_types_text,
                "cap_text": deal.cap_text,
                "cap_numbers": deal.cap_numbers,
                "cap_usage": deal.cap_usage,
                "contract_url": deal.contract_url,
                "openaccess_nl_url": deal.openaccess_nl_url,
                "jct_data_url": deal.jct_data_url,
                "per_year_oa_counts": deal.per_year_oa_counts,
                "provenance": deal.provenance,
                "links": deal.links,
                "needs_curation": deal.needs_curation,
                "needs_curation_reason": deal.needs_curation_reason,
                "curation_resolved_reason": deal.curation_resolved_reason,
                "last_reviewed": deal.last_reviewed.isoformat() if deal.last_reviewed else None,
                "journals": journals_out,
                "institutions": insts_out,
            }
        )
    return exported_deals, deal_refs


async def _export_manual_overrides(
    session: AsyncSession, overrides: list[ManualOverride], deal_refs: dict[int, str]
) -> list[dict[str, Any]]:
    insts_by_id = {inst.id: inst for inst in (await session.scalars(select(Institution))).all()}
    pubs_by_id = {pub.id: pub for pub in (await session.scalars(select(Publisher))).all()}
    out: list[dict[str, Any]] = []
    for ov in overrides:
        entry: dict[str, Any] = {
            "table_name": ov.table_name,
            "row_key": ov.row_key,
            "field": ov.field,
            "value": ov.value,
            "rationale": ov.rationale,
            "set_by": ov.set_by,
            "set_at": _iso_dt(ov.set_at),
        }
        if ov.table_name == "deals" and ov.row_key.isdigit():
            deal_id = int(ov.row_key)
            if deal_id in deal_refs:
                entry["deal_ref"] = deal_refs[deal_id]
            if ov.field == "publisher_id" and isinstance(ov.value, int):
                pub = pubs_by_id.get(ov.value)
                if pub is not None:
                    entry["publisher"] = {
                        "name": pub.name,
                        "openaccess_nl_slug": pub.openaccess_nl_slug,
                    }
        elif ov.table_name == "deal_institutions" and ":" in ov.row_key:
            head, tail = ov.row_key.split(":", 1)
            if head.isdigit() and tail.isdigit():
                deal_id, inst_id = int(head), int(tail)
                if deal_id in deal_refs:
                    entry["deal_ref"] = deal_refs[deal_id]
                inst = insts_by_id.get(inst_id)
                if inst is not None and inst.code:
                    entry["institution_code"] = inst.code
        out.append(entry)
    return out


async def _export_author_identities(session: AsyncSession) -> list[dict[str, Any]]:
    audited = (
        await session.scalars(
            select(StatusChangeLog.row_key).where(StatusChangeLog.table_name == "author_identities")
        )
    ).all()
    audited_keys = {
        (
            int(k["institution_id"]),
            str(k["author_pure_uuid"]),
            str(k["source"]),
            str(k["external_id"]),
        )
        for k in audited
        if isinstance(k, dict)
        and {"institution_id", "author_pure_uuid", "source", "external_id"} <= k.keys()
    }
    rows = (
        await session.execute(
            select(AuthorIdentity, Institution.code)
            .join(Institution, Institution.id == AuthorIdentity.institution_id)
            .where(Institution.code.is_not(None))
            .order_by(
                Institution.code,
                AuthorIdentity.author_pure_uuid,
                AuthorIdentity.source,
                AuthorIdentity.external_id,
            )
        )
    ).all()
    out: list[dict[str, Any]] = []
    for row, code in rows:
        key = (row.institution_id, row.author_pure_uuid, row.source, row.external_id)
        if row.status not in ("confirmed", "rejected") and key not in audited_keys:
            continue
        out.append(
            {
                "institution_code": code,
                "author_pure_uuid": row.author_pure_uuid,
                "source": row.source,
                "external_id": row.external_id,
                "status": row.status,
                "method": row.method,
                "confidence": row.confidence,
                "n_works": row.n_works,
                "orcid_corroborated": row.orcid_corroborated,
                "evidence": row.evidence,
                "updated_at": _iso_dt(row.updated_at),
            }
        )
    return out


async def _export_work_identities(session: AsyncSession) -> list[dict[str, Any]]:
    audited = (
        await session.scalars(
            select(StatusChangeLog.row_key).where(StatusChangeLog.table_name == "work_identity")
        )
    ).all()
    audited_keys = {
        (int(k["institution_id"]), str(k["source"]), str(k["source_pk"]))
        for k in audited
        if isinstance(k, dict) and {"institution_id", "source", "source_pk"} <= k.keys()
    }
    rows = (
        await session.execute(
            select(WorkIdentity, Institution.code)
            .join(Institution, Institution.id == WorkIdentity.institution_id)
            .where(Institution.code.is_not(None))
            .order_by(Institution.code, WorkIdentity.source, WorkIdentity.source_pk)
        )
    ).all()
    out: list[dict[str, Any]] = []
    for row, code in rows:
        key = (row.institution_id, row.source, row.source_pk)
        is_fuzzy_curated = row.matched_by != "doi" and (
            row.status == "confirmed"
            or (row.status == "missing" and not row.source_pk.startswith("none:"))
        )
        if not is_fuzzy_curated and key not in audited_keys:
            continue
        out.append(
            {
                "institution_code": code,
                "source": row.source,
                "source_pk": row.source_pk,
                "work_id": row.work_id,
                "matched_by": row.matched_by,
                "confidence": row.confidence,
                "status": row.status,
                "note": row.note,
                "updated_at": _iso_dt(row.updated_at),
            }
        )
    return out


async def _export_doc_edits(session: AsyncSession) -> list[dict[str, Any]]:
    rows = (
        await session.scalars(select(DocEdit).order_by(DocEdit.doc_slug, DocEdit.block_key))
    ).all()
    return [
        {
            "doc_slug": row.doc_slug,
            "block_key": row.block_key,
            "original_hash": row.original_hash,
            "replacement": row.replacement,
            "updated_at": _iso_dt(row.updated_at),
        }
        for row in rows
    ]


def _dump_row(row: Any, skip: tuple[str, ...] = ()) -> dict[str, Any]:
    return {
        k: _iso_dt(v) if isinstance(v, datetime) else v
        for k, v in row._mapping.items()
        if k not in skip
    }


def _load_row(model: type[Base], entry: dict[str, Any]) -> dict[str, Any]:
    """The columns of ``model`` that a dumped row carries, dates parsed."""
    return {
        c.key: _parse_dt(entry[c.key]) if isinstance(c.type, DateTime) else entry[c.key]
        for c in model.__table__.columns
        if c.key in entry
    }


async def _export_mapper(session: AsyncSession) -> dict[str, list[dict[str, Any]]]:
    """Every mapper project, and the works that its papers point at. Work ids
    are the ones of this database; the import translates them."""
    projects = [
        {**_dump_row(row), "papers": [], "events": []}
        for row in await session.execute(
            select(*MapperProject.__table__.c).order_by(MapperProject.id)
        )
    ]
    by_id = {p["id"]: p for p in projects}
    for row in await session.execute(
        select(*MapperProjectPaper.__table__.c).order_by(
            MapperProjectPaper.project_id, MapperProjectPaper.work_id
        )
    ):
        by_id[row.project_id]["papers"].append(_dump_row(row, ("project_id",)))
    for row in await session.execute(
        select(*MapperProjectEvent.__table__.c).order_by(MapperProjectEvent.id)
    ):
        by_id[row.project_id]["events"].append(_dump_row(row, ("project_id", "id")))
    work_columns = [
        c for c in MapperWork.__table__.c if c.key not in ("embedding", "embedding_text_hash")
    ]
    works = await session.execute(
        select(*work_columns)
        .where(MapperWork.id.in_(select(MapperProjectPaper.work_id)))
        .order_by(MapperWork.id)
    )
    return {"mapper_projects": projects, "mapper_works": [_dump_row(row) for row in works]}


async def export_bundle(session: AsyncSession) -> dict[str, Any]:
    """Build the full JSON-serializable curation bundle from the database and settings."""
    overrides = (
        await session.scalars(
            select(ManualOverride).order_by(
                ManualOverride.table_name, ManualOverride.row_key, ManualOverride.field
            )
        )
    ).all()
    deals, deal_refs = await _export_deals(session, list(overrides))
    manual_overrides = await _export_manual_overrides(session, list(overrides), deal_refs)
    ignored_issns = sorted(
        {n for n in (normalize_issn(v) for v in get_settings().ignored_issns) if n}
    )
    author_identities = await _export_author_identities(session)
    work_identities = await _export_work_identities(session)
    doc_edits = await _export_doc_edits(session)
    mapper = await _export_mapper(session)
    return {
        "format_version": BUNDLE_VERSION,
        "exported_at": datetime.now(UTC).isoformat(),
        "deals": deals,
        "manual_overrides": manual_overrides,
        "ignored_issns": ignored_issns,
        "author_identities": author_identities,
        "work_identities": work_identities,
        "doc_edits": doc_edits,
        **mapper,
    }


async def _resolve_or_create_publisher(
    session: AsyncSession, pub_info: dict[str, Any] | None
) -> int | None:
    if not pub_info:
        return None
    slug = pub_info.get("openaccess_nl_slug")
    name = pub_info.get("name")
    pub: Publisher | None = None
    if slug:
        pub = await session.scalar(select(Publisher).where(Publisher.openaccess_nl_slug == slug))
    if pub is None and name:
        pub = await session.scalar(select(Publisher).where(Publisher.name == name))
    if pub is None:
        if not name:
            return None
        pub = Publisher(
            name=name,
            openaccess_nl_slug=slug,
            aliases=pub_info.get("aliases"),
        )
        session.add(pub)
        await session.flush()
    return pub.id


async def _find_existing_deal(
    session: AsyncSession, entry: dict[str, Any], publisher_id: int | None
) -> Deal | None:
    esac_id = entry.get("esac_id")
    if esac_id is not None:
        return await session.scalar(select(Deal).where(Deal.esac_id == esac_id))
    return await session.scalar(
        select(Deal).where(
            Deal.esac_id.is_(None),
            Deal.publisher_id.is_not_distinct_from(publisher_id),
            Deal.consortium.is_not_distinct_from(entry.get("consortium")),
            Deal.status == entry["status"],
            Deal.start_year.is_not_distinct_from(entry.get("start_year")),
            Deal.end_year.is_not_distinct_from(entry.get("end_year")),
            Deal.contract_url.is_not_distinct_from(entry.get("contract_url")),
            Deal.openaccess_nl_url.is_not_distinct_from(entry.get("openaccess_nl_url")),
            Deal.jct_data_url.is_not_distinct_from(entry.get("jct_data_url")),
        )
    )


async def _import_deals(
    session: AsyncSession, entries: list[dict[str, Any]], inst_by_code: dict[str, Institution]
) -> tuple[dict[str, int], dict[str, int]]:
    ref_to_deal_id: dict[str, int] = {}
    counts = {"deals": 0, "deal_journals": 0, "deal_institutions": 0, "skipped_institutions": 0}
    for entry in entries:
        publisher_id = await _resolve_or_create_publisher(session, entry.get("publisher"))
        deal = await _find_existing_deal(session, entry, publisher_id)
        needs_curation = bool(entry.get("needs_curation", False))
        needs_reason = entry.get("needs_curation_reason") if needs_curation else None
        resolved_reason = None if needs_curation else entry.get("curation_resolved_reason")
        fields: dict[str, Any] = {
            "publisher_id": publisher_id,
            "esac_id": entry.get("esac_id"),
            "consortium": entry.get("consortium"),
            "status": entry["status"],
            "start_year": entry.get("start_year"),
            "end_year": entry.get("end_year"),
            "duration_text": entry.get("duration_text"),
            "corresponding_authors_only": entry.get("corresponding_authors_only"),
            "summary": entry.get("summary"),
            "conditions_text": entry.get("conditions_text"),
            "workflow_text": entry.get("workflow_text"),
            "article_types_text": entry.get("article_types_text"),
            "cap_text": entry.get("cap_text"),
            "cap_numbers": entry.get("cap_numbers"),
            "cap_usage": entry.get("cap_usage"),
            "contract_url": entry.get("contract_url"),
            "openaccess_nl_url": entry.get("openaccess_nl_url"),
            "jct_data_url": entry.get("jct_data_url"),
            "per_year_oa_counts": entry.get("per_year_oa_counts"),
            "provenance": entry.get("provenance"),
            "links": entry.get("links"),
            "needs_curation": needs_curation,
            "needs_curation_reason": needs_reason,
            "curation_resolved_reason": resolved_reason,
            "last_reviewed": _parse_date(entry.get("last_reviewed")),
        }
        if deal is None:
            deal = Deal(**fields)
            session.add(deal)
            await session.flush()
        elif deal.esac_id is not None:
            # A harvested deal keeps its harvested terms (the next harvest
            # rewrites them anyway); admin edits to those come back through
            # manual_overrides. Only the curation state is restored here.
            for k in _CURATION_FIELDS:
                setattr(deal, k, fields[k])
            owner = [e for e in fields["provenance"] or [] if _is_owner_curation(e)]
            current = list(deal.provenance or [])
            missing = [e for e in owner if e not in current]
            if missing:
                deal.provenance = current + missing
            await session.flush()
        else:
            for k, v in fields.items():
                setattr(deal, k, v)
            await session.flush()
        ref = entry.get("ref")
        if ref:
            ref_to_deal_id[ref] = deal.id
        counts["deals"] += 1

        for dj in entry.get("journals") or []:
            inst_code = dj.get("institution_code")
            inst_id: int | None = None
            if inst_code is not None:
                inst = inst_by_code.get(inst_code)
                if inst is None:
                    counts["skipped_institutions"] += 1
                    continue
                inst_id = inst.id
            dj_needs = bool(dj.get("needs_curation", False))
            dj_values = {
                "deal_id": deal.id,
                "institution_id": inst_id,
                "issn": dj["issn"],
                "issn_l": dj.get("issn_l"),
                "journal_name": dj.get("journal_name"),
                "first_seen": dj.get("first_seen"),
                "last_seen": dj.get("last_seen"),
                "source": dj["source"],
                "needs_curation": dj_needs,
                "needs_curation_reason": dj.get("needs_curation_reason") if dj_needs else None,
                "excluded": bool(dj.get("excluded", False)),
            }
            update_set = {
                k: v for k, v in dj_values.items() if k not in ("deal_id", "institution_id", "issn")
            }
            if inst_id is None:
                await session.execute(
                    pg_insert(DealJournal)
                    .values(**dj_values)
                    .on_conflict_do_update(
                        index_elements=["deal_id", "issn"],
                        index_where=text("institution_id IS NULL"),
                        set_=update_set,
                    )
                )
            else:
                await session.execute(
                    pg_insert(DealJournal)
                    .values(**dj_values)
                    .on_conflict_do_update(
                        index_elements=["deal_id", "issn", "institution_id"],
                        index_where=text("institution_id IS NOT NULL"),
                        set_=update_set,
                    )
                )
            counts["deal_journals"] += 1

        for di in entry.get("institutions") or []:
            inst = inst_by_code.get(di["institution_code"])
            if inst is None:
                counts["skipped_institutions"] += 1
                continue
            di_values = {
                "deal_id": deal.id,
                "institution_id": inst.id,
                "participation": di.get("participation"),
                "participation_note": di.get("participation_note"),
                "journal_override": bool(di.get("journal_override", False)),
                "first_seen": di.get("first_seen"),
                "last_seen": di.get("last_seen"),
            }
            await session.execute(
                pg_insert(DealInstitution)
                .values(**di_values)
                .on_conflict_do_update(
                    index_elements=["deal_id", "institution_id"],
                    set_={
                        k: v for k, v in di_values.items() if k not in ("deal_id", "institution_id")
                    },
                )
            )
            counts["deal_institutions"] += 1
    return ref_to_deal_id, counts


async def _import_manual_overrides(
    session: AsyncSession,
    entries: list[dict[str, Any]],
    ref_to_deal_id: dict[str, int],
    inst_by_code: dict[str, Institution],
) -> dict[str, int]:
    imported = 0
    skipped = 0
    for entry in entries:
        table_name = entry["table_name"]
        row_key = entry["row_key"]
        field = entry["field"]
        value = entry["value"]
        if table_name == "deals" and "deal_ref" in entry:
            deal_id = ref_to_deal_id.get(entry["deal_ref"])
            if deal_id is None:
                skipped += 1
                continue
            row_key = str(deal_id)
            if field == "publisher_id" and entry.get("publisher"):
                resolved_pub_id = await _resolve_or_create_publisher(session, entry["publisher"])
                if resolved_pub_id is not None:
                    value = resolved_pub_id
        elif table_name == "deal_institutions" and "deal_ref" in entry:
            deal_id = ref_to_deal_id.get(entry["deal_ref"])
            inst_code = entry.get("institution_code")
            inst = inst_by_code.get(inst_code) if inst_code else None
            if deal_id is None or inst is None:
                skipped += 1
                continue
            row_key = f"{deal_id}:{inst.id}"
        set_at = _parse_dt(entry.get("set_at"))
        await session.execute(
            pg_insert(ManualOverride)
            .values(
                table_name=table_name,
                row_key=row_key,
                field=field,
                value=value,
                rationale=entry.get("rationale"),
                set_by=entry.get("set_by"),
                set_at=set_at,
            )
            .on_conflict_do_update(
                index_elements=["table_name", "row_key", "field"],
                set_={
                    "value": value,
                    "rationale": entry.get("rationale"),
                    "set_by": entry.get("set_by"),
                    "set_at": set_at,
                },
            )
        )
        imported += 1
    return {"manual_overrides": imported, "skipped_overrides": skipped}


def _import_ignored_issns(issns: list[str]) -> int:
    normalized_in = [n for n in (normalize_issn(v) for v in issns) if n]
    if not normalized_in:
        return 0
    doc = load_settings_yaml()
    existing = [n for n in (normalize_issn(v) for v in (doc.get("ignored_issns") or [])) if n]
    added = {*normalized_in} - {*existing}
    if added:
        doc["ignored_issns"] = sorted({*existing, *added})
        _write_settings_yaml(doc)
        reset_settings_cache()
    return len(added)


async def _import_author_identities(
    session: AsyncSession, entries: list[dict[str, Any]], inst_by_code: dict[str, Institution]
) -> dict[str, int]:
    imported = 0
    skipped = 0
    for entry in entries:
        inst = inst_by_code.get(entry["institution_code"])
        if inst is None:
            skipped += 1
            continue
        updated_at = _parse_dt(entry.get("updated_at"))
        values = {
            "institution_id": inst.id,
            "author_pure_uuid": entry["author_pure_uuid"],
            "source": entry["source"],
            "external_id": entry["external_id"],
            "status": entry["status"],
            "method": entry.get("method"),
            "confidence": entry.get("confidence"),
            "n_works": int(entry.get("n_works") or 0),
            "orcid_corroborated": bool(entry.get("orcid_corroborated", False)),
            "evidence": entry.get("evidence") or {},
            "updated_at": updated_at,
        }
        await session.execute(
            pg_insert(AuthorIdentity)
            .values(**values)
            .on_conflict_do_update(
                index_elements=["institution_id", "author_pure_uuid", "source", "external_id"],
                set_={
                    k: v
                    for k, v in values.items()
                    if k not in ("institution_id", "author_pure_uuid", "source", "external_id")
                },
            )
        )
        imported += 1
    return {"author_identities": imported, "skipped_author_identities": skipped}


async def _import_work_identities(
    session: AsyncSession, entries: list[dict[str, Any]], inst_by_code: dict[str, Institution]
) -> dict[str, int]:
    candidates: list[tuple[int, dict[str, Any]]] = []
    skipped_inst = 0
    for entry in entries:
        inst = inst_by_code.get(entry["institution_code"])
        if inst is None:
            skipped_inst += 1
            continue
        candidates.append((inst.id, entry))
    if not candidates:
        return {
            "work_identities": 0,
            "skipped_work_identities_institution": skipped_inst,
            "skipped_work_identities_missing_work": 0,
        }
    work_keys = sorted({(inst_id, entry["work_id"]) for inst_id, entry in candidates})
    existing_works = set(
        (
            await session.execute(
                select(Work.institution_id, Work.pure_uuid).where(
                    tuple_(Work.institution_id, Work.pure_uuid).in_(work_keys)
                )
            )
        ).all()
    )
    imported = 0
    skipped_work = 0
    for inst_id, entry in candidates:
        if (inst_id, entry["work_id"]) not in existing_works:
            skipped_work += 1
            continue
        updated_at = _parse_dt(entry.get("updated_at"))
        values = {
            "institution_id": inst_id,
            "source": entry["source"],
            "source_pk": entry["source_pk"],
            "work_id": entry["work_id"],
            "matched_by": entry["matched_by"],
            "confidence": entry.get("confidence"),
            "status": entry["status"],
            "note": entry.get("note"),
            "updated_at": updated_at,
        }
        await session.execute(
            pg_insert(WorkIdentity)
            .values(**values)
            .on_conflict_do_update(
                index_elements=["institution_id", "source", "source_pk"],
                set_={
                    k: v
                    for k, v in values.items()
                    if k not in ("institution_id", "source", "source_pk")
                },
            )
        )
        imported += 1
    return {
        "work_identities": imported,
        "skipped_work_identities_institution": skipped_inst,
        "skipped_work_identities_missing_work": skipped_work,
    }


async def _import_doc_edits(session: AsyncSession, entries: list[dict[str, Any]]) -> int:
    imported = 0
    for entry in entries:
        updated_at = _parse_dt(entry.get("updated_at"))
        await session.execute(
            pg_insert(DocEdit)
            .values(
                doc_slug=entry["doc_slug"],
                block_key=entry["block_key"],
                original_hash=entry["original_hash"],
                replacement=entry["replacement"],
                updated_at=updated_at,
            )
            .on_conflict_do_update(
                index_elements=["doc_slug", "block_key"],
                set_={
                    "original_hash": entry["original_hash"],
                    "replacement": entry["replacement"],
                    "updated_at": updated_at,
                },
            )
        )
        imported += 1
    return imported


def _translate_work_ids(value: Any, new_ids: dict[int, int]) -> Any:
    """Point the work ids inside a JSON value at this database's rows."""
    if isinstance(value, list):
        return [_translate_work_ids(v, new_ids) for v in value]
    if not isinstance(value, dict):
        return value
    out: dict[str, Any] = {}
    for key, v in value.items():
        if key in ("work_id", "from_work_id"):
            out[key] = new_ids.get(v)
        elif key == "work_ids":
            out[key] = [new_ids[i] for i in v if i in new_ids]
        else:
            out[key] = _translate_work_ids(v, new_ids)
    return out


async def _import_mapper_works(
    session: AsyncSession, entries: list[dict[str, Any]]
) -> dict[int, int]:
    """Bundle work id -> row id here. A work this database already holds
    keeps its row, because the mapper may have fetched a newer version."""
    new_ids: dict[int, int] = {}
    for entry in entries:
        same = [
            getattr(MapperWork, key) == entry[key]
            for key in ("doi", "openalex_id", "pmid", "canonical_id")
            if entry[key] is not None
        ]
        row_id = await session.scalar(
            select(MapperWork.id).where(or_(*same)).order_by(MapperWork.id).limit(1)
        )
        if row_id is None:
            values = _load_row(MapperWork, entry)
            del values["id"]
            inserted = await session.execute(
                pg_insert(MapperWork).values(**values).returning(MapperWork.id)
            )
            row_id = inserted.scalar_one()
        new_ids[entry["id"]] = row_id
    return new_ids


async def _import_mapper(
    session: AsyncSession, projects: list[dict[str, Any]], works: list[dict[str, Any]]
) -> dict[str, int]:
    new_ids = await _import_mapper_works(session, works)
    papers = 0
    for entry in projects:
        is_new = await session.get(MapperProject, entry["id"]) is None
        values = _load_row(MapperProject, entry)
        await session.execute(
            pg_insert(MapperProject)
            .values(**values)
            .on_conflict_do_update(
                index_elements=["id"], set_={k: v for k, v in values.items() if k != "id"}
            )
        )
        for paper in entry["papers"]:
            values = _load_row(
                MapperProjectPaper,
                {**_translate_work_ids(paper, new_ids), "project_id": entry["id"]},
            )
            await session.execute(
                pg_insert(MapperProjectPaper)
                .values(**values)
                .on_conflict_do_update(
                    index_elements=["project_id", "work_id"],
                    set_={k: v for k, v in values.items() if k not in ("project_id", "work_id")},
                )
            )
            papers += 1
        # The event log has no key to match rows on, so a project that is
        # already here keeps its own log.
        if is_new:
            for event in entry["events"]:
                values = _load_row(MapperProjectEvent, event)
                values["payload"] = _translate_work_ids(values["payload"], new_ids)
                await session.execute(
                    pg_insert(MapperProjectEvent).values(project_id=entry["id"], **values)
                )
    return {"mapper_projects": len(projects), "mapper_papers": papers}


async def import_bundle(session: AsyncSession, bundle: dict[str, Any]) -> dict[str, Any]:
    """Idempotently upsert a previously exported curation bundle into DB and settings.yaml."""
    inst_by_code = {
        inst.code: inst
        for inst in (
            await session.scalars(select(Institution).where(Institution.code.is_not(None)))
        ).all()
        if inst.code
    }
    ref_to_deal_id, deal_counts = await _import_deals(
        session, bundle.get("deals") or [], inst_by_code
    )
    override_counts = await _import_manual_overrides(
        session, bundle.get("manual_overrides") or [], ref_to_deal_id, inst_by_code
    )
    ignored_count = _import_ignored_issns(bundle.get("ignored_issns") or [])
    author_counts = await _import_author_identities(
        session, bundle.get("author_identities") or [], inst_by_code
    )
    work_counts = await _import_work_identities(
        session, bundle.get("work_identities") or [], inst_by_code
    )
    doc_edits_count = await _import_doc_edits(session, bundle.get("doc_edits") or [])
    mapper_counts = await _import_mapper(
        session, bundle.get("mapper_projects") or [], bundle.get("mapper_works") or []
    )
    await bump_cache_epoch(session)
    await session.commit()
    return {
        **deal_counts,
        **override_counts,
        "ignored_issns": ignored_count,
        **author_counts,
        **work_counts,
        "doc_edits": doc_edits_count,
        **mapper_counts,
    }


def _open(path: Path, mode: str) -> Any:
    return (gzip.open if path.suffix == ".gz" else open)(path, mode, encoding="utf-8")


async def _run_export(out_path: Path) -> None:
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with maker() as session:
            bundle = await export_bundle(session)
    finally:
        await engine.dispose()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with _open(out_path, "wt") as fh:
        fh.write(json.dumps(bundle, indent=2, sort_keys=True) + "\n")
    summary = {
        "out": str(out_path),
        "deals": len(bundle["deals"]),
        "manual_overrides": len(bundle["manual_overrides"]),
        "ignored_issns": len(bundle["ignored_issns"]),
        "author_identities": len(bundle["author_identities"]),
        "work_identities": len(bundle["work_identities"]),
        "doc_edits": len(bundle["doc_edits"]),
        "mapper_projects": len(bundle["mapper_projects"]),
        "mapper_works": len(bundle["mapper_works"]),
    }
    print(json.dumps(summary, indent=2))


async def _run_import(in_path: Path) -> None:
    with _open(in_path, "rt") as fh:
        bundle = json.load(fh)
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with maker() as session:
            summary = await import_bundle(session, bundle)
    finally:
        await engine.dispose()
    print(json.dumps(summary, indent=2))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    exp = subparsers.add_parser("export", help="export manual curation state to JSON")
    exp.add_argument("--out", required=True, type=Path, help="destination JSON file")

    imp = subparsers.add_parser("import", help="import manual curation state from JSON")
    imp.add_argument("--in", dest="in_path", required=True, type=Path, help="source JSON file")

    args = parser.parse_args(argv)
    if args.command == "export":
        asyncio.run(_run_export(args.out))
    elif args.command == "import":
        asyncio.run(_run_import(args.in_path))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
