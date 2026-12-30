"""Snowballing with local data first (DESIGN.md, "Snowballing with
local data first").

One expansion round takes the selection (core + included papers), skips
works whose ``mapper_expansions`` row for the direction and source is
fresh, and collects ids from stored payloads (``referenced_openalex_ids``,
``related_openalex_ids``) and stored edges before any fetch. Missing ids
resolve through ``works.lookup`` (the canon store replays asks inside
the freshness window offline), land as candidates with provenance, and
their citation edges are recorded per source. Re-running a finished
round inside the window makes zero network calls: fresh expansion rows
skip the fetch and fresh canon asks replay from the store.

Directions: ``references`` (foundations), ``citing`` (new work),
``related`` (OpenAlex related works, always local), ``recommendations``
(Semantic Scholar positives/negatives).
"""

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from ...config import get_settings
from ...models import (
    MapperArtifact,
    MapperCitationEdge,
    MapperExpansion,
    MapperWork,
)
from . import clients, projects, works
from . import compile as compile_mod
from . import edges as edges_service
from .jobs import JobHandle

logger = logging.getLogger(__name__)

MODES: dict[str, str] = {
    "foundations": "references",
    "new": "citing",
    "similar": "related",
    "recommendations": "recommendations",
    "query": "query",
    "all": "all",
}

#: Citing works fetched per selection paper (DESIGN.md: caps keep depth-2
#: graphs out; sorted by citation count, "200 of 4,300 loaded" in the UI).
CITING_CAP = 200

#: OpenAlex page size for the citing search (the dialect caps a page at
#: 100); a default round fetches two pages, a load-more round one.
CITING_PAGE_SIZE = 100

#: Top query results pulled in by the ``query`` collection mode.
QUERY_TOP = 100

#: Artifact keys for expansion state (kind "explore"): per-selection-work
#: citing counts for the cap note, and the query round's freshness (the
#: ``mapper_expansions`` direction check has no "query" value and
#: migrations are out of scope).
CITING_ARTIFACT = "citing"
QUERY_ARTIFACT = "query"

#: Semantic Scholar recommendation list caps (API limit 500 per side).
RECOMMENDATION_CAP = 100

SELECTION_STATES = ("core", "included")

#: The projection asked from every OpenAlex search call: the row summary
#: fields plus everything embeddings, co-citation, coupling and related
#: works need from the fetched rows (authorships for the author list,
#: the abstract inverted index, reference and related lists, topics,
#: language, retraction).
RICH_SELECT = [
    "id",
    "doi",
    "title",
    "publication_year",
    "type",
    "cited_by_count",
    "primary_location",
    "authorships",
    "abstract_inverted_index",
    "referenced_works",
    "related_works",
    "primary_topic",
    "topics",
    "language",
    "is_retracted",
]

#: One collected id: identity key ("openalex:W1"/"doi:10.x/y"), the source
#: that named it, and what to write. ``edge=True`` entries become citation
#: edges between the owner work and the resolved row.
Entry = dict[str, Any]


async def expand(
    handle: JobHandle,
    session: AsyncSession,
    project_id: str,
    mode: str,
    round_no: int,
    filters: dict[str, Any] | None = None,
    citing_page: int = 1,
    selection: list[MapperWork] | None = None,
) -> dict[str, Any]:
    """Run one expansion round for the project's current selection.

    ``filters`` carries the project's year-range and work-type scope
    (DESIGN.md 321-323); ``citing_page`` is the load-more page for the
    citing search (page 1 is the default round). ``selection`` overrides
    the stored core/included selection — the search workspace passes the
    seeds plus the works the user expanded, so an expanded work is
    snowballed only in its requested direction."""
    direction = MODES[mode]
    if selection is None:
        selection_rows = await projects.papers(
            session,
            project_id,
            states=list(SELECTION_STATES),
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
        selection = [work for _paper, work in selection_rows]
    if not selection:
        return {
            "mode": mode,
            "round": round_no,
            "added": 0,
            "edges": 0,
            "reason": "no_selection",
        }

    handle.progress(mode=mode, selection=len(selection))
    entries: list[Entry] = []
    expansion_rows: list[dict[str, Any]] = []
    citing_stats: dict[str, dict[str, int]] = {}
    # "all" is the union: every per-work collector plus the two
    # project-level ones below. recommendations and query are
    # project-level, so their modes skip the per-work loop.
    if direction == "all":
        sub_directions = ["references", "citing", "related"]
    elif direction in ("references", "citing", "related"):
        sub_directions = [direction]
    else:
        sub_directions = []
    for index, work in enumerate(selection):
        for sub in sub_directions:
            if sub == "references":
                found, rows = await _references(session, work)
            elif sub == "citing":
                found, rows, stats = await _citing(session, work, citing_page, filters)
                if stats is not None:
                    citing_stats[str(work.id)] = stats
            else:
                found, rows = _related(work)
            for entry in found:
                entry["direction"] = sub
            entries.extend(found)
            expansion_rows.extend(rows)
        handle.progress(done=index + 1)

    if direction in ("recommendations", "all"):
        found, rows = await _recommendations(session, project_id, selection)
        for entry in found:
            entry["direction"] = "recommendations"
        entries.extend(found)
        expansion_rows.extend(rows)
    if direction in ("query", "all"):
        found, rows = await _query_results(session, project_id, filters)
        entries.extend(found)
        expansion_rows.extend(rows)

    resolved = await _resolve_missing(session, entries)
    handle.progress(resolved=len(resolved))
    entries = await _apply_scope(session, entries, resolved, filters)

    edge_rows = [
        (
            (entry["owner_id"], resolved[entry["key"]], entry["source"], True)
            if entry.get("out")
            else (resolved[entry["key"]], entry["owner_id"], entry["source"], False)
        )
        for entry in entries
        if entry.get("edge")
        and entry["key"] in resolved
        and entry.get("owner_id") is not None
        and resolved[entry["key"]] != entry["owner_id"]
    ]
    n_edges = await edges_service.record(session, edge_rows)

    added = await _add_candidates(session, project_id, entries, resolved, direction, round_no)
    await _record_expansions(session, expansion_rows)
    if citing_stats:
        await _save_citing_stats(session, project_id, citing_stats)
    return {
        "mode": mode,
        "direction": direction,
        "round": round_no,
        "selection": len(selection),
        "found_ids": len({entry["key"] for entry in entries}),
        "new_rows": len(resolved),
        "added": added,
        "edges": n_edges,
        "citing": citing_stats,
    }


async def _resolve_missing(session: AsyncSession, entries: list[Entry]) -> dict[str, int]:
    """mapper_works rows for every collected id key.

    Entries can already carry ``row_id`` (OpenAlex search results come
    projected); the rest resolve through ``works.lookup`` in one call —
    the canon store replays fresh asks offline. Returns id key -> row id.
    """
    resolved: dict[str, int] = {}
    todo: dict[str, str] = {}
    for entry in entries:
        row_id = entry.get("row_id")
        if row_id is not None:
            resolved[entry["key"]] = row_id
        else:
            # Entry keys are scheme:value, exactly what pid_for parses.
            todo[entry["key"]] = entry["key"]
    todo = {key: value for key, value in todo.items() if key not in resolved}
    if todo:
        looked_up = await works.lookup(session, list(todo.values()), tier="light")
        for key, value in todo.items():
            row_id = looked_up.get(value)
            if row_id is not None:
                resolved[key] = row_id
    return resolved


async def _add_candidates(
    session: AsyncSession,
    project_id: str,
    entries: list[Entry],
    resolved: dict[str, int],
    direction: str,
    round_no: int,
) -> int:
    """Add works that have no project row yet as candidates, with one
    provenance entry per (finding work, source, direction). Papers
    already in the project keep their state. Query results carry no
    finding work; their provenance names the compiled query clause."""
    by_owner: dict[tuple[int | None, str, str], set[int]] = {}
    clauses: dict[tuple[int | None, str, str], str] = {}
    for entry in entries:
        row_id = resolved.get(entry["key"])
        if row_id is None:
            continue
        key = (entry.get("owner_id"), entry["source"], entry.get("direction") or direction)
        by_owner.setdefault(key, set()).add(row_id)
        if entry.get("clause"):
            clauses[key] = entry["clause"]
    added = 0
    for (owner_id, source, dir_), ids in sorted(
        by_owner.items(), key=lambda item: (item[0][0] or 0, item[0][1], item[0][2])
    ):
        added += await projects.add_candidates(
            session,
            project_id,
            sorted(ids),
            via="expansion",
            source=source,
            from_work_id=owner_id,
            clause=clauses.get((owner_id, source, dir_)),
            direction=dir_,
            round=round_no,
        )
    return added


async def _fresh_expansions(session: AsyncSession, work_id: int, direction: str) -> set[str]:
    """Sources whose expansion row for this work and direction is inside
    the freshness window: their stored data is reused, no call is made."""
    limit = datetime.now(UTC) - timedelta(days=get_settings().mapper_freshness_days)
    result = await session.execute(
        select(MapperExpansion.source).where(
            MapperExpansion.work_id == work_id,
            MapperExpansion.direction == direction,
            MapperExpansion.expanded_at >= limit,
        )
    )
    return set(result.scalars())


async def _references(
    session: AsyncSession, work: MapperWork
) -> tuple[list[Entry], list[dict[str, Any]]]:
    """References of one selection work.

    OpenAlex ``referenced_works`` comes free with the work record (no
    fetch). The printed reference lines (``/works/{id}/references``) add
    raw DOIs the linked list does not name. OpenCitations adds its CC0
    list; Crossref fills in when OpenAlex has no reference list at all.
    Every consulted source writes one freshness row, so later rounds
    replay local data only.
    """
    entries: list[Entry] = [
        {
            "key": f"openalex:{openalex_id}",
            "owner_id": work.id,
            "owner": ("openalex", work.openalex_id) if work.openalex_id else None,
            "source": "openalex",
            "edge": True,
            "out": True,
        }
        for openalex_id in work.referenced_openalex_ids or []
    ]
    fresh = await _fresh_expansions(session, work.id, "references")

    if work.openalex_id and "openalex" not in fresh:
        client = await clients.openalex()
        try:
            lines = await client.works.reference_lines(work.openalex_id)
        except Exception:
            logger.exception("openalex reference lines failed (%s)", work.openalex_id)
            lines = []
        raw_dois = {
            line.raw_doi.lower()
            for line in lines
            if line.raw_doi and line.raw_doi.lower() != work.doi
        }
        entries.extend(_doi_entries(raw_dois, work, source="openalex", out=True))
    rows = [
        {
            "work_id": work.id,
            "direction": "references",
            "source": "openalex",
            "n": len(entries),
        }
    ]

    if work.doi and "opencitations" not in fresh:
        client = await clients.opencitations()
        try:
            oc_rows = await client.index.references(f"doi:{work.doi}")
        except Exception:
            logger.exception("opencitations references failed (%s)", work.doi)
            oc_rows = []
        cited = {
            pid.value
            for row in oc_rows
            for pid in row.cited_identifiers
            if pid.scheme == "doi" and pid.value != work.doi
        }
        rows.append(
            {
                "work_id": work.id,
                "direction": "references",
                "source": "opencitations",
                "n": len(cited),
            }
        )
        entries.extend(_doi_entries(cited, work, source="opencitations", out=True))
    elif "opencitations" in fresh:
        rows.append(
            {"work_id": work.id, "direction": "references", "source": "opencitations", "n": 0}
        )

    if work.doi and "crossref" not in fresh and not (work.referenced_openalex_ids or []):
        # Primary reference list empty: ask Crossref (DESIGN.md merge rule).
        client = await clients.crossref()
        try:
            crossref_work = await client.works.get(work.doi)
        except Exception:
            logger.exception("crossref references failed (%s)", work.doi)
            crossref_work = None
        cited = {
            (ref.doi or "").lower()
            for ref in (getattr(crossref_work, "reference", None) or [])
            if ref.doi
        }
        cited.discard(work.doi)
        rows.append(
            {"work_id": work.id, "direction": "references", "source": "crossref", "n": len(cited)}
        )
        entries.extend(_doi_entries(cited, work, source="crossref", out=True))
    elif "crossref" in fresh:
        rows.append({"work_id": work.id, "direction": "references", "source": "crossref", "n": 0})

    return entries, rows


async def _citing(
    session: AsyncSession,
    work: MapperWork,
    page: int = 1,
    filters: dict[str, Any] | None = None,
) -> tuple[list[Entry], list[dict[str, Any]], dict[str, int] | None]:
    """Works citing one selection work.

    OpenAlex ``cites:`` is the primary (one filter-only call per page,
    capped at :data:`CITING_CAP` sorted by citation count); OpenCitations
    fills DOIs OpenAlex does not link. Fresh rows replay stored edges.
    A default round (``page=1``) loads up to :data:`CITING_CAP` works
    (two pages); a load-more round fetches that single page even inside
    the freshness window. Returns the entries, the freshness rows, and
    the cap-note stats (OpenAlex total, cumulative loaded), or ``None``
    stats on a fresh replay (the artifact already holds them).
    """
    entries: list[Entry] = []
    rows: list[dict[str, Any]] = []
    stats: dict[str, int] | None = None
    fresh = await _fresh_expansions(session, work.id, "citing")

    if work.openalex_id and (page > 1 or "openalex" not in fresh):
        from bibliofabric.openalex.filters import WorksFilters

        client = await clients.openalex()
        pages = [page] if page > 1 else [1, 2]
        results: list[Any] = []
        total = 0
        for page_no in pages:
            try:
                page_results = await client.works.search(
                    WorksFilters(cites=work.openalex_id, **_filter_kwargs(filters)),
                    sort="cited_by_count:desc",
                    page=page_no,
                    page_size=CITING_PAGE_SIZE,
                    select=RICH_SELECT,
                )
            except Exception:
                logger.exception("openalex citing failed (%s)", work.openalex_id)
                page_results = None
            batch = list(page_results.results) if page_results else []
            if page_results and page_results.total:
                total = int(page_results.total)
            results.extend(batch)
            if len(batch) < CITING_PAGE_SIZE:
                break  # the last page is never full
        loaded = (pages[0] - 1) * CITING_PAGE_SIZE + len(results)
        if page == 1:
            # The default round keeps the cap; load-more rounds grow it.
            results = results[:CITING_CAP]
        projected = await works.upsert_openalex(session, results) if results else {}
        rows.append(
            {"work_id": work.id, "direction": "citing", "source": "openalex", "n": len(results)}
        )
        stats = {"total": total, "loaded": loaded}
        for result in results:
            result_key = works._oa_key(result.id)
            if result_key is None or result_key == work.openalex_id:
                continue
            entries.append(
                {
                    "key": f"openalex:{result_key}",
                    "owner_id": work.id,
                    "owner": ("openalex", work.openalex_id),
                    "source": "openalex",
                    "edge": True,
                    "out": False,
                    "row_id": projected.get(result_key),
                }
            )
    elif "openalex" in fresh:
        # Replay from stored edges: a new project must still get the hits
        # the cached expansion found (mapper_expansions is work-global,
        # not per project).
        citing_works = (
            await session.execute(
                select(MapperWork.id, MapperWork.openalex_id, MapperWork.doi)
                .join(MapperCitationEdge, MapperCitationEdge.citing_id == MapperWork.id)
                .where(MapperCitationEdge.cited_id == work.id)
                .limit(CITING_CAP)
            )
        ).all()
        rows.append(
            {
                "work_id": work.id,
                "direction": "citing",
                "source": "openalex",
                "n": len(citing_works),
            }
        )
        for row in citing_works:
            key = works._oa_key(row.openalex_id) or (f"doi:{row.doi}" if row.doi else None)
            if key is None:
                continue
            if not key.startswith("doi:"):
                key = f"openalex:{key}"
            entries.append(
                {
                    "key": key,
                    "owner_id": work.id,
                    "owner": ("openalex", work.openalex_id) if work.openalex_id else None,
                    "source": "openalex",
                    "edge": True,
                    "out": False,
                    "row_id": row.id,
                }
            )

    if work.doi and "opencitations" not in fresh:
        client = await clients.opencitations()
        try:
            oc_rows = await client.index.citations(f"doi:{work.doi}")
        except Exception:
            logger.exception("opencitations citations failed (%s)", work.doi)
            oc_rows = []
        citing = {
            pid.value
            for row in oc_rows
            for pid in row.citing_identifiers
            if pid.scheme == "doi" and pid.value != work.doi
        }
        rows.append(
            {"work_id": work.id, "direction": "citing", "source": "opencitations", "n": len(citing)}
        )
        entries.extend(_doi_entries(citing, work, source="opencitations", out=False))
    elif "opencitations" in fresh:
        rows.append({"work_id": work.id, "direction": "citing", "source": "opencitations", "n": 0})

    return entries, rows, stats


async def _query_results(
    session: AsyncSession,
    project_id: str,
    filters: dict[str, Any] | None = None,
) -> tuple[list[Entry], list[dict[str, Any]]]:
    """Top results of the project's stored query (DESIGN.md, mode
    Query): the tree compiled through :mod:`.compile` plus the project
    scope, one search call, sorted by relevance. Results enter as
    candidates with no citation edges; the provenance clause names the
    compiled query string. Freshness lives in the explore artifact (the
    ``mapper_expansions`` direction check has no "query" value and
    migrations are out of scope)."""
    fresh = await _query_fresh(session, project_id)
    if fresh:
        return [], []
    project = await projects.get(session, project_id)
    tree = project.query_tree if project is not None else None
    scope = compile_mod.scope_filters(project)
    result = compile_mod.compile(tree, scope=scope)
    if result["n_terms"] == 0:
        return [], []
    openalex_filter = dict(result["filter"])
    openalex_filter.update(_filter_kwargs(filters))
    client = await clients.openalex()
    try:
        page = await client.works.search(
            openalex_filter,
            sort="relevance_score:desc",
            page_size=QUERY_TOP,
            select=RICH_SELECT,
        )
    except Exception:
        logger.exception("openalex query search failed (%s)", project_id)
        page = None
    results = list(page.results) if page else []
    projected = await works.upsert_openalex(session, results) if results else {}
    await projects.put_artifact(
        session,
        project_id,
        "explore",
        QUERY_ARTIFACT,
        {"queried_at": datetime.now(UTC).isoformat(), "n": len(results)},
    )
    clause = result["query_string"]
    entries: list[Entry] = [
        {
            "key": f"openalex:{result_row.id}",
            "owner_id": None,
            "owner": None,
            "source": "openalex",
            "edge": False,
            "out": False,
            "direction": "query",
            "clause": clause,
            "row_id": projected.get(result_row.id),
        }
        for result_row in results
    ]
    return entries, []


def _filter_kwargs(filters: dict[str, Any] | None) -> dict[str, Any]:
    """The project's scope as OpenAlex search-filter kwargs (the same
    shapes :func:`compile.scope_filters` builds: a dash year range, an
    OR-joined type list)."""
    if not filters:
        return {}
    out: dict[str, Any] = {}
    year_from = filters.get("year_from")
    year_to = filters.get("year_to")
    if year_from and year_to:
        out["publication_year"] = f"{year_from}-{year_to}"
    elif year_from:
        out["from_publication_date"] = f"{year_from}-01-01"
    elif year_to:
        out["to_publication_date"] = f"{year_to}-12-31"
    types = [t for t in (filters.get("types") or []) if t]
    if types:
        out["type"] = "|".join(types)
    return out


def _in_scope(year: int | None, type_: str | None, filters: dict[str, Any]) -> bool:
    """Whether one work passes the year range and work types; unknown
    values fail a set filter."""
    year_from = filters.get("year_from")
    year_to = filters.get("year_to")
    types = [t for t in (filters.get("types") or []) if t]
    out_of_years = (year_from or year_to) and (
        year is None or (year_from and year < year_from) or (year_to and year > year_to)
    )
    if out_of_years:
        return False
    return not (types and (type_ is None or type_ not in types))


async def _apply_scope(
    session: AsyncSession,
    entries: list[Entry],
    resolved: dict[str, int],
    filters: dict[str, Any] | None,
) -> list[Entry]:
    """Drop resolved entries whose work is outside the project's year
    range or work types. The citing search filtered server-side;
    the stored reference, related, and recommendation lists filter
    here, before the graph is built. Unresolved entries
    stay (they add no candidate row anyway)."""
    if not filters or not resolved:
        return entries
    rows = await works.get_works(session, sorted(set(resolved.values())))
    keep = {row.id for row in rows if _in_scope(row.year, row.type, filters)}
    if len(keep) == len(resolved):
        return entries
    return [
        entry
        for entry in entries
        if resolved.get(entry["key"]) is None or resolved[entry["key"]] in keep
    ]


async def _save_citing_stats(
    session: AsyncSession, project_id: str, stats: dict[str, dict[str, int]]
) -> None:
    """Merge per-work citing counts into the explore artifact."""
    data = await _load_explore_artifact(session, project_id, CITING_ARTIFACT)
    data.update(stats)
    await projects.put_artifact(session, project_id, "explore", CITING_ARTIFACT, data)


async def load_citing_stats(session: AsyncSession, project_id: str) -> dict[str, dict[str, int]]:
    """The stored per-work citing counts (cap note: loaded vs total)."""
    return await _load_explore_artifact(session, project_id, CITING_ARTIFACT)


async def _load_explore_artifact(
    session: AsyncSession, project_id: str, key: str
) -> dict[str, Any]:
    result = await session.execute(
        select(MapperArtifact).where(
            MapperArtifact.project_id == project_id,
            MapperArtifact.kind == "explore",
            MapperArtifact.key == key,
        )
    )
    row = result.scalar_one_or_none()
    return dict(row.data) if row is not None and row.data else {}


async def _query_fresh(session: AsyncSession, project_id: str) -> bool:
    """Whether a query round ran inside the freshness window (its rows
    cannot go into ``mapper_expansions``, see :data:`QUERY_ARTIFACT`)."""
    limit = datetime.now(UTC) - timedelta(days=get_settings().mapper_freshness_days)
    data = await _load_explore_artifact(session, project_id, QUERY_ARTIFACT)
    queried_at = data.get("queried_at")
    if not queried_at:
        return False
    try:
        return datetime.fromisoformat(str(queried_at)) >= limit
    except ValueError:
        return False


async def related_search(
    session: AsyncSession,
    project_id: str,
    selection: list[MapperWork],
    filters: dict[str, Any] | None,
) -> int:
    """Related works for the selection papers whose records carry no
    related list (the bibliocanon adapter gap, utsmok/bibliocanon#5):
    one OR-joined ``related_to`` filter call per 50 papers. Returns how
    many hits landed as candidates."""
    missing = [work for work in selection if not (work.related_openalex_ids or [])]
    if not missing:
        return 0
    from bibliofabric.openalex.filters import WorksFilters

    client = await clients.openalex()
    total = 0
    for start in range(0, len(missing), 50):
        chunk = missing[start : start + 50]
        ids = "|".join(filter(None, (work.openalex_id for work in chunk)))
        if not ids:
            continue
        try:
            page = await client.works.search(
                WorksFilters(related_to=ids, **_filter_kwargs(filters)),
                sort="cited_by_count:desc",
                page=1,
                page_size=100,
                select=RICH_SELECT,
            )
        except Exception:
            logger.exception("openalex related_to failed (%d works)", len(chunk))
            continue
        results = list(page.results) if page else []
        projected = await works.upsert_openalex(session, results)
        ordered: list[int] = []
        for row in results:
            row_id = projected.get(works._oa_key(row.id))
            if row_id is not None and row_id not in ordered:
                ordered.append(row_id)
        await projects.add_candidates(
            session,
            project_id,
            ordered,
            via="expansion",
            direction="related",
            source="openalex",
            from_work_id=chunk[0].id,
        )
        total += len(ordered)
    return total


def _related(work: MapperWork) -> tuple[list[Entry], list[dict[str, Any]]]:
    """OpenAlex related works: part of the work record, never a fetch,
    and not citation edges (candidates only)."""
    entries = [
        {
            "key": f"openalex:{openalex_id}",
            "owner_id": work.id,
            "owner": ("openalex", work.openalex_id) if work.openalex_id else None,
            "source": "openalex",
            "edge": False,
            "out": False,
        }
        for openalex_id in work.related_openalex_ids or []
    ]
    rows = [{"work_id": work.id, "direction": "related", "source": "openalex", "n": len(entries)}]
    return entries, rows


def _doi_entries(dois: set[str], work: MapperWork, *, source: str, out: bool) -> list[Entry]:
    owner = ("doi", work.doi) if work.doi else None
    return [
        {
            "key": f"doi:{doi.lower()}",
            "owner_id": work.id,
            "owner": owner,
            "source": source,
            "edge": True,
            "out": out,
        }
        for doi in sorted(dois)
    ]


async def _recommendations(
    session: AsyncSession, project_id: str, selection: list[MapperWork]
) -> tuple[list[Entry], list[dict[str, Any]]]:
    """Semantic Scholar recommendations from core positives and excluded
    negatives. The call is project-level and free, so every run asks again
    (the answer depends on this project's whole seed and exclusion set);
    results carry no citation edges."""
    pairs = await projects.papers(
        session,
        project_id,
        work_options=(load_only(MapperWork.id, MapperWork.s2_id, MapperWork.doi),),
    )
    positives = [_s2_id(work) for paper, work in pairs if paper.state == "core"]
    negatives = [_s2_id(work) for paper, work in pairs if paper.state == "excluded"]
    positives = [p for p in positives if p][:RECOMMENDATION_CAP]
    negatives = [n for n in negatives if n][:RECOMMENDATION_CAP]

    if not positives:
        return [], []

    client = await clients.semanticscholar()
    try:
        papers = await client.recommendations.for_list(
            positives,
            negatives,
            select=["paperId", "externalIds", "title", "year"],
        )
    except Exception:
        logger.exception("semantic scholar recommendations failed")
        papers = []

    dois: set[str] = set()
    for paper in papers:
        doi = paper.doi
        if doi:
            dois.add(doi.lower())
    entries = [
        {
            "key": f"doi:{doi}",
            "owner_id": selection[0].id if selection else None,
            "owner": None,
            "source": "semanticscholar",
            "edge": False,
            "out": False,
        }
        for doi in sorted(dois)
    ]
    return entries, _recommendation_rows(selection, len(entries))


def _recommendation_rows(selection: list[MapperWork], n: int) -> list[dict[str, Any]]:
    """One freshness row per positive (core) paper."""
    return [
        {"work_id": work.id, "direction": "recommendations", "source": "semanticscholar", "n": n}
        for work in selection
    ]


async def _record_expansions(session: AsyncSession, rows: list[dict[str, Any]]) -> None:
    """Upsert the (work, direction, source) freshness rows."""
    if not rows:
        return
    values = [
        {
            "work_id": row["work_id"],
            "direction": row["direction"],
            "source": row["source"],
            "n_results": row["n"],
            "expanded_at": datetime.now(UTC),
        }
        for row in rows
        if row["work_id"] is not None
    ]
    if not values:
        return
    stmt = pg_insert(MapperExpansion).values(values)
    stmt = stmt.on_conflict_do_update(
        index_elements=["work_id", "direction", "source"],
        set_={"n_results": stmt.excluded.n_results, "expanded_at": stmt.excluded.expanded_at},
    )
    await session.execute(stmt)
    await session.commit()


def _s2_id(work: MapperWork) -> str | None:
    """The id form Semantic Scholar accepts: its own id when known, else
    the DOI-shaped id."""
    if work.s2_id:
        return work.s2_id
    if work.doi:
        return f"DOI:{work.doi}"
    return None
