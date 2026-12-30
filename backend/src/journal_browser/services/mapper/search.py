"""Search workspace: one run fans out every enabled method, the results
view fuses and ranks the union (docs/dev/lit-wizard/REVAMP.md).

A run is one job: keyword search and semantic search over the stored
brief and seed titles, plus one ``expansion.expand`` call per enabled
snowball method (references, citing, related, recommendations). The run
then ranks the union from stored data, embeds the top 600 (plus seeds
and kept), embeds the brief, clusters the embedded works, and stores
everything in one ``mapper_artifacts`` row (kind ``search``, key
``run``). ``results()`` answers from stored data only: the signals, the
reciprocal-rank fusion, reasons, clusters, edges and suggestions all
come from the artifact and the project tables, so a poll costs nothing.
"""

import asyncio
import logging
import math
import re
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import numpy as np
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import load_only

from ...config import get_settings
from ...db import get_engine
from ...models import (
    MapperArtifact,
    MapperExpansion,
    MapperJob,
    MapperProject,
    MapperProjectPaper,
    MapperRequest,
    MapperWork,
)
from . import (
    clients,
    costs,
    expansion,
    jobs,
    mapbuild,
    phrases,
    projects,
    requestlog,
    works,
)
from . import (
    compile as compile_mod,
)
from . import (
    edges as edges_service,
)
from . import (
    query as query_mod,
)
from .jobs import JobHandle

logger = logging.getLogger(__name__)

#: Every method of the workspace, in canonical order.
SEARCH_METHODS = ("keyword", "semantic", "references", "citing", "related", "recommended")

#: Method -> the expansion mode that collects it.
_EXPANSION_MODES = (
    ("references", "foundations"),
    ("citing", "new"),
    ("related", "similar"),
    ("recommended", "recommendations"),
)

#: Scope keys a run depends on (the inputs hash covers these).
_SCOPE_KEYS = (
    "year_from",
    "year_to",
    "types",
    "languages",
    "require_abstract",
    "exclude_retracted",
)

#: How the rank fusion weights each signal (REVAMP.md "Ranking").
_WEIGHTS = {
    "similarity": 1.0,
    "seed_links": 1.0,
    "keyword": 0.8,
    "semantic": 0.8,
    "cocitation": 0.6,
    "coupling": 0.6,
    "cited_in_list": 0.5,
}

#: Works the job embeds and clusters, beyond seeds and kept papers.
EMBED_TOP_N = 600

#: via entries kept per result row (one candidate can be linked from
#: dozens of inputs; the browser shows the strongest few).
VIA_CAP = 8


async def start(project_id: str) -> str:
    """Run every enabled method on the stored inputs as one job."""
    return await jobs.start(project_id, "search", lambda handle: _run(handle, project_id))


async def price(session: AsyncSession, project: MapperProject) -> dict[str, Any]:
    """The estimate of the next run, from the OpenAlex price list.

    Keyword search costs two search pages when the tree has terms,
    meaning search one semantic call per query (the brief plus up to 5
    seed titles), and cited-by two filter pages per selection paper
    without a fresh expansion row. Reference lines are free singletons;
    related works and recommendations cost nothing.
    """
    settings = project.settings or {}
    methods = settings.get("methods") or {}
    core = await projects.papers(
        session,
        project.id,
        states=["core"],
        work_options=(load_only(MapperWork.id),),
    )

    calls: dict[str, int] = {}
    per_method = dict.fromkeys(SEARCH_METHODS, 0.0)

    if methods.get("keyword", True):
        compiled = compile_mod.compile(
            project.query_tree or {}, scope=compile_mod.scope_filters(project)
        )
        if compiled["n_terms"] > 0:
            calls["search"] = 2
            per_method["keyword"] = costs.price({"search": 2})

    if methods.get("semantic", True):
        n_queries = (1 if (project.brief or "").strip() else 0) + min(5, len(core))
        if n_queries:
            calls["semantic"] = n_queries
            per_method["semantic"] = costs.price({"semantic": n_queries})

    selection_rows = await projects.papers(
        session,
        project.id,
        states=["core", "included"],
        work_options=(load_only(MapperWork.id, MapperWork.related_openalex_ids),),
    )
    if methods.get("citing", True):
        fresh = await _fresh_citing(session, [work.id for _paper, work in selection_rows])
        missing = len(selection_rows) - len(fresh)
        if missing > 0:
            calls["filter"] = calls.get("filter", 0) + 2 * missing
            per_method["citing"] = costs.price({"filter": 2 * missing})
    if methods.get("related", True):
        no_list = sum(1 for _paper, work in selection_rows if not (work.related_openalex_ids or []))
        n_calls = math.ceil(no_list / 50) if no_list else 0
        if n_calls:
            calls["filter"] = calls.get("filter", 0) + n_calls
            per_method["related"] = costs.price({"filter": n_calls})

    config = get_settings()
    budget_remaining = None
    if config.openalex_api_key:
        budget_remaining = config.mapper_server_budget_usd - await costs.spent_today(
            session, project.id
        )
    return {
        "calls": calls,
        "usd": costs.price(calls),
        "methods": per_method,
        "budget_remaining_usd": budget_remaining,
    }


async def expand(
    session: AsyncSession, project: MapperProject, work_ids: list[int], direction: str
) -> str:
    """Add works to ``settings.expanded`` (snowballed by the next run,
    in the requested direction only) and start the run."""
    settings = dict(project.settings or {})
    entries = [entry for entry in settings.get("expanded") or [] if isinstance(entry, dict)]
    for work_id in work_ids:
        entry = {"work_id": int(work_id), "direction": direction}
        if entry not in entries:
            entries.append(entry)
    settings["expanded"] = entries[-200:]
    await projects.update(session, project, settings=settings)
    return await start(project.id)


async def set_states(
    session: AsyncSession, project_id: str, work_ids: list[int], state: str
) -> int:
    """Set one state on many papers (upsert; missing rows are inserted),
    with one event-log entry for the batch."""
    if not work_ids:
        return 0
    now = datetime.now(UTC)
    values = [
        {
            "project_id": project_id,
            "work_id": int(work_id),
            "state": state,
            "provenance": [],
            "round": 0,
            "updated_at": now,
        }
        for work_id in work_ids
    ]
    stmt = pg_insert(MapperProjectPaper).values(values)
    stmt = stmt.on_conflict_do_update(
        index_elements=["project_id", "work_id"],
        set_={"state": stmt.excluded.state, "updated_at": stmt.excluded.updated_at},
    )
    await session.execute(stmt)
    await session.commit()
    await projects.log_event(session, project_id, "state", {"work_ids": work_ids, "state": state})
    return len(work_ids)


async def autocomplete(q: str) -> list[dict[str, Any]]:
    """OpenAlex work autocomplete for the seed box (free)."""
    client = await clients.openalex()
    rows = await client.autocomplete(q, entity_type="works")
    out: list[dict[str, Any]] = []
    for row in rows:
        short = row.short_id or compile_mod.short_id(row.id or "")
        if not short:
            continue
        out.append(
            {
                "openalex_id": short,
                "title": row.display_name or "",
                "hint": row.hint,
                "cited_by_count": row.cited_by_count,
            }
        )
    return out


# --- the run job --------------------------------------------------------


async def _run(handle: JobHandle, project_id: str) -> dict[str, Any]:
    """Job coroutine: every enabled method, then rank, embed, cluster,
    store the artifact."""
    maker = async_sessionmaker(get_engine(), expire_on_commit=False)
    started_at = datetime.now(UTC)
    async with maker() as session:
        project = await projects.get(session, project_id)
        if project is None:
            raise LookupError(project_id)
        settings = project.settings or {}
        methods = settings.get("methods") or {}
        previous = await _load_run(session, project_id)
        previous_top50 = list((previous or {}).get("top50") or [])

        seed_rows = await projects.papers(
            session,
            project_id,
            states=["core", "included"],
            work_options=(
                load_only(
                    MapperWork.id,
                    MapperWork.openalex_id,
                    MapperWork.doi,
                    MapperWork.referenced_openalex_ids,
                    MapperWork.related_openalex_ids,
                ),
            ),
        )
        seed_works = [work for _paper, work in seed_rows]

        per_method: dict[str, dict[str, Any]] = {
            method: {"found": 0, "note": None} for method in SEARCH_METHODS
        }
        lists: dict[str, list[int]] = {"keyword": [], "semantic": []}

        if methods.get("keyword", True):
            try:
                handle.progress(stage="keyword")
                hits, fetched = await _keyword_search(session, project)
                lists["keyword"] = hits
                per_method["keyword"]["found"] = len(hits)
                if fetched and not hits:
                    per_method["keyword"]["note"] = (
                        f"{fetched} results came back but none could be stored"
                    )
            except Exception as error:
                logger.exception("search keyword method failed (%s)", project_id)
                per_method["keyword"]["note"] = _note(error)

        if methods.get("semantic", True):
            try:
                handle.progress(stage="semantic")
                hits, fetched = await _semantic_search(session, project)
                lists["semantic"] = hits
                per_method["semantic"]["found"] = len(hits)
                if fetched and not hits:
                    per_method["semantic"]["note"] = (
                        f"{fetched} results came back but none could be stored"
                    )
            except Exception as error:
                logger.exception("search semantic method failed (%s)", project_id)
                per_method["semantic"]["note"] = _note(error)

        expanded_rows = await _expanded_rows(session, settings)
        year_types = _year_types(settings)
        for method, mode in _EXPANSION_MODES:
            if not methods.get(method, True):
                continue
            try:
                handle.progress(stage=method)
                direction = expansion.MODES[mode]
                selection = list(seed_works)
                if direction in ("references", "citing"):
                    selection += expanded_rows.get(direction, [])
                out = await expansion.expand(
                    handle, session, project_id, mode, 1, filters=year_types, selection=selection
                )
                per_method[method]["found"] = int(out.get("found_ids", 0))
                if method == "related":
                    per_method[method]["found"] += await expansion.related_search(
                        session, project_id, selection, year_types
                    )
            except Exception as error:
                logger.exception("search method %s failed (%s)", method, project_id)
                per_method[method]["note"] = _note(error)

        # The provisional ranking without similarity picks the works that
        # get embedded.
        handle.progress(stage="ranking")
        ctx = await _collect(session, project, lists)
        scores = _score(ctx, None)
        provisional = sorted(scores, key=lambda wid: (-scores[wid], wid))
        embed_ids = list(dict.fromkeys(provisional[:EMBED_TOP_N] + ctx["s_ids"]))

        handle.progress(stage="embedding")
        await works.ensure_embeddings(session, embed_ids)

        brief_vector: np.ndarray | None = None
        if (project.brief or "").strip():
            brief_vector = np.array(
                (await works.embed_texts([project.brief.strip()]))[0], dtype=float
            )

        similarity = _similarities(ctx, brief_vector)
        scores = _score(ctx, similarity)

        handle.progress(stage="embedding")
        layout, clusters = await _cluster_embedded(ctx, embed_ids)

        await requestlog.flush()
        usd = await _spent_between(session, project_id, started_at)
        order = _final_order(ctx, scores)
        finished_at = datetime.now(UTC)
        await projects.put_artifact(
            session,
            project_id,
            "search",
            "run",
            {
                "inputs_hash": _inputs_hash(project, ctx["s_ids"], ctx["excl_ids"]),
                "started_at": started_at.isoformat(),
                "finished_at": finished_at.isoformat(),
                "lists": lists,
                "per_method": per_method,
                "usd": usd,
                "brief_embedding": (
                    [float(value) for value in brief_vector] if brief_vector is not None else None
                ),
                "previous_top50": previous_top50,
                "top50": order[:50],
                "layout": layout,
                "clusters": clusters,
            },
        )
        return {
            "found": {method: row["found"] for method, row in per_method.items()},
            "top50": order[:50],
            "usd": usd,
            "clusters": len(clusters),
        }


async def _keyword_search(session: AsyncSession, project: MapperProject) -> tuple[list[int], int]:
    """Compiled search terms plus scope, relevance sort, top 200.

    Returns the ranked mapper_works ids of the hits (deduplicated) and
    how many raw results the API returned; every hit lands as a project
    candidate."""
    scope = compile_mod.scope_filters(project)
    compiled = compile_mod.compile(project.query_tree or {}, scope=scope)
    if compiled["n_terms"] == 0:
        return [], 0
    client = await clients.openalex()
    results: list[Any] = []
    for page_no in (1, 2):
        page = await client.works.search(
            compiled["filter"],
            sort="relevance_score:desc",
            page=page_no,
            page_size=100,
            select=expansion.RICH_SELECT,
        )
        batch = list(page.results) if page else []
        results.extend(batch)
        if len(batch) < 100:
            break
    projected = await works.upsert_openalex(session, results)
    ordered: list[int] = []
    for row in results:
        row_id = projected.get(works._oa_key(row.id))
        if row_id is not None and row_id not in ordered:
            ordered.append(row_id)
    await projects.add_candidates(
        session, project.id, ordered, via="search", direction="keyword", source="openalex"
    )
    return ordered, len(results)


async def _semantic_search(session: AsyncSession, project: MapperProject) -> tuple[list[int], int]:
    """Semantic search with the brief and the titles of up to 5 core
    seeds (oldest first), one call per query at the 1 req/s pace.

    Semantic search accepts only whitelisted filters: a scoped call that
    errors retries without filters and drops out-of-scope rows locally.
    A work's rank is its best rank across queries."""
    queries: list[str] = []
    brief = (project.brief or "").strip()
    if brief:
        queries.append(brief)
    core = await projects.papers(
        session,
        project.id,
        states=["core"],
        work_options=(load_only(MapperWork.id, MapperWork.title),),
    )
    epoch = datetime.min.replace(tzinfo=UTC)
    core.sort(key=lambda pair: pair[0].updated_at or epoch)
    queries += [work.title for _paper, work in core[:5] if work.title]
    if not queries:
        return [], 0

    settings = project.settings or {}
    scope_check = {
        "year_from": settings.get("year_from"),
        "year_to": settings.get("year_to"),
        "types": settings.get("types") or [],
    }
    filters = compile_mod.scope_filters(project) or None
    client = await clients.openalex()
    last_call = [0.0]
    best: dict[int, int] = {}
    fetched = 0
    for q in queries:
        rows, failed = await _semantic_page(client, q, filters, last_call)
        if failed and filters:
            # Semantic search takes only whitelisted filters: retry
            # unscoped and drop out-of-scope rows locally.
            rows, _failed = await _semantic_page(client, q, None, last_call)
            rows = [
                row
                for row in rows
                if expansion._in_scope(row.publication_year, row.type, scope_check)
            ]
        fetched += len(rows)
        projected = await works.upsert_openalex(session, rows)
        for rank, row in enumerate(rows, 1):
            row_id = projected.get(works._oa_key(row.id))
            if row_id is not None:
                best[row_id] = min(best.get(row_id, 10**9), rank)
    ordered = sorted(best, key=lambda row_id: best[row_id])
    await projects.add_candidates(
        session, project.id, ordered, via="search", direction="semantic", source="openalex"
    )
    return ordered, fetched


async def _semantic_page(
    client: Any, q: str, filters: dict[str, Any] | None, last_call: list[float]
) -> tuple[list[Any], bool]:
    """One semantic-search page, paced at the 1 req/s limit. Returns the
    rows and whether the call failed."""
    await _pace(last_call)
    try:
        page = await client.works.search_scoped(
            q, scope="semantic", page_size=50, select=expansion.RICH_SELECT, filters=filters
        )
        return list(page.results), False
    except Exception:
        logger.info("semantic search failed (filters=%s)", bool(filters), exc_info=True)
        return [], True


async def _pace(last_call: list[float]) -> None:
    """Keep semantic calls at least one second apart (1 req/s limit)."""
    wait = 1.0 - (time.monotonic() - last_call[0])
    if wait > 0:
        await asyncio.sleep(wait)
    last_call[0] = time.monotonic()


async def _expanded_rows(
    session: AsyncSession, settings: dict[str, Any]
) -> dict[str, list[MapperWork]]:
    """The expanded works of settings.expanded, grouped by direction."""
    ids_by_direction: dict[str, list[int]] = {"references": [], "citing": []}
    for entry in settings.get("expanded") or []:
        if not isinstance(entry, dict):
            continue
        direction = entry.get("direction")
        work_id = entry.get("work_id")
        if direction in ids_by_direction and work_id is not None:
            ids_by_direction[direction].append(int(work_id))
    all_ids = sorted({wid for ids in ids_by_direction.values() for wid in ids})
    by_id = {row.id: row for row in await works.get_works(session, all_ids, include_embedding=True)}
    return {
        direction: [by_id[wid] for wid in ids if wid in by_id]
        for direction, ids in ids_by_direction.items()
    }


def _year_types(settings: dict[str, Any]) -> dict[str, Any]:
    """The expansion scope (year range and work types) from settings."""
    return {
        "year_from": settings.get("year_from"),
        "year_to": settings.get("year_to"),
        "types": settings.get("types") or [],
    }


def _inputs_hash(project: MapperProject, s_ids: list[int], excl_ids: list[int]) -> str:
    """Short hash of everything a run depends on: the brief, the query
    tree, the scope settings, the method switches, the expanded works,
    and the seed and excluded ids."""
    settings = project.settings or {}
    scope = {key: settings.get(key) for key in _SCOPE_KEYS if settings.get(key) is not None}
    return projects.input_hash(
        project.brief or "",
        project.query_tree or {},
        scope,
        settings.get("methods") or {},
        settings.get("expanded") or [],
        sorted(s_ids),
        sorted(excl_ids),
    )


def _note(error: Exception) -> str:
    """Short per-method failure note for the artifact."""
    return f"{error.__class__.__name__}: {error}"[:200]


async def _fresh_citing(session: AsyncSession, work_ids: list[int]) -> set[int]:
    """Selection works whose citing expansion row is inside the
    freshness window: their citing pages replay from stored data."""
    if not work_ids:
        return set()
    limit = datetime.now(UTC) - timedelta(days=get_settings().mapper_freshness_days)
    result = await session.execute(
        select(MapperExpansion.work_id).where(
            MapperExpansion.work_id.in_(work_ids),
            MapperExpansion.direction == "citing",
            MapperExpansion.source == "openalex",
            MapperExpansion.expanded_at >= limit,
        )
    )
    return set(result.scalars())


async def _load_run(session: AsyncSession, project_id: str) -> dict[str, Any] | None:
    result = await session.execute(
        select(MapperArtifact).where(
            MapperArtifact.project_id == project_id,
            MapperArtifact.kind == "search",
            MapperArtifact.key == "run",
        )
    )
    row = result.scalar_one_or_none()
    return dict(row.data) if row is not None and row.data else None


async def _spent_between(session: AsyncSession, project_id: str, started_at: datetime) -> float:
    """USD the project's calls drew during the run (the request log is
    flushed first so the queued rows count)."""
    total = await session.scalar(
        select(func.sum(MapperRequest.cost_usd)).where(
            MapperRequest.project_id == project_id, MapperRequest.created_at >= started_at
        )
    )
    return round(float(total or 0.0), 6)


# --- stored-data ranking (shared by the job and results()) --------------


async def _collect(
    session: AsyncSession, project: MapperProject, lists: dict[str, list[int]]
) -> dict[str, Any]:
    """Everything the ranking needs, from stored data: the papers, the
    local edges, the reference sets, per-method membership with the
    inputs that produced it, and the link signals."""
    pairs = await projects.papers(
        session,
        project.id,
        work_options=(
            load_only(
                MapperWork.id,
                MapperWork.title,
                MapperWork.abstract,
                MapperWork.authors,
                MapperWork.year,
                MapperWork.type,
                MapperWork.venue,
                MapperWork.doi,
                MapperWork.openalex_id,
                MapperWork.cited_by,
                MapperWork.is_retracted,
                MapperWork.topics,
                MapperWork.referenced_openalex_ids,
                MapperWork.related_openalex_ids,
                MapperWork.embedding,
            ),
        ),
    )
    rows: dict[int, MapperWork] = {}
    papers: dict[int, Any] = {}
    core_ids: list[int] = []
    kept_ids: list[int] = []
    excl_ids: list[int] = []
    for paper, work in pairs:
        rows[work.id] = work
        papers[work.id] = paper
        if paper.state == "core":
            core_ids.append(work.id)
        elif paper.state == "included":
            kept_ids.append(work.id)
        elif paper.state == "excluded":
            excl_ids.append(work.id)
    s_ids = core_ids + kept_ids
    s_set = set(s_ids)
    excl_set = set(excl_ids)

    edges = await edges_service.edges_between(session, sorted(rows))
    out_edges: dict[int, set[int]] = {}
    in_edges: dict[int, set[int]] = {}
    for edge in edges:
        out_edges.setdefault(edge.citing_id, set()).add(edge.cited_id)
        in_edges.setdefault(edge.cited_id, set()).add(edge.citing_id)

    # Reference sets: the stored reference list plus the ids of works the
    # stored edges point at (edges found by other sources name works the
    # list may lack).
    refs: dict[int, set[str]] = {
        work_id: set(work.referenced_openalex_ids or []) for work_id, work in rows.items()
    }
    oa_to_row = {work.openalex_id: work_id for work_id, work in rows.items() if work.openalex_id}
    for edge in edges:
        cited = rows.get(edge.cited_id)
        if cited is not None and cited.openalex_id:
            refs.setdefault(edge.citing_id, set()).add(cited.openalex_id)
    ref_index: dict[str, set[int]] = {}
    for work_id, work_refs in refs.items():
        for oa in work_refs:
            ref_index.setdefault(oa, set()).add(work_id)
    virtual_refs: set[str] = set()
    for work_id in s_ids:
        virtual_refs |= refs.get(work_id, set())

    # Method membership and via entries.
    methods: dict[int, set[str]] = {}
    vias: dict[int, list[dict[str, Any]]] = {}

    def add_hit(
        work_id: int, method: str, from_id: int | None = None, rank: int | None = None
    ) -> None:
        methods.setdefault(work_id, set()).add(method)
        entry = {"method": method, "from_work_id": from_id, "rank": rank}
        known = vias.setdefault(work_id, [])
        if entry not in known:
            known.append(entry)

    for rank, work_id in enumerate(lists.get("keyword") or [], 1):
        if work_id in rows:
            add_hit(work_id, "keyword", None, rank)
    for rank, work_id in enumerate(lists.get("semantic") or [], 1):
        if work_id in rows:
            add_hit(work_id, "semantic", None, rank)

    for work_id in s_ids:
        for oa in refs.get(work_id, ()):
            target = oa_to_row.get(oa)
            if target is not None and target != work_id:
                add_hit(target, "references", work_id)
        for target in out_edges.get(work_id, ()):
            if target != work_id:
                add_hit(target, "references", work_id)
        for source in in_edges.get(work_id, ()):
            if source != work_id:
                add_hit(source, "citing", work_id)
        work = rows[work_id]
        for oa in work.related_openalex_ids or []:
            target = oa_to_row.get(oa)
            if target is not None and target != work_id:
                add_hit(target, "related", work_id)

    # Expanded works snowball in their own direction, from their own row.
    for entry in (project.settings or {}).get("expanded") or []:
        if not isinstance(entry, dict):
            continue
        direction = entry.get("direction")
        work_id = entry.get("work_id")
        if work_id is None or direction not in ("references", "citing") or work_id not in rows:
            continue
        work_id = int(work_id)
        if direction == "references":
            for oa in refs.get(work_id, ()):
                target = oa_to_row.get(oa)
                if target is not None and target != work_id:
                    add_hit(target, "references", work_id)
            for target in out_edges.get(work_id, ()):
                if target != work_id:
                    add_hit(target, "references", work_id)
        else:
            for source in in_edges.get(work_id, ()):
                if source != work_id:
                    add_hit(source, "citing", work_id)

    for work_id, paper in papers.items():
        for entry in paper.provenance or []:
            if not isinstance(entry, dict):
                continue
            if entry.get("source") == "semanticscholar":
                add_hit(work_id, "recommended", entry.get("from_work_id"))
            elif entry.get("direction") == "related" and entry.get("source") == "openalex":
                add_hit(work_id, "related", entry.get("from_work_id"))

    universe = set(methods) | s_set

    # Signals.
    keyword_rank = {wid: rank for rank, wid in enumerate(lists.get("keyword") or [], 1)}
    semantic_rank = {wid: rank for rank, wid in enumerate(lists.get("semantic") or [], 1)}

    # How many selection works name each reference (the Salton term).
    n_s_ref: dict[str, int] = {}
    for work_id in s_ids:
        for oa in refs.get(work_id, ()):
            n_s_ref[oa] = n_s_ref.get(oa, 0) + 1
    ref_degree: dict[str, int] = {}
    for work_id in universe:
        for oa in refs.get(work_id, ()):
            ref_degree[oa] = ref_degree.get(oa, 0) + 1

    cites_seeds: dict[int, int] = {}
    cited_by_seeds: dict[int, int] = {}
    cocitation: dict[int, float] = {}
    coupling: dict[int, float] = {}
    for work_id in universe:
        work = rows[work_id]
        work_refs = refs.get(work_id, set())
        targets = out_edges.get(work_id, set())
        cites = 0
        cited = 0
        for seed_id in s_ids:
            seed = rows[seed_id]
            if seed_id in targets or (seed.openalex_id and seed.openalex_id in work_refs):
                cites += 1
            if work_id in out_edges.get(seed_id, ()) or (
                work.openalex_id and work.openalex_id in refs.get(seed_id, set())
            ):
                cited += 1
        cites_seeds[work_id] = cites
        cited_by_seeds[work_id] = cited

        # Salton against the virtual paper that cites all of S: the
        # shared references plus the stored edges into S.
        shared_sum = sum(n_s_ref.get(oa, 0) for oa in work_refs) + len(targets & s_set)
        coc = _salton(shared_sum, len(work_refs), len(virtual_refs))
        if coc > 0:
            cocitation[work_id] = coc
        coup = sum(1.0 / math.log(1.0 + ref_degree.get(oa, 1)) for oa in work_refs & virtual_refs)
        if coup > 0:
            coupling[work_id] = coup

    # forward[w] = works w cites (by stored edge or reference list).
    forward: dict[int, set[int]] = {}
    for work_id in universe:
        targets = set(out_edges.get(work_id, ()))
        for oa in refs.get(work_id, ()):
            target = oa_to_row.get(oa)
            if target is not None:
                targets.add(target)
        forward[work_id] = targets - {work_id}
    cited_in_list: dict[int, int] = {}
    for work_id in universe:
        cited_in_list[work_id] = sum(
            1 for source in forward[work_id] if source in universe and work_id in forward[source]
        )

    excluded_share: dict[int, float] = {}
    for work_id in universe:
        work = rows[work_id]
        linked = set(forward[work_id]) | set(in_edges.get(work_id, ()))
        if work.openalex_id:
            linked |= ref_index.get(work.openalex_id, set())
        linked -= {work_id}
        hits = linked & (s_set | excl_set)
        excluded_share[work_id] = (len(hits & excl_set) / len(hits)) if hits else 0.0

    return {
        "rows": rows,
        "papers": papers,
        "core_ids": core_ids,
        "kept_ids": kept_ids,
        "s_ids": s_ids,
        "excl_ids": excl_ids,
        "edges": edges,
        "oa_to_row": oa_to_row,
        "methods": methods,
        "vias": vias,
        "keyword_rank": keyword_rank,
        "semantic_rank": semantic_rank,
        "cites_seeds": cites_seeds,
        "cited_by_seeds": cited_by_seeds,
        "cocitation": cocitation,
        "coupling": coupling,
        "cited_in_list": cited_in_list,
        "excluded_share": excluded_share,
        "universe": universe,
        "virtual_refs": virtual_refs,
    }


def _salton(shared: float, left: int, right: int) -> float:
    """|A n B| / sqrt(|A| x |B|); 0 when a side is empty."""
    if not left or not right:
        return 0.0
    return shared / math.sqrt(left * right)


def _signal_ranks(
    ctx: dict[str, Any], similarity: dict[int, float] | None
) -> dict[str, dict[int, int]]:
    """Per signal, each work's rank: keyword and meaning search carry
    their own method rank; the count signals are ranked by value, ties
    sharing the best rank."""
    seed_links = {
        wid: ctx["cites_seeds"][wid] + ctx["cited_by_seeds"][wid] for wid in ctx["universe"]
    }
    values: dict[str, dict[int, float]] = {
        "seed_links": {wid: float(v) for wid, v in seed_links.items() if v > 0},
        "cocitation": {wid: v for wid, v in ctx["cocitation"].items() if v > 0},
        "coupling": {wid: v for wid, v in ctx["coupling"].items() if v > 0},
        "cited_in_list": {wid: float(v) for wid, v in ctx["cited_in_list"].items() if v > 0},
    }
    if similarity:
        values["similarity"] = dict(similarity.items())
    ranks = {
        "keyword": dict(ctx["keyword_rank"]),
        "semantic": dict(ctx["semantic_rank"]),
    }
    ranks.update({name: _competition_ranks(vals) for name, vals in values.items()})
    return ranks


def _competition_ranks(values: dict[int, float]) -> dict[int, int]:
    """1-based ranks, largest value first; ties share the best rank."""
    out: dict[int, int] = {}
    rank = 0
    previous: float | None = None
    for position, (work_id, value) in enumerate(
        sorted(values.items(), key=lambda kv: (-kv[1], kv[0])), 1
    ):
        if value != previous:
            rank = position
            previous = value
        out[work_id] = rank
    return out


def _score(ctx: dict[str, Any], similarity: dict[int, float] | None) -> dict[int, float]:
    """The reciprocal-rank fusion score per universe work.

    score = sum(w / (60 + rank)) over present signals, times
    (1 - 0.5 x excluded_share). Unscaled here; rows scale to 0-100."""
    ranks = _signal_ranks(ctx, similarity)
    scores: dict[int, float] = {}
    for work_id in ctx["universe"]:
        total = 0.0
        for name, weight in _WEIGHTS.items():
            rank = ranks.get(name, {}).get(work_id)
            if rank is not None:
                total += weight / (60 + rank)
        penalty = 1.0 - 0.5 * ctx["excluded_share"].get(work_id, 0.0)
        scores[work_id] = total * penalty
    return scores


def _embedding_map(rows: dict[int, MapperWork], work_ids: list[int]) -> dict[int, np.ndarray]:
    out: dict[int, np.ndarray] = {}
    for work_id in work_ids:
        vector = rows[work_id].embedding
        if vector is not None:
            out[work_id] = np.array(list(vector), dtype=float)
    return out


def _rocchio_vector(
    core: list[np.ndarray],
    brief: np.ndarray | None,
    kept: list[np.ndarray],
    excluded: list[np.ndarray],
) -> np.ndarray | None:
    """core centroid (the brief counts as a core vector) + 0.75 x kept
    centroid - 0.15 x excluded centroid; None without core inputs."""
    if not core and brief is None:
        return None
    size = len(brief) if brief is not None else len(core[0])
    vector = np.zeros(size)
    if core or brief is not None:
        vector = vector + 1.0 * np.mean(
            np.array(core + ([brief] if brief is not None else [])), axis=0
        )
    if kept:
        vector = vector + 0.75 * np.mean(np.array(kept), axis=0)
    if excluded:
        vector = vector - 0.15 * np.mean(np.array(excluded), axis=0)
    return vector


def _similarities(ctx: dict[str, Any], brief_vector: np.ndarray | None) -> dict[int, float]:
    """Cosine between each embedded universe work and the Rocchio
    vector, from stored embeddings."""
    rows = ctx["rows"]
    core = _embedding_map(rows, ctx["core_ids"])
    kept = _embedding_map(rows, ctx["kept_ids"])
    excluded = _embedding_map(rows, ctx["excl_ids"])
    rocchio = _rocchio_vector(
        list(core.values()), brief_vector, list(kept.values()), list(excluded.values())
    )
    if rocchio is None:
        return {}
    norm_rocchio = float(np.linalg.norm(rocchio))
    if norm_rocchio == 0:
        return {}
    out: dict[int, float] = {}
    for work_id in ctx["universe"]:
        vector = rows[work_id].embedding
        if vector is None:
            continue
        vec = np.array(list(vector), dtype=float)
        norm = float(np.linalg.norm(vec))
        if norm == 0:
            continue
        out[work_id] = float(np.dot(vec, rocchio) / (norm * norm_rocchio))
    return out


async def _cluster_embedded(
    ctx: dict[str, Any], embed_ids: list[int]
) -> tuple[dict[str, list[Any]], list[dict[str, Any]]]:
    """2D layout plus labelled clusters over the embedded works. The
    cluster count is sqrt(n/2), clamped to 3..12; a label joins the two
    top cTF-IDF terms."""
    rows = ctx["rows"]
    embedded = [wid for wid in embed_ids if rows[wid].embedding is not None]
    if not embedded:
        return {}, []
    matrix = np.array([np.array(list(rows[wid].embedding), dtype=float) for wid in embedded])
    k = int(min(12, max(3, round(math.sqrt(len(embedded) / 2)))))
    xy, labels = await asyncio.to_thread(mapbuild._cluster, matrix, {"k": k})
    texts = [f"{rows[wid].title}. {(rows[wid].abstract or '')[:1200]}" for wid in embedded]
    terms = await asyncio.to_thread(mapbuild._ctfidf_labels, texts, labels, k)

    layout = {
        str(wid): [float(xy[i][0]), float(xy[i][1]), int(labels[i])]
        for i, wid in enumerate(embedded)
    }
    clusters: list[dict[str, Any]] = []
    for c in range(int(labels.max()) + 1):
        cluster_terms = [str(term) for term in terms.get(c, [])]
        clusters.append(
            {
                "id": c,
                "label": _cluster_label(cluster_terms) or f"Cluster {c + 1}",
                "terms": cluster_terms[:6],
            }
        )
    return layout, clusters


_CLUSTER_STOP = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "from",
        "using",
        "based",
        "via",
        "towards",
        "toward",
        "zur",
        "und",
        "der",
        "die",
        "das",
        "von",
        "des",
        "bei",
        "auf",
        "fur",
        "für",
        "et",
        "de",
        "la",
        "el",
        "los",
        "las",
        "dos",
        "una",
        "uno",
    }
)


def _cluster_label(term_list: list[str]) -> str:
    """One or two terms that name the cluster: no doubled words, no term
    contained in the term it would be joined with."""
    picked: list[str] = []
    for term in term_list:
        words = [w for w in term.lower().split() if w not in _CLUSTER_STOP and len(w) > 2]
        if not words:
            continue
        cleaned = " ".join(words)
        if any(cleaned in other or other in cleaned for other in picked):
            continue
        if len(set(words)) < len(words):
            continue  # "reinforcement reinforcement learning"
        picked.append(cleaned)
        if len(picked) == 2 and any(" " in other for other in picked):
            break  # one bigram already says it
        if len(picked) == 2:
            break
    return " ".join(picked)


def _final_order(ctx: dict[str, Any], scores: dict[int, float]) -> list[int]:
    """The top 1500 by score, then every remaining seed and excluded
    paper (they always appear in the list)."""
    ordered = sorted(ctx["universe"], key=lambda wid: (-scores.get(wid, 0.0), wid))
    top = ordered[:1500]
    seen = set(top)
    tail = [wid for wid in ctx["s_ids"] + ctx["excl_ids"] if wid not in seen]
    return top + tail


# --- results ------------------------------------------------------------


async def results(session: AsyncSession, project: MapperProject) -> dict[str, Any]:
    """The ranked union of every method's hits, from stored data only."""
    artifact = await _load_run(session, project.id) or {}
    lists = {
        "keyword": [int(wid) for wid in artifact.get("lists", {}).get("keyword") or []],
        "semantic": [int(wid) for wid in artifact.get("lists", {}).get("semantic") or []],
    }
    ctx = await _collect(session, project, lists)

    brief_vector = None
    if artifact.get("brief_embedding"):
        brief_vector = np.array(artifact["brief_embedding"], dtype=float)
    similarity = _similarities(ctx, brief_vector)
    scores = _score(ctx, similarity)
    ranks = _signal_ranks(ctx, similarity)

    order = _final_order(ctx, scores)
    best = max((scores.get(wid, 0.0) for wid in order), default=0.0)
    layout: dict[str, list[Any]] = artifact.get("layout") or {}
    previous_top50 = {int(wid) for wid in artifact.get("previous_top50") or []}

    rows_out: list[dict[str, Any]] = []
    for rank, work_id in enumerate(order, 1):
        work = ctx["rows"][work_id]
        scaled = (100.0 * scores.get(work_id, 0.0) / best) if best > 0 else 0.0
        placed = layout.get(str(work_id))
        rows_out.append(
            {
                "work_id": work_id,
                "state": ctx["papers"][work_id].state,
                "rank": rank,
                "score": round(scaled, 2),
                "title": work.title,
                "authors": [
                    author["name"] for author in (work.authors or [])[:3] if author.get("name")
                ],
                "year": work.year,
                "type": work.type,
                "venue": work.venue,
                "doi": work.doi,
                "openalex_id": work.openalex_id,
                "cited_by_count": int((work.cited_by or {}).get("openalex", 0) or 0),
                "is_retracted": bool(work.is_retracted),
                "has_abstract": bool(work.abstract),
                "topic": _topic_name(work),
                "methods": [
                    method for method in SEARCH_METHODS if method in ctx["methods"].get(work_id, ())
                ],
                "via": _vias(ctx, work_id),
                "signals": _signals_out(ctx, work_id, similarity.get(work_id)),
                "reasons": _reasons(ctx, work_id, similarity, ranks),
                "cluster": int(placed[2]) if placed else None,
                "x": float(placed[0]) if placed else None,
                "y": float(placed[1]) if placed else None,
                "new": bool(previous_top50) and work_id not in previous_top50,
            }
        )

    scaled = {wid: (100.0 * score / best if best > 0 else 0.0) for wid, score in scores.items()}
    return {
        "run": await _run_out(session, project, artifact, ctx),
        "results": rows_out,
        "clusters": _clusters_out(ctx, artifact, scaled),
        "edges": _edges_out(ctx, order[:300]),
        "suggestions": _suggestions(ctx, project, order, scaled, artifact),
        "counts": {
            "seeds": len(ctx["core_ids"]),
            "kept": len(ctx["kept_ids"]),
            "excluded": len(ctx["excl_ids"]),
            "candidates": sum(1 for paper in ctx["papers"].values() if paper.state == "candidate"),
        },
    }


def _topic_name(work: MapperWork) -> str | None:
    for topic in work.topics or []:
        if str(topic.get("scheme") or "").startswith("openalex"):
            return topic.get("name")
    return (work.topics or [{}])[0].get("name")


def _vias(ctx: dict[str, Any], work_id: int) -> list[dict[str, Any]]:
    """The via entries of one row, strongest first: seeds before kept
    inputs, then canonical method order."""
    entries = list(ctx["vias"].get(work_id, ()))
    core = set(ctx["core_ids"])
    order = {method: i for i, method in enumerate(SEARCH_METHODS)}
    entries.sort(
        key=lambda e: (
            0 if e.get("from_work_id") in core else 1,
            order.get(e["method"], 99),
            e.get("from_work_id") or 0,
            e.get("rank") or 0,
        )
    )
    return entries[:VIA_CAP]


def _signals_out(ctx: dict[str, Any], work_id: int, similarity: float | None) -> dict[str, Any]:
    return {
        "keyword_rank": ctx["keyword_rank"].get(work_id),
        "semantic_rank": ctx["semantic_rank"].get(work_id),
        "cites_seeds": ctx["cites_seeds"].get(work_id, 0),
        "cited_by_seeds": ctx["cited_by_seeds"].get(work_id, 0),
        "cocitation": round(ctx["cocitation"].get(work_id, 0.0), 4),
        "coupling": round(ctx["coupling"].get(work_id, 0.0), 4),
        "similarity": round(similarity, 4) if similarity is not None else None,
        "cited_in_list": ctx["cited_in_list"].get(work_id, 0),
        "excluded_share": round(ctx["excluded_share"].get(work_id, 0.0), 4),
    }


def _reasons(
    ctx: dict[str, Any],
    work_id: int,
    similarity: dict[int, float] | None,
    ranks: dict[str, dict[int, int]],
) -> list[dict[str, Any]]:
    """Top three contributing signals as plain-language reasons, plus a
    note when a snowball method is the only way the work was found, and
    when three or more methods agree. ``ranks`` is `_signal_ranks`."""
    contributions: list[tuple[str, float]] = []
    for name in _WEIGHTS:
        rank = ranks.get(name, {}).get(work_id)
        if rank is not None:
            contributions.append((name, _WEIGHTS[name] / (60 + rank)))
    contributions.sort(key=lambda item: (-item[1], item[0]))

    reasons: list[dict[str, Any]] = []
    n_s = len(ctx["s_ids"])
    for name, _contribution in contributions[:3]:
        if name == "seed_links":
            cites = ctx["cites_seeds"].get(work_id, 0)
            cited_by = ctx["cited_by_seeds"].get(work_id, 0)
            if cited_by >= cites:
                reasons.append({"kind": "cited_by_seeds", "value": cited_by, "of": n_s})
            else:
                reasons.append({"kind": "cites_seeds", "value": cites, "of": n_s})
        elif name == "keyword":
            reasons.append({"kind": "keyword_rank", "value": ctx["keyword_rank"][work_id]})
        elif name == "semantic":
            reasons.append({"kind": "semantic_rank", "value": ctx["semantic_rank"][work_id]})
        elif name == "similarity":
            value = (similarity or {}).get(work_id)
            reasons.append({"kind": "similar", "value": round(float(value or 0.0), 4)})
        elif name == "cocitation":
            reasons.append({"kind": "cocited", "value": round(ctx["cocitation"][work_id], 4)})
        elif name == "coupling":
            reasons.append({"kind": "shared_refs", "value": round(ctx["coupling"][work_id], 4)})
        elif name == "cited_in_list":
            reasons.append({"kind": "cited_in_list", "value": ctx["cited_in_list"][work_id]})

    hit_methods = ctx["methods"].get(work_id, set())
    if hit_methods == {"related"}:
        reasons.append({"kind": "related", "value": 1.0})
    elif hit_methods == {"recommended"}:
        reasons.append({"kind": "recommended", "value": 1.0})
    if len(hit_methods) >= 3:
        reasons.append({"kind": "many_methods", "value": float(len(hit_methods))})
    return reasons


def _edges_out(ctx: dict[str, Any], top_rows: list[int]) -> list[list[int]]:
    """Stored edges plus reference-list links among the top 300 and the
    seeds."""
    keep = set(top_rows) | set(ctx["s_ids"])
    pairs: set[tuple[int, int]] = set()
    for edge in ctx["edges"]:
        if edge.citing_id in keep and edge.cited_id in keep:
            pairs.add((edge.citing_id, edge.cited_id))
    for work_id in keep:
        work = ctx["rows"].get(work_id)
        if work is None:
            continue
        for oa in work.referenced_openalex_ids or []:
            cited = ctx["oa_to_row"].get(oa)
            if cited is not None and cited in keep and cited != work_id:
                pairs.add((work_id, cited))
    return [[citing, cited] for citing, cited in sorted(pairs)]


def _clusters_out(
    ctx: dict[str, Any], artifact: dict[str, Any], scaled: dict[int, float]
) -> list[dict[str, Any]]:
    """The stored clusters with their size, seed/kept membership and the
    mean scaled score of their members."""
    layout: dict[str, list[Any]] = artifact.get("layout") or {}
    members: dict[int, list[int]] = {}
    for work_id, placed in layout.items():
        members.setdefault(int(placed[2]), []).append(int(work_id))
    core = set(ctx["core_ids"])
    kept = set(ctx["kept_ids"])
    out: list[dict[str, Any]] = []
    for cluster in artifact.get("clusters") or []:
        ids = members.get(int(cluster["id"]), [])
        member_scores = [scaled[wid] for wid in ids if wid in scaled]
        out.append(
            {
                "id": int(cluster["id"]),
                "label": cluster.get("label") or "",
                "terms": list(cluster.get("terms") or []),
                "size": len(ids),
                "seeds": sum(1 for wid in ids if wid in core),
                "kept": sum(1 for wid in ids if wid in kept),
                "mean_score": (
                    round(sum(member_scores) / len(member_scores), 2) if member_scores else 0.0
                ),
            }
        )
    return out


def _suggestions(
    ctx: dict[str, Any],
    project: MapperProject,
    order: list[int],
    scaled: dict[int, float],
    artifact: dict[str, Any],
) -> dict[str, Any]:
    """Stored-data suggestions: seeds to promote, terms to add, seeds the
    terms miss, off-topic clusters, saturation."""
    candidate_rows = [wid for wid in order if ctx["papers"][wid].state == "candidate"]
    brief_vector = None
    if artifact.get("brief_embedding"):
        brief_vector = np.array(artifact["brief_embedding"], dtype=float)
    similarity = _similarities(ctx, brief_vector)
    with_sim = [similarity[wid] for wid in candidate_rows if wid in similarity]
    seed_picks: list[int] = []
    if with_sim:
        median = float(np.median(with_sim))
        linked = [
            wid
            for wid in candidate_rows
            if ctx["cites_seeds"].get(wid, 0) + ctx["cited_by_seeds"].get(wid, 0) >= 1
            and similarity.get(wid, 0.0) >= median
        ]
        seed_picks = sorted(linked, key=lambda wid: (-scaled.get(wid, 0.0), wid))[:5]

    mean_score = float(np.mean([scaled.get(wid, 0.0) for wid in order])) if order else 0.0
    off_topic = [
        cluster["id"]
        for cluster in _clusters_out(ctx, artifact, scaled)
        if cluster["seeds"] == 0
        and cluster["kept"] == 0
        and cluster["mean_score"] < 0.5 * mean_score
    ]

    previous_top50 = {int(wid) for wid in artifact.get("previous_top50") or []}
    return {
        "seeds": seed_picks,
        "terms": _term_suggestions(ctx, project, order),
        "missed_seeds": _missed_seeds(ctx, project),
        "off_topic_clusters": off_topic,
        "saturation": {
            "new_in_top50": sum(1 for wid in order[:50] if wid not in previous_top50),
            "has_previous": bool(previous_top50),
        },
    }


def _term_suggestions(
    ctx: dict[str, Any], project: MapperProject, order: list[int]
) -> list[dict[str, Any]]:
    """N-gram phrases mined from the seeds' and top results' texts,
    frequent in the top results but absent from the search tree, up to
    8; OpenAlex topic names (no field/domain/concept names) fill the
    rest."""
    existing = {term["text"].lower() for term in query_mod.terms_of(project.query_tree or {})}
    brief_words = set(re.findall(r"[a-z]{3,}", (project.brief or "").lower()))

    def covered(name: str) -> bool:
        lowered = name.lower()
        if lowered in existing or any(term in lowered for term in existing):
            return True
        return all(word in brief_words for word in re.findall(r"[a-z]{3,}", lowered))

    out: list[dict[str, Any]] = []
    seen: set[str] = set()

    seed_texts = [
        f"{ctx['rows'][wid].title or ''} {ctx['rows'][wid].abstract or ''}" for wid in ctx["s_ids"]
    ]
    result_texts = [
        f"{ctx['rows'][wid].title or ''} {ctx['rows'][wid].abstract or ''}" for wid in order[:50]
    ]
    texts = seed_texts + result_texts
    if any(text.strip() for text in texts):
        lowered_texts = [text.lower() for text in result_texts]
        for phrase in phrases.candidates_from_texts(texts, top=60):
            key = phrase.lower()
            if covered(key) or key in seen:
                continue
            count = sum(1 for text in lowered_texts if key in text)
            if count < 2:
                continue
            seen.add(key)
            out.append({"term": phrase, "count": count, "source": "seeds"})
            if len(out) >= 8:
                return out

    # Names of OpenAlex fields/subfields/domains: never suggest them.
    hierarchy = {
        str(topic.get("name") or "").strip().lower()
        for row in ctx["rows"].values()
        for topic in row.topics or []
        if str(topic.get("scheme") or "")
        in ("openalex-field", "openalex-subfield", "openalex-domain")
    }
    topic_counts: dict[str, int] = {}
    for wid in order[:50]:
        names = {
            str(topic.get("name") or "").strip().lower()
            for topic in ctx["rows"][wid].topics or []
            if str(topic.get("scheme") or "") == "openalex-topic"
        }
        for name in names:
            if not name or covered(name) or name in seen or name in hierarchy:
                continue
            topic_counts[name] = topic_counts.get(name, 0) + 1
    for name, count in sorted(topic_counts.items(), key=lambda kv: (-kv[1], kv[0])):
        if count < 2:
            break
        seen.add(name)
        out.append({"term": name, "count": count, "source": "results"})
        if len(out) >= 8:
            break
    return out


def _missed_seeds(ctx: dict[str, Any], project: MapperProject) -> list[dict[str, Any]]:
    """Core papers the query terms do not match, with the words they use
    instead (the existing core-coverage logic)."""
    terms = query_mod.terms_of(project.query_tree or {})
    if not terms:
        return []
    rows = ctx["rows"]
    coverage = query_mod.core_coverage(
        [rows[wid] for wid in ctx["core_ids"]],
        terms,
        [rows[wid] for wid in ctx["papers"]],
        background_counts=False,
    )
    # Topic names ("0302 clinical medicine") are classification labels, not
    # words a search string can use; keep text phrases, MeSH and keywords.
    return [
        {
            "work_id": row["work_id"],
            "words": [c["text"] for c in row["candidates"] if c["source"] != "topic"],
        }
        for row in coverage["missed"]
    ]


async def _run_out(
    session: AsyncSession, project: MapperProject, artifact: dict[str, Any], ctx: dict[str, Any]
) -> dict[str, Any]:
    """Run status from the newest search job, plus the per-method
    summary and the inputs-changed flag."""
    row = (
        await session.execute(
            select(MapperJob)
            .where(MapperJob.project_id == project.id, MapperJob.kind == "search")
            .order_by(MapperJob.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    status_map = {
        "queued": "running",
        "running": "running",
        "done": "done",
        "failed": "failed",
        "interrupted": "failed",
        "cancelled": "failed",
    }
    methods_setting = (project.settings or {}).get("methods") or {}
    per_method = artifact.get("per_method") or {}
    summaries = [
        {
            "method": method,
            "enabled": bool(methods_setting.get(method, True)),
            "found": int((per_method.get(method) or {}).get("found", 0)),
            "note": (per_method.get(method) or {}).get("note"),
        }
        for method in SEARCH_METHODS
    ]
    return {
        "status": status_map.get(row.status, "idle") if row is not None else "idle",
        "job_id": row.id if row is not None else None,
        "stage": (row.progress or {}).get("stage") if row is not None else None,
        "started_at": row.started_at if row is not None else None,
        "finished_at": row.finished_at if row is not None else None,
        "inputs_changed": (
            bool(artifact)
            and artifact.get("inputs_hash") != _inputs_hash(project, ctx["s_ids"], ctx["excl_ids"])
        ),
        "usd": float(artifact.get("usd") or 0.0),
        "methods": summaries,
    }
