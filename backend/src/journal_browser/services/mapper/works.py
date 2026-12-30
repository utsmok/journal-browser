"""Fused work storage and lookup.

bibliocanon keeps every raw response and adapted record in a SQLite
store at ``{landing_dir}/mapper/canon.sqlite``; each fused Work is
projected into Postgres `mapper_works` for fast queries. Tiers:
`light` asks OpenAlex only, `full` asks OpenAlex, Crossref, OpenAIRE and
DataCite. A source in `OPT_IN_SOURCES` joins the full tier only when the
project setting of the same name is true (Europe PMC for biomedicine;
the rest are slow and only add coverage in their own fields).
Identity is any of doi/openalex_id/pmid/pmcid/arxiv/s2: an
existing row is merged, never duplicated. Ids answered within
`mapper_freshness_days` are skipped for the requested tier (the canon
``max_age`` applies the same rule to stored asks, so a rerun makes zero
network calls).

A source that fails an ask comes back from bibliocanon as a failed
resolution; this module records the failure in the request log without
failing the lookup.
"""

import asyncio
import hashlib
import json
import logging
import math
import os
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from bibliocanon.adapters.work.openalex import to_record as openalex_to_record
from bibliocanon.canon import Canon, pid_for
from bibliocanon.export import SKG_IF_CONTEXT, to_skg_if
from bibliocanon.fusion import fuse
from bibliocanon.model import EntityKind, LinkKind, Pid
from bibliocanon.record import WorkFacts
from bibliocanon.resolver import Ask
from bibliocanon.sources.work import SPECS as WORK_SPECS
from bibliocanon.store import Store
from bibliocanon.work import Work
from bibliofabric.openalex.models import Work as OpenAlexWork
from sqlalchemy import delete, exists, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from ...config import get_settings
from ...models import MapperWork
from .. import embeddings
from . import clients as mapper_clients
from . import costs, projects, requestlog
from .context import current_project

logger = logging.getLogger(__name__)

Tier = Literal["light", "full"]

LIGHT_SOURCES: tuple[str, ...] = ("openalex",)
FULL_SOURCES: tuple[str, ...] = ("openalex", "crossref", "openaire", "datacite")

#: Full-tier sources that join only when the project setting of the same
#: name is true (slower lookups, partial-field coverage).
OPT_IN_SOURCES: tuple[str, ...] = (
    "europepmc",
    "pubmed",
    "icite",
    "rxiv",
    "dblp",
    "zenodo",
    "semanticscholar",
)

#: Fusable work-source names known to bibliocanon (for validation).
_KNOWN_SOURCES = frozenset(spec.name for spec in WORK_SPECS)

_store: Store | None = None
_skg_cache_lock = threading.Lock()


def canon_path() -> Path:
    """{landing_dir}/mapper/canon.sqlite (the directory is created by
    clients._mapper_dir; create it here too for direct callers)."""
    path = Path(get_settings().landing_dir) / "mapper"
    path.mkdir(parents=True, exist_ok=True)
    return path / "canon.sqlite"


def _existing_canon_path() -> Path | None:
    """Return ``canon.sqlite`` when present, without creating directories or files."""
    path = Path(get_settings().landing_dir) / "mapper" / "canon.sqlite"
    return path if path.exists() else None


def canon_file_exists() -> bool:
    """Whether ``{landing_dir}/mapper/canon.sqlite`` already exists on disk."""
    return _existing_canon_path() is not None


def _canon_cache_stamp(path: Path) -> dict[str, Any]:
    """Fingerprint ``canon.sqlite``, its WAL file, and the SKG-IF context."""
    main_stat = path.stat()
    wal = path.with_name(f"{path.name}-wal")
    wal_stat = wal.stat() if wal.exists() else None
    return {
        "main_mtime_ns": main_stat.st_mtime_ns,
        "main_size": main_stat.st_size,
        "wal_mtime_ns": wal_stat.st_mtime_ns if wal_stat is not None else None,
        "wal_size": wal_stat.st_size if wal_stat is not None else None,
        "context": SKG_IF_CONTEXT,
    }


def export_skg_if_document() -> dict[str, Any]:
    """Fuse all stored mapper works as an RDA SKG-IF JSON-LD document.

    Returns an empty ``@graph`` when ``canon.sqlite`` is absent and never
    creates the SQLite file.
    """
    if _existing_canon_path() is None:
        return {"@context": SKG_IF_CONTEXT, "@graph": []}
    return to_skg_if(canon_store().fuse(kind=EntityKind.WORK))


def export_skg_if_cached() -> Path | None:
    """Return a cached ``canon.skg-if.json`` path when ``canon.sqlite`` exists.

    Rebuilds atomically when the DB, WAL, or SKG-IF context changes. Returns
    ``None`` when ``canon.sqlite`` is absent without creating it.
    """
    path = _existing_canon_path()
    if path is None:
        return None
    cache_path = path.with_name("canon.skg-if.json")
    meta_path = path.with_name("canon.skg-if.meta.json")
    with _skg_cache_lock:
        stamp = _canon_cache_stamp(path)
        if cache_path.exists() and meta_path.exists():
            try:
                if json.loads(meta_path.read_text(encoding="utf-8")) == stamp:
                    return cache_path
            except (OSError, ValueError):
                pass
        doc = to_skg_if(canon_store().fuse(kind=EntityKind.WORK))
        payload = json.dumps(doc, ensure_ascii=False, indent=2) + "\n"
        suffix = f"{os.getpid()}.{threading.get_ident()}.tmp"
        tmp_cache = path.with_name(f".canon.skg-if.{suffix}")
        tmp_meta = path.with_name(f".canon.skg-if.meta.{suffix}")
        try:
            tmp_cache.write_text(payload, encoding="utf-8")
            tmp_cache.replace(cache_path)
            tmp_meta.write_text(json.dumps(stamp), encoding="utf-8")
            tmp_meta.replace(meta_path)
        except BaseException:
            tmp_cache.unlink(missing_ok=True)
            tmp_meta.unlink(missing_ok=True)
            raise
    return cache_path


def canon_store() -> Store:
    """The process-wide canon store (WAL SQLite; bibliocanon locks writes)."""
    global _store
    if _store is None:
        _store = Store(canon_path())
    return _store


def tier_sources(tier: Tier, settings: dict[str, Any] | None = None) -> list[str]:
    """The canon sources for one tier. Each opt-in source joins the full
    tier only when the project setting of the same name is true."""
    sources = list(LIGHT_SOURCES if tier == "light" else FULL_SOURCES)
    if tier == "full":
        wanted = settings or {}
        sources.extend(
            name for name in OPT_IN_SOURCES if wanted.get(name) is True and name in _KNOWN_SOURCES
        )
    return sources


def make_canon(
    sources: list[str],
    clients: dict[str, Any] | None = None,
    freshness_days: int | None = None,
) -> Canon:
    """The canon for one lookup: shared store, freshness = the project's
    ``settings.freshness_days`` override or the mapper window, ask
    logging into mapper_requests. `clients` injects the pooled mapper
    clients (per browser key, shared cache, request log); a source
    missing from the map falls back to bibliocanon's own client."""
    return Canon(
        store=canon_store(),
        sources={EntityKind.WORK: sources},
        max_age=timedelta(days=freshness_days or get_settings().mapper_freshness_days),
        on_ask=_log_ask,
        clients=clients or None,
    )


async def mapper_canon_clients(sources: list[str]) -> dict[str, Any]:
    """Resolve the pooled mapper clients for the canon's sources.

    The openalex getter runs first so BudgetExceeded still propagates to
    the router (402) before any ask. Sources whose getter is patched to
    return None (tests) are left out, so the canon builds its own."""
    getters = {
        "openalex": mapper_clients.openalex,
        "crossref": mapper_clients.crossref,
        "datacite": mapper_clients.datacite,
        "openaire": mapper_clients.openaire,
        "europepmc": mapper_clients.europepmc,
        "pubmed": mapper_clients.pubmed,
        "icite": mapper_clients.icite,
        "rxiv": mapper_clients.rxiv,
        "dblp": mapper_clients.dblp,
        "zenodo": mapper_clients.zenodo,
        "semanticscholar": mapper_clients.semanticscholar,
    }
    resolved: dict[str, Any] = {}
    for source in sources:
        getter = getters.get(source)
        if getter is None:
            continue
        client = await getter()
        if client is not None:
            resolved[source] = client
    return resolved


def _log_ask(ask: Ask) -> None:
    """Ask bookkeeping: openalex batches 100 ids per filter call at the
    list price; other sources are free. Cached asks made no HTTP call."""
    n = len(ask.pids)
    if ask.source == "openalex":
        call_class, unit = "filter", costs.PRICES["filter"]
    else:
        call_class, unit = "other", 0.0
    chunks = max(1, math.ceil(n / 100))
    requestlog.log_request(
        project_id=current_project.get(),
        source=ask.source,
        method="GET",
        endpoint=f"canon ask/{ask.source}",
        params={"pids": n},
        status=None,
        call_class=call_class,
        cost_usd=0.0 if ask.cached else round(chunks * unit, 6),
        cache_hit=ask.cached,
        credential="server",
        body=None,
    )


def freshness_days(settings: dict[str, Any] | None) -> int:
    """The lookup freshness window: the project's ``freshness_days``
    override, else the server default (WorkspaceGaps settings dialog)."""
    override = (settings or {}).get("freshness_days")
    if isinstance(override, int) and override > 0:
        return override
    return get_settings().mapper_freshness_days


def parse_pid(raw: str) -> Pid | None:
    """Any accepted id form (DOI, W123, PMID, PMCID, arXiv, scheme:value);
    None for values that name no work (never raises)."""
    try:
        return pid_for(EntityKind.WORK, raw)
    except ValueError:
        return None


async def lookup(
    session: AsyncSession, ids: list[str], *, tier: Tier, settings: dict[str, Any] | None = None
) -> dict[str, int]:
    """Resolve ids to mapper_works rows, asking the canon for the rest.

    Returns one entry per id that resolved (some inputs may be
    unparseable or unknown). Fresh rows for the tier are reused as-is.
    """
    out: dict[str, int] = {}
    pids: dict[str, Pid] = {}
    for raw in ids:
        pid = parse_pid(raw)
        if pid is not None:
            pids[raw] = pid
    if not pids:
        return out

    rows = await _rows_for_pids(session, list(pids.values()))
    fresh_limit = datetime.now(UTC) - timedelta(days=freshness_days(settings))
    todo: list[str] = []
    for raw, pid in pids.items():
        row = rows.get(_row_key(pid))
        if row is not None and row.tier in ("full", tier) and row.fetched_at >= fresh_limit:
            out[raw] = row.id
        else:
            todo.append(raw)
    if not todo:
        return out

    source_list = tier_sources(tier, settings)
    # The warm call keeps BudgetExceeded propagating to the router (402).
    await mapper_clients.openalex()
    injected = await mapper_canon_clients(source_list)
    canon = (
        make_canon(source_list, clients=injected, freshness_days=freshness_days(settings))
        if injected
        else make_canon(source_list, freshness_days=freshness_days(settings))
    )
    resolutions: list[Any] = []
    try:
        resolutions = await canon.works([pids[raw] for raw in todo])
    except Exception:
        logger.exception("canon lookup failed (%d id(s))", len(todo))
    canon_store().commit()
    for raw, resolution in zip(todo, resolutions, strict=False):
        work = getattr(resolution, "entity", None)
        if work is None:
            continue
        row = await project_work(session, work, tier)
        out[raw] = row.id
    # Degraded doi.org routing: the resolver had to ask every source
    # (JOURNAL 10); the workspace warns on this event.
    project_id = current_project.get()
    degraded = [
        resolution
        for resolution in resolutions
        if getattr(resolution, "routing", None) == "all-sources"
    ]
    if degraded and project_id:
        await projects.log_event(
            session,
            project_id,
            "lookup_degraded",
            {
                "n": len(degraded),
                "routing_error": next((r.routing_error for r in degraded if r.routing_error), None),
            },
        )
    await session.commit()
    return out


def _row_key(pid: Pid) -> str:
    """ "scheme:value" key into the row map (_rows_for_pids builds both)."""
    return f"{pid.scheme}:{pid.value}"


_ROW_SCHEMES = ("doi", "openalex", "pmid", "pmcid", "arxiv", "s2")
_COLUMN_OF_SCHEME = {
    "doi": MapperWork.doi,
    "openalex": MapperWork.openalex_id,
    "pmid": MapperWork.pmid,
    "pmcid": MapperWork.pmcid,
    "arxiv": MapperWork.arxiv_id,
    "s2": MapperWork.s2_id,
}


async def _rows_for_pids(session: AsyncSession, pids: list[Pid]) -> dict[str, MapperWork]:
    """Existing rows keyed by every "scheme:value" they match, so one row
    can answer for several requested ids."""
    wanted: dict[str, MapperWork] = {}
    for scheme in _ROW_SCHEMES:
        values = [p.value for p in pids if p.scheme == scheme]
        if not values:
            continue
        result = await session.execute(
            select(MapperWork)
            .where(_COLUMN_OF_SCHEME[scheme].in_(values))
            .options(defer(MapperWork.embedding), defer(MapperWork.embedding_text_hash))
        )
        for row in result.scalars():
            for scheme_name, value in _row_ids(row):
                wanted[f"{scheme_name}:{value}"] = row
    return wanted


def _row_ids(row: MapperWork) -> list[tuple[str, str]]:
    ids = []
    for scheme, value in (
        ("doi", row.doi),
        ("openalex", row.openalex_id),
        ("pmid", row.pmid),
        ("pmcid", row.pmcid),
        ("arxiv", row.arxiv_id),
        ("s2", row.s2_id),
    ):
        if value:
            ids.append((scheme, value))
    return ids


_RECORD_SCHEME = {
    "openalex": "openalex",
    "pubmed": "pmid",
    "pmc": "pmcid",
    "arxiv": "arxiv",
    "semanticscholar": "s2",
}


def _work_ids(work: Work) -> dict[str, str]:
    """Every id the fused work carries: identifier pids (doi, ...) plus
    per-source record ids (the openalex W-id lives there, not in
    identifiers)."""
    out: dict[str, str] = {}
    for pid in work.identifiers or []:
        if pid.scheme in _ROW_SCHEMES:
            out[pid.scheme] = pid.value
    for source, record_ids in (work.records or {}).items():
        scheme = _RECORD_SCHEME.get(source)
        if scheme and scheme not in out:
            for record_id in record_ids:
                if record_id:
                    out[scheme] = str(record_id)
                    break
    return out


async def _find_conflicting_rows(session: AsyncSession, ids: dict[str, str]) -> list[MapperWork]:
    """Rows already holding any of the work's ids (candidates for merge)."""
    clauses = []
    for scheme, value in ids.items():
        if column := _COLUMN_OF_SCHEME.get(scheme):
            clauses.append(column == value)
    if not clauses:
        return []
    result = await session.execute(
        select(MapperWork)
        .where(or_(*clauses))
        .options(defer(MapperWork.embedding), defer(MapperWork.embedding_text_hash))
    )
    return list(result.scalars())


async def project_work(session: AsyncSession, work: Work, tier: Tier) -> MapperWork:
    """Upsert one fused work: merge into the oldest row carrying any of
    its ids, else insert. Re-points project papers, edges and expansions
    of merged-away duplicates."""
    ids = _work_ids(work)
    existing = await _find_conflicting_rows(session, ids)
    fields = _fields_of(work)
    if not existing:
        row = MapperWork(**fields, tier=tier)
        session.add(row)
        await session.flush()
        return row
    existing.sort(key=lambda r: r.id)
    keep, duplicates = existing[0], existing[1:]
    # Delete duplicates first: a later autoflush would otherwise see the
    # same unique id on both keep and a not-yet-deleted duplicate.
    for dup in duplicates:
        await _repoint(session, dup.id, keep.id)
        await session.delete(dup)
    await session.flush()
    _merge_fields(keep, fields, tier)
    for dup in duplicates:
        dup_ids = _row_ids(dup)
        for scheme, value in dup_ids:
            column = _COLUMN_OF_SCHEME[scheme]
            if not getattr(keep, column.key):
                setattr(keep, column.key, value)
        dup_sources = set(keep.sources or []) | set(dup.sources or [])
        keep.sources = sorted(dup_sources)
        cited_by = dict(keep.cited_by or {})
        cited_by.update(dup.cited_by or {})
        keep.cited_by = cited_by
    await session.flush()
    return keep


async def _repoint(session: AsyncSession, old_id: int, new_id: int) -> None:
    """Move project-paper/edge/expansion references onto the kept row.
    Rows that would collide with references the kept row already has are
    dropped (the kept row's version wins)."""
    from ...models import MapperCitationEdge, MapperExpansion, MapperProjectPaper

    colliding_papers = (
        select(MapperProjectPaper.project_id)
        .where(MapperProjectPaper.work_id == new_id)
        .scalar_subquery()
    )
    await session.execute(
        delete(MapperProjectPaper).where(
            MapperProjectPaper.work_id == old_id,
            MapperProjectPaper.project_id.in_(colliding_papers),
        )
    )
    await session.execute(
        update(MapperProjectPaper)
        .where(MapperProjectPaper.work_id == old_id)
        .values(work_id=new_id)
    )
    await session.execute(
        delete(MapperExpansion).where(
            MapperExpansion.work_id == old_id,
            MapperExpansion.direction.in_(
                select(MapperExpansion.direction).where(MapperExpansion.work_id == new_id)
            ),
        )
    )
    await session.execute(
        update(MapperExpansion).where(MapperExpansion.work_id == old_id).values(work_id=new_id)
    )
    edge_t = MapperCitationEdge.__table__
    for column, other in (("citing_id", "cited_id"), ("cited_id", "citing_id")):
        kept = edge_t.alias("mapper_edges_kept")
        duplicate = exists(
            select(1).where(
                getattr(kept.c, column) == new_id,
                getattr(kept.c, other) == getattr(edge_t.c, other),
                kept.c.source == edge_t.c.source,
            )
        )
        await session.execute(
            delete(MapperCitationEdge).where(
                getattr(MapperCitationEdge, column) == old_id, duplicate
            )
        )
        await session.execute(
            update(MapperCitationEdge)
            .where(getattr(MapperCitationEdge, column) == old_id)
            .values(**{column: new_id})
        )


def _fields_of(work: Work) -> dict[str, Any]:
    """The mapper_works projection of one fused work."""
    ids = _work_ids(work)
    cited_by = {}
    for source, metrics in (work.metrics or {}).items():
        if metrics.cited_by_count is not None:
            cited_by[source] = metrics.cited_by_count
    topics = []
    for topic in work.topics or []:
        topics.append(
            {
                "scheme": topic.scheme,
                "id": topic.id,
                "name": topic.name,
                "score": topic.score,
                "major": None,
                "trust": None,
                "source": (topic.sources or [None])[0],
                "level": None,
            }
        )
    authors = [
        {"name": a.name, "given": a.given, "family": a.family, "orcid": a.orcid}
        for a in (work.authors or [])
    ]
    referenced = []
    for ref in work.references or []:
        for pid in ref.ids or []:
            if pid.scheme == "openalex":
                referenced.append(pid.value)
    related = [
        link.pid.value
        for link in (work.links or [])
        if link.pid.scheme == "openalex" and str(link.kind).endswith("related")
    ]
    abstract = work.abstract
    return {
        "canonical_id": work.canonical_id,
        "doi": ids.get("doi"),
        "openalex_id": ids.get("openalex"),
        "pmid": ids.get("pmid"),
        "pmcid": ids.get("pmcid"),
        "arxiv_id": ids.get("arxiv"),
        "s2_id": ids.get("s2"),
        "title": work.title or "",
        "year": work.year,
        "type": getattr(work.type, "value", None) or work.type,
        "venue": work.venue.name if work.venue is not None else None,
        "abstract": abstract,
        "language": work.language,
        "is_retracted": bool(work.retracted),
        "cited_by": cited_by,
        "topics": topics,
        "authors": authors,
        "referenced_openalex_ids": sorted(set(referenced)),
        "related_openalex_ids": sorted(set(related)),
        "per_source": _per_source(work),
        "sources": sorted((work.records or {}).keys()),
    }


def _merge_fields(row: MapperWork, fields: dict[str, Any], tier: Tier) -> None:
    """Refresh a row from a new fusion: filled fields overwrite, empty
    ones keep the old value (a light refresh must not erase full data)."""
    for key, value in fields.items():
        if value in (None, [], {}):
            continue
        if key in ("referenced_openalex_ids", "related_openalex_ids"):
            merged = sorted(set(getattr(row, key) or []) | set(value))
            setattr(row, key, merged)
        elif key == "topics":
            existing = {(t.get("scheme"), t.get("id")): t for t in (row.topics or [])}
            for topic in value:
                existing[(topic.get("scheme"), topic.get("id"))] = topic
            row.topics = list(existing.values())
        elif key == "authors" and row.authors:
            continue
        else:
            setattr(row, key, value)
    if tier == "full":
        row.tier = "full"
    row.fetched_at = datetime.now(UTC)
    row.fused_at = datetime.now(UTC)


def _per_source(work: Work) -> dict[str, Any]:
    """Per-source field values for the inspector, from the stored source
    records of the work (abstract presence, type, language, cited-by
    count, retraction, license, fwci, citation percentile; DataCite
    related identifiers from the record's links)."""
    keys = []
    for source, record_ids in (work.records or {}).items():
        for record_id in record_ids:
            keys.append((source, EntityKind.WORK, str(record_id)))
    out: dict[str, Any] = {}
    for record in canon_store().records_by_keys(keys):
        facts = record.facts
        if not isinstance(facts, WorkFacts):
            continue  # a work key always adapts to WorkFacts; stay typed
        metrics = facts.metrics
        license = None
        if facts.licenses:
            first = facts.licenses[0]
            license = first.spdx or first.raw or first.family
        entry = out.setdefault(record.source, {})
        entry.update(
            {
                "abstract": bool(facts.abstract),
                "type": getattr(facts.type, "value", None) or facts.type,
                "language": facts.language,
                "cited_by": metrics.cited_by_count if metrics else None,
                "retracted": bool(facts.retracted),
                "license": license,
            }
        )
        if metrics is not None:
            # OpenAlex computes both; other sources leave them None.
            entry["fwci"] = metrics.fwci
            entry["percentile"] = metrics.citation_percentile
        if record.source == "datacite":
            # DataCite relatedIdentifiers (datasets, software, ...); other
            # sources' links are identity or version links, not relations.
            related = [
                {"relation": link.relation, "scheme": link.pid.scheme, "value": link.pid.value}
                for link in (record.links or [])
                if link.relation and link.pid is not None
            ]
            if related:
                entry["related"] = related
    return out


# Row column -> canon record source, for rebuilding the store keys of a
# row's records (the OpenAIRE record id lives only in the store).
_ROW_RECORD_KEYS = (
    ("openalex", "openalex_id"),
    ("crossref", "doi"),
    ("datacite", "doi"),
    ("pubmed", "pmid"),
    ("europepmc", "pmcid"),
    ("arxiv", "arxiv_id"),
    ("semanticscholar", "s2_id"),
)


def row_scheme_columns() -> dict[str, str]:
    """pid scheme -> MapperWork column name, for matching pids to rows."""
    return {scheme: column.key for scheme, column in _COLUMN_OF_SCHEME.items()}


def refuse_rows(
    rows: list[MapperWork], extra_keys: list[tuple[str, EntityKind, str]] | None = None
) -> list[Work]:
    """Re-fuse the stored source records behind these rows into Work
    entities (version grouping and edge roll-up). Keys that name no
    stored record are skipped by the store; ``extra_keys`` adds records
    found by other lookups (version links)."""
    keys = [
        (source, EntityKind.WORK, value)
        for row in rows
        for source, column in _ROW_RECORD_KEYS
        if (value := getattr(row, column))
    ]
    fused = fuse(canon_store().records_by_keys(keys + list(extra_keys or [])))
    return [work for work in fused if isinstance(work, Work)]


def record_keys_for_version_pids(pids: list[tuple[str, str]]) -> list[tuple[str, EntityKind, str]]:
    """Store record keys whose links carry one of these pids as a version
    link, so one work's inspector can find its other versions."""
    store = canon_store()
    return [
        key
        for scheme, value in pids
        for key in store.keys_linking(
            Pid(scheme=scheme, value=value), kind=LinkKind.VERSION, entity=EntityKind.WORK
        )
    ]


async def enrich(session: AsyncSession, work_id: int) -> MapperWork | None:
    """Fetch the free enrichment calls for one work and merge the result
    into ``per_source``: iCite RCR for the PubMed id, DataCite related
    identifiers for the DOI without a stored DataCite record. OpenAlex
    fwci and percentiles ride in the stored record already; this makes
    no paid call."""
    row = await session.get(MapperWork, work_id)
    if row is None:
        return None
    per_source = dict(row.per_source or {})
    tasks: list[Any] = []
    if row.pmid:
        tasks.append(_icite_entry(row.pmid))
    if row.doi and "datacite" not in (row.sources or []):
        tasks.append(_datacite_entry(row.doi))
    for source, fields in await asyncio.gather(*tasks):
        if fields:
            entry = dict(per_source.get(source) or {})
            entry.update(fields)
            per_source[source] = entry
    row.per_source = per_source
    await session.commit()
    return row


async def _icite_entry(pmid: str) -> tuple[str, dict[str, Any]]:
    """(source, fields) from one iCite call; empty fields on failure."""
    try:
        client = await mapper_clients.icite()
        pub = await client.pubs.get(pmid) if client is not None else None
    except Exception:
        logger.info("icite lookup failed for PMID %s", pmid, exc_info=True)
        pub = None
    if pub is None:
        return "icite", {}
    return (
        "icite",
        {
            "rcr": pub.relative_citation_ratio,
            "nih_percentile": pub.nih_percentile,
            "cited_by": pub.citation_count,
            "expected_citations": pub.expected_citations_per_year,
        },
    )


async def _datacite_entry(doi: str) -> tuple[str, dict[str, Any]]:
    """(source, fields) from one DataCite call; empty fields on failure.
    Related identifiers go through the bibliocanon adapter so the shape
    matches the stored-record projection."""
    try:
        client = await mapper_clients.datacite()
        model = await client.dois.get(doi) if client is not None else None
    except Exception:
        logger.info("datacite lookup failed for %s", doi, exc_info=True)
        model = None
    if model is None:
        return "datacite", {}
    from bibliocanon.adapters.work.datacite import to_record as datacite_to_record

    record = datacite_to_record(model, fetched_at=datetime.now(UTC))
    related = [
        {"relation": link.relation, "scheme": link.pid.scheme, "value": link.pid.value}
        for link in (record.links or [])
        if link.relation and link.pid is not None
    ]
    return "datacite", {"related": related} if related else {}


def _oa_key(raw: str | None) -> str | None:
    """The bare OpenAlex id ("W123") from a full URL or a bare id."""
    if not raw or not raw.strip():
        return None
    return raw.strip().rsplit("/", 1)[-1].upper() or None


async def upsert_openalex(session: AsyncSession, works: list[OpenAlexWork]) -> dict[str, int]:
    """Store and project OpenAlex works already fetched (search results):
    adapt through bibliocanon, add to the store, fuse, and merge into
    mapper_works. Returns openalex_id -> row id."""
    if not works:
        return {}
    now = datetime.now(UTC)
    records = [openalex_to_record(work, fetched_at=now) for work in works]
    store = canon_store()
    store.add_records(records)
    store.commit()
    fused_works = fuse(store.records_by_keys([(r.source, r.kind, r.record_id) for r in records]))
    out: dict[str, int] = {}
    for fused in fused_works:
        if not isinstance(fused, Work):
            continue  # a work-records projection fuses to Work only
        row = await project_work(session, fused, "light")
        if row.openalex_id:
            out[row.openalex_id] = row.id
    await session.commit()
    return out


async def get_works(
    session: AsyncSession, ids: list[int], *, include_embedding: bool = False
) -> list[MapperWork]:
    """Rows by mapper_works id, in input order."""
    if not ids:
        return []
    stmt = select(MapperWork).where(MapperWork.id.in_(ids))
    if not include_embedding:
        stmt = stmt.options(defer(MapperWork.embedding), defer(MapperWork.embedding_text_hash))
    result = await session.execute(stmt)
    by_id = {row.id: row for row in result.scalars()}
    return [by_id[i] for i in ids if i in by_id]


def _passage_of(row: MapperWork) -> str:
    """The text an embedding is computed from: title plus abstract."""
    parts = [part for part in (row.title, row.abstract) if part]
    return ". ".join(parts)[:2000]


def _text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


async def embed_texts(texts: list[str]) -> list[list[float]]:
    """bge-small-en-v1.5 passage embeddings (no query prompt), computed in
    a thread so the event loop stays responsive."""

    def _run() -> list[list[float]]:
        # batch 16, not 64: on 2000-char abstracts 64 grew the ONNX arena by
        # 1.6 GB (never returned) and the backend hit its 2 GB limit.
        vectors = embeddings.model().embed(texts, batch_size=16)
        return [[float(v) for v in vec] for vec in vectors]

    return await asyncio.to_thread(_run)


async def ensure_embeddings(session: AsyncSession, ids: list[int]) -> None:
    """Embed rows whose text changed or has no vector yet."""
    if not ids:
        return
    rows = await get_works(session, ids, include_embedding=True)
    todo = []
    for row in rows:
        passage = _passage_of(row)
        if not passage:
            continue
        if row.embedding is None or row.embedding_text_hash != _text_hash(passage):
            todo.append((row, passage))
    if not todo:
        return
    vectors = await embed_texts([p for _row, p in todo])
    for (row, passage), vector in zip(todo, vectors, strict=True):
        row.embedding = vector
        row.embedding_text_hash = _text_hash(passage)
    await session.commit()
