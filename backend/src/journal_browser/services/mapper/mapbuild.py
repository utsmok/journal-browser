"""Map harvest and build: the two jobs behind the map stage.

The harvest job counts OpenAlex works per row, column, cell and probe
(``group_by`` year buckets, top-cited works per cell, optional modifier
subcounts such as real blood, home-institution counts) and pulls the
home institution's Pure-domain works into ``mapper_works``. The build
job turns the harvest into ``map.json``: embeddings, UMAP projection,
KMeans clusters with c-TF-IDF labels, a brief-distance noise flag,
calibrated gap verdicts, reranked closest works per probe, verbatim gap
quotes from open full text, measured scale ranges, and the institution
view over the corrected Pure join.

Both jobs store their results in ``mapper_artifacts`` under kind "map":
key "harvest" (counts and id lists) and key "map.json" (the rendered
map). A rerun of a finished harvest only refetches what the HTTP cache
cannot answer, and the build needs no network at all except Europe PMC
full texts and (optionally) CORE.
"""

import asyncio
import importlib
import logging
import re
from typing import Any

import numpy as np
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ...db import get_engine
from ...models import MapperArtifact, MapperProject, MapperWork
from . import clients, costs, gaps, institution, mapspec, projects, scales, works

logger = logging.getLogger(__name__)

#: Venue marker that identifies Zenodo deposits; combined with zero
#: citations this is the Luuk spam rule (see _is_noise).
SPAM_VENUES = ("zenodo",)

EXCLUDED_TYPES = mapspec.NOISE_TYPES


# --- artifacts ---------------------------------------------------------


async def load_artifact(session: AsyncSession, project_id: str, key: str) -> dict[str, Any] | None:
    result = await session.execute(
        select(MapperArtifact).where(
            MapperArtifact.project_id == project_id,
            MapperArtifact.kind == "map",
            MapperArtifact.key == key,
        )
    )
    row = result.scalar_one_or_none()
    return row.data if row is not None else None


async def save_artifact(
    session: AsyncSession, project_id: str, key: str, data: dict[str, Any]
) -> None:
    result = await session.execute(
        select(MapperArtifact).where(
            MapperArtifact.project_id == project_id,
            MapperArtifact.kind == "map",
            MapperArtifact.key == key,
        )
    )
    row = result.scalar_one_or_none()
    if row is None:
        session.add(MapperArtifact(project_id=project_id, kind="map", key=key, data=data))
    else:
        row.data = data
    await session.commit()


def _short_id(openalex_url_or_id: str) -> str:
    return str(openalex_url_or_id).rsplit("/", 1)[-1]


def _maker() -> async_sessionmaker:
    return async_sessionmaker(get_engine(), expire_on_commit=False)


# --- pricing -----------------------------------------------------------


def harvest_price(spec: dict[str, Any], *, with_institution: bool) -> dict[str, Any]:
    """The call mix and USD cost of a map harvest, for the price preview."""
    n_rows = len(mapspec.rows(spec))
    n_cols = len(mapspec.columns(spec))
    n_cells = n_rows * n_cols
    n_probes = len(mapspec.probes(spec))
    modifier_cells = sum(
        1
        for r in mapspec.rows(spec)
        if r.get("count_modifier")
        for c in mapspec.columns(spec)
        if c.get("modifier_subcounts")
    )
    inst_counts = n_rows + n_cols + n_cells if with_institution else 0
    # Every map call carries a row or column search filter, which OpenAlex
    # bills as a search, so group_by and count calls cost a search each.
    calls: dict[str, int] = {
        "search": n_cells
        + n_probes  # top works per cell and per probe
        + 2 * n_rows
        + n_cols
        + n_cells  # year trends: row (global + scoped), column, cell
        + modifier_cells * (2 if with_institution else 1)
        + inst_counts,
    }
    return {"calls": calls, "usd": costs.price(calls)}


# --- harvest -----------------------------------------------------------


def _bucket_years(page: Any) -> tuple[int, dict[str, int]]:
    """(total, {year: count}) from one group_by page."""
    years = {str(b.key): int(b.count) for b in page.results}
    return int(page.total or sum(years.values())), years


async def _group_years(client: Any, filters: dict[str, str]) -> tuple[int, dict[str, int]]:
    page = await client.works.group_by("publication_year", filters=filters)
    return _bucket_years(page)


async def run_harvest(handle: Any, project: MapperProject, spec: dict[str, Any]) -> dict[str, Any]:
    """Job coroutine: per-axis and per-cell counts into the harvest
    artifact. Works land in mapper_works with light-tier data."""
    maker = _maker()
    async with maker() as session:
        inst = await institution.resolve(session, project.institution_code)
    inst_openalex_id = _short_id(inst.openalex_id) if inst and inst.openalex_id else None

    client = await clients.openalex()
    row_list, col_list, probe_list = (
        mapspec.rows(spec),
        mapspec.columns(spec),
        mapspec.probes(spec),
    )
    scope = mapspec.scope_clause(spec)
    modifier = str(spec.get("modifier") or "").strip()
    total_steps = (
        len(row_list) + len(col_list) + len(row_list) * len(col_list) + len(probe_list) + 1
    )
    done = 0

    def _tick(stage: str) -> None:
        nonlocal done
        done += 1
        handle.progress(stage=stage, done=done, total=total_steps)

    out: dict[str, Any] = {
        "spec_hash": mapspec.spec_hash(spec),
        "generated_from": {"project_id": project.id},
        "rows": {},
        "columns": {},
        "cells": {},
        "probes": {},
        "modifier": modifier or None,
        "scope": scope or None,
        "openalex_ids": [],
        "inst_dois": [],
    }

    for row in row_list:
        clause = mapspec.axis_clause(row)
        all_total, _global_years = await _group_years(client, mapspec.search_filters(clause))
        scoped_clause = f"({clause}) AND ({scope})" if scope else clause
        scoped_total, years = await _group_years(client, mapspec.search_filters(scoped_clause))
        inst_total = None
        if inst_openalex_id:
            inst_total = await client.works.count(
                mapspec.search_filters(scoped_clause, inst_openalex_id)
            )
        out["rows"][row["id"]] = {
            "id": row["id"],
            "label": row.get("label") or row["id"],
            "short": row.get("short") or row.get("label") or row["id"],
            "abstraction": row.get("abstraction") or "in vitro",
            "query": clause,
            "all_total": all_total,
            "total": scoped_total,
            "years": years,
            "inst_total": inst_total,
            "openalex_ids": [],
        }
        _tick(row["label"])

    for col in col_list:
        clause = mapspec.axis_clause(col)
        total, years = await _group_years(client, mapspec.search_filters(clause))
        inst_total = None
        if inst_openalex_id:
            inst_total = await client.works.count(mapspec.search_filters(clause, inst_openalex_id))
        out["columns"][col["id"]] = {
            "id": col["id"],
            "label": col.get("label") or col["id"],
            "kind": col.get("kind") or "device",
            "query": clause,
            "total": total,
            "years": years,
            "inst_total": inst_total,
        }
        _tick(col["label"])

    seen_ids: set[str] = set()

    for row in row_list:
        row_clause = mapspec.axis_clause(row)
        for col in col_list:
            col_clause = mapspec.axis_clause(col)
            clause = mapspec.cell_clause(row_clause, col_clause, spec)
            key = f"{row['id']}|{col['id']}"
            page = await client.works.search(
                mapspec.search_filters(clause),
                sort="cited_by_count:desc",
                select=mapspec.SELECT_FIELDS,
                page_size=mapspec.top_n(spec, "cell"),
            )
            results = list(page.results)
            async with maker() as session:
                await works.upsert_openalex(session, results)
            top_ids = []
            for result in results:
                short = _short_id(result.id)
                top_ids.append(short)
                if short not in seen_ids:
                    seen_ids.add(short)
                    out["openalex_ids"].append(short)
            cell: dict[str, Any] = {
                "m": row["id"],
                "t": col["id"],
                "total": int(page.total or 0),
                "inst": None,
                "modifier": None,
                "modifier_inst": None,
                "years": {},
                "top": top_ids,
            }
            if page.total:
                _years_total, cell["years"] = await _group_years(
                    client, mapspec.search_filters(clause)
                )
                if inst_openalex_id:
                    cell["inst"] = await client.works.count(
                        mapspec.search_filters(clause, inst_openalex_id)
                    )
                if modifier and row.get("count_modifier") and col.get("modifier_subcounts"):
                    mod_clause = f"({clause}) AND ({modifier})"
                    cell["modifier"] = await client.works.count(mapspec.search_filters(mod_clause))
                    if inst_openalex_id:
                        cell["modifier_inst"] = await client.works.count(
                            mapspec.search_filters(mod_clause, inst_openalex_id)
                        )
            row_entry = out["rows"][row["id"]]
            row_entry["openalex_ids"].extend(sorted(set(top_ids) - set(row_entry["openalex_ids"])))
            out["cells"][key] = cell
            _tick(key)

    for probe in probe_list:
        clause = mapspec.axis_clause(probe)
        page = await client.works.search(
            mapspec.search_filters(clause),
            sort="cited_by_count:desc",
            select=mapspec.SELECT_FIELDS,
            page_size=mapspec.top_n(spec, "probe"),
        )
        results = list(page.results)
        async with maker() as session:
            await works.upsert_openalex(session, results)
        top_ids = []
        for result in results:
            short = _short_id(result.id)
            top_ids.append(short)
            if short not in seen_ids:
                seen_ids.add(short)
                out["openalex_ids"].append(short)
        out["probes"][probe["id"]] = {
            "total": int(page.total or 0),
            "top": top_ids,
            "query": clause,
        }
        _tick(probe.get("label") or probe["id"])

    # Home-institution Pure-domain works join the map by DOI.
    inst_spec = spec.get("institution") or {}
    if inst is not None and inst_spec.get("groups") and inst_spec.get("pattern"):
        async with maker() as session:
            dois = await institution.domain_dois(
                session,
                inst.id,
                groups=[str(g) for g in inst_spec["groups"]],
                pattern=str(inst_spec["pattern"]),
                extra_dois=[str(d) for d in inst_spec.get("landmark_dois", [])],
            )
        if dois:
            async with maker() as session:
                resolved = await works.lookup(
                    session, dois, tier="light", settings=project.settings
                )
                rows = await works.get_works(session, list(resolved.values()))
            for work_row in rows:
                if work_row.openalex_id:
                    short = _short_id(work_row.openalex_id)
                    if short not in seen_ids:
                        seen_ids.add(short)
                        out["openalex_ids"].append(short)
                    if work_row.doi:
                        out["inst_dois"].append(work_row.doi.lower())
            out["inst_dois"] = sorted(set(out["inst_dois"]))

    async with maker() as session:
        await save_artifact(session, project.id, "harvest", out)
        await projects.log_event(session, project.id, "map_harvest", {"cells": len(out["cells"])})
    return {"cells": len(out["cells"]), "works": len(out["openalex_ids"])}


# --- tag supplement ----------------------------------------------------


def _phrase_regex(clause: str, extra_patterns: list[str] | None = None) -> re.Pattern[str] | None:
    """Phrase-matching regex from an OR-separated OpenAlex clause (the
    build_map.py port), plus the axis's extra patterns verbatim."""
    parts = [p.strip() for p in clause.split(" OR ") if p.strip()]
    patterns = []
    for part in parts:
        phrase = part.strip().strip('"').strip("'")
        if not phrase:
            continue
        escaped = re.escape(phrase).replace(r"\-", r"[-\s]")
        patterns.append(rf"\b{escaped}\b")
    patterns.extend(extra_patterns or [])
    if not patterns:
        return None
    return re.compile("|".join(patterns), re.IGNORECASE)


def _is_noise(row: MapperWork) -> bool:
    if (row.type or "").lower() in EXCLUDED_TYPES:
        return True
    venue = (row.venue or "").lower()
    cites = (row.cited_by or {}).get("openalex", 0)
    return any(marker in venue for marker in SPAM_VENUES) and not cites


# --- build -------------------------------------------------------------


_reranker: Any = None


def _rerank_fn() -> Any:
    """The fastembed cross-encoder as a (query, documents) -> scores
    function; raises when the model is unavailable (gaps catches)."""
    global _reranker
    if _reranker is None:
        import os

        from fastembed.rerank.cross_encoder import TextCrossEncoder

        model = TextCrossEncoder(
            "Xenova/ms-marco-MiniLM-L-6-v2", threads=len(os.sched_getaffinity(0))
        )
        _reranker = lambda query, documents: model.rerank(query, documents)  # noqa: E731
    return _reranker


def _core_sentences_fn() -> Any:
    """Slice E's CORE helper when options.py has landed (lazy import so
    the build runs before that module exists)."""
    try:
        options = importlib.import_module("journal_browser.services.mapper.options")
    except ModuleNotFoundError:
        return None
    return getattr(options, "core_fulltext_sentences", None)


async def run_build(handle: Any, project: MapperProject, spec: dict[str, Any]) -> dict[str, Any]:
    """Job coroutine: harvest artifact -> map.json artifact."""
    maker = _maker()
    async with maker() as session:
        harvest = await load_artifact(session, project.id, "harvest")
    if not harvest or not harvest.get("cells"):
        raise ValueError("run the map harvest first")

    openalex_ids: list[str] = harvest.get("openalex_ids") or []
    if not openalex_ids:
        raise ValueError("the harvest holds no works")
    handle.progress(stage="Loading works", done=0, total=1)
    async with maker() as session:
        result = await session.execute(
            select(MapperWork).where(MapperWork.openalex_id.in_(openalex_ids))
        )
        rows = list(result.scalars())
    by_oaid = {r.openalex_id: r for r in rows if r.openalex_id}

    kept: list[MapperWork] = [r for r in rows if not _is_noise(r)]
    skipped = len(rows) - len(kept)

    inst = None
    async with maker() as session:
        inst = await institution.resolve(session, project.institution_code)

    # Membership and home flags
    inst_dois = set(harvest.get("inst_dois") or [])
    memberships: dict[str, dict[str, set[str]]] = {}
    for key, cell in harvest["cells"].items():
        row_id, col_id = key.split("|", 1)
        for short in cell.get("top") or []:
            entry = memberships.setdefault(
                short, {"methods": set(), "targets": set(), "probes": set()}
            )
            entry["methods"].add(row_id)
            entry["targets"].add(col_id)
    for probe_id, probe in harvest.get("probes", {}).items():
        for short in probe.get("top") or []:
            memberships.setdefault(short, {"methods": set(), "targets": set(), "probes": set()})[
                "probes"
            ].add(probe_id)

    regexes: dict[str, re.Pattern[str]] = {}
    for row in mapspec.rows(spec):
        pattern = _phrase_regex(mapspec.axis_clause(row), [str(p) for p in row.get("patterns", [])])
        if pattern:
            regexes[row["id"]] = pattern
    for col in mapspec.columns(spec):
        pattern = _phrase_regex(mapspec.axis_clause(col))
        if pattern:
            regexes[f"col:{col['id']}"] = pattern

    handle.progress(stage="Tagging works", done=1, total=4)
    for work_row in kept:
        entry = memberships.setdefault(
            work_row.openalex_id or work_row.canonical_id,
            {"methods": set(), "targets": set(), "probes": set()},
        )
        if (
            not entry["methods"]
            or not entry["targets"]
            or (work_row.doi and work_row.doi.lower() in inst_dois)
        ):
            text = f"{work_row.title} {work_row.abstract or ''}"
            if not entry["methods"]:
                entry["methods"] = {
                    axis_id
                    for axis_id, pattern in regexes.items()
                    if not axis_id.startswith("col:") and pattern.search(text)
                }
            if not entry["targets"]:
                entry["targets"] = {
                    axis_id[4:]
                    for axis_id, pattern in regexes.items()
                    if axis_id.startswith("col:") and pattern.search(text)
                }

    # Embeddings + projection + clusters
    handle.progress(stage="Embedding works", done=2, total=4)
    work_ids = [r.id for r in kept]
    async with maker() as session:
        await works.ensure_embeddings(session, work_ids)
        result = await session.execute(select(MapperWork).where(MapperWork.id.in_(work_ids)))
        rows = {r.id: r for r in result.scalars()}
    kept = [rows[i] for i in work_ids if i in rows and rows[i].embedding is not None]
    if not kept:
        raise ValueError("no embeddings; harvest works carry no text")

    brief_vector = None
    if (project.brief or "").strip():
        brief_vector = np.array((await works.embed_texts([project.brief.strip()]))[0])

    embeddings = np.array([np.array(r.embedding, dtype=float) for r in kept])
    # UMAP, KMeans and the cross-encoder are CPU-bound; off the event loop
    # they no longer stall every other request while a map builds.
    xy, labels = await asyncio.to_thread(_cluster, embeddings, spec)
    noise = await asyncio.to_thread(_noise_clusters, embeddings, labels, brief_vector, spec)

    clusters_out, papers_out = [], []
    k = labels.max() + 1
    texts = [f"{r.title}. {(r.abstract or '')[:1200]}" for r in kept]
    cluster_terms = _ctfidf_labels(texts, labels, k)
    for c in range(k):
        idx = np.where(labels == c)[0]
        if len(idx) == 0:
            continue
        terms = cluster_terms.get(c, [])
        chips, consensus = _cluster_chips([kept[int(i)] for i in idx])
        clusters_out.append(
            {
                "id": c,
                "label": ", ".join(terms[:3]) or "cluster",
                "terms": terms,
                "x": round(float(np.median(xy[idx, 0])), 4),
                "y": round(float(np.median(xy[idx, 1])), 4),
                "n": len(idx),
                "inst": int(sum(1 for i in idx if _is_home(kept[int(i)], inst_dois))),
                "noise": bool(noise.get(c, False)),
                "topics": chips,
                "consensus": consensus,
            }
        )

    home_dois = [r.doi.lower() for r in kept if r.doi and r.doi.lower() in inst_dois]
    people_map: dict[str, list[dict[str, str]]] = {}
    ecosystem_data = {"partners": [], "funders": [], "journals": []}
    if inst is not None and home_dois:
        async with maker() as session:
            people_map = await institution.people_by_doi(session, inst.id, home_dois)
            doi_to_paper: dict[str, list[str]] = {}
            for r in kept:
                if r.doi and r.doi.lower() in inst_dois and r.openalex_id:
                    doi_to_paper.setdefault(r.doi.lower(), []).append(_short_id(r.openalex_id))
            ecosystem_data = await institution.ecosystem(session, inst.id, doi_to_paper)

    for i, work_row in enumerate(kept):
        short = _short_id(work_row.openalex_id) if work_row.openalex_id else work_row.canonical_id
        entry = memberships.get(short, {"methods": set(), "targets": set(), "probes": set()})
        refs = _in_map_refs(work_row, by_oaid)
        doi = (work_row.doi or "").lower() or None
        people = people_map.get(doi or "", [])
        papers_out.append(
            {
                "id": short,
                "work_id": work_row.id,
                "doi": doi,
                "title": work_row.title,
                "year": work_row.year,
                "cites": (work_row.cited_by or {}).get("openalex", 0),
                "venue": work_row.venue,
                "authors": _author_line(work_row.authors),
                "inst": bool(doi and doi in inst_dois),
                "instPeople": sorted({p["name"] for p in people}),
                "instGroups": sorted({p["group"] for p in people}),
                "topic": _primary_topic(work_row),
                "abstract": re.sub(r"\s+", " ", work_row.abstract or "")[:600] or None,
                "methods": sorted(entry["methods"]),
                "targets": sorted(entry["targets"]),
                "probes": sorted(entry["probes"]),
                "refs": sorted(refs),
                "x": round(float(xy[i, 0]), 4),
                "y": round(float(xy[i, 1]), 4),
                "cluster": int(labels[i]),
            }
        )

    handle.progress(stage="Gap verdicts", done=3, total=4)
    cells_out, expected_map = _verdicts(harvest, spec)
    cal_spec = mapspec.calibration(spec)
    cal = gaps.calibrate(
        expected_map,
        {key: cell["total"] for key, cell in cells_out.items()},
        min_expected=cal_spec["min_expected"],
        deficit_ratio=cal_spec["deficit_ratio"],
        surplus_ratio=cal_spec["surplus_ratio"],
    )

    # Closest works and quotes per probe (rerank failures keep order)
    try:
        rerank_fn = _rerank_fn()
    except Exception:
        logger.info("cross-encoder unavailable; keeping citation order", exc_info=True)
        rerank_fn = None
    europepmc_client = None
    try:
        europepmc_client = await clients.europepmc()
    except Exception:
        logger.info("europepmc client unavailable; quotes limited to CORE", exc_info=True)
    probes_out: dict[str, Any] = {}
    quote_candidates: list[dict[str, Any]] = []
    for probe in mapspec.probes(spec):
        bucket = harvest["probes"].get(probe["id"], {})
        statement = str(probe.get("statement") or probe.get("label") or "")
        candidates = [
            _candidate(by_oaid[short]) for short in bucket.get("top") or [] if short in by_oaid
        ]
        closest = await asyncio.to_thread(
            gaps.closest_works, statement, candidates, rerank_fn=rerank_fn
        )
        probes_out[probe["id"]] = {
            "label": probe.get("label") or probe["id"],
            "query": bucket.get("query") or mapspec.axis_clause(probe),
            "statement": statement,
            "total": bucket.get("total", 0),
            "top": bucket.get("top") or [],
            "closest": closest,
        }
        quote_candidates.extend(candidates)
    # Gap-cell works join the quote candidates (bench deficit/gap cells)
    bench_rows = {
        row_id
        for row_id, info in harvest["rows"].items()
        if info.get("abstraction") in ("in vitro", "ex vivo")
    }
    for key, cell in cells_out.items():
        if not (cell["gap"] or cell["verdict"] == "deficit"):
            continue
        row_id = key.split("|", 1)[0]
        if row_id not in bench_rows:
            continue
        for short in cell.get("top") or []:
            if short in by_oaid:
                candidate = _candidate(by_oaid[short])
                quote_candidates.append(candidate)
    seen_quote_works: set[str] = set()
    deduped: list[dict[str, Any]] = []
    for candidate in quote_candidates:
        if candidate["work_id"] not in seen_quote_works:
            seen_quote_works.add(candidate["work_id"])
            deduped.append(candidate)
    quote_candidates = deduped
    quotes = await gaps.gap_quotes(
        quote_candidates,
        europepmc=europepmc_client,
        core_sentences=_core_sentences_fn(),
        statement=(mapspec.probes(spec) or [{}])[0].get("statement", ""),
        rerank_fn=rerank_fn,
    )

    # Measured scale ranges per row
    row_texts: dict[str, list[str]] = {r["id"]: [] for r in mapspec.rows(spec)}
    for paper in papers_out:
        for method_id in paper["methods"]:
            work_row = by_oaid.get(paper["id"])
            if method_id in row_texts and work_row is not None and len(row_texts[method_id]) < 300:
                row_texts[method_id].append(f"{work_row.title} {work_row.abstract or ''}")
    measured = {axis_id: scales.measure_texts(texts) for axis_id, texts in row_texts.items()}

    map_json = {
        "generated": project.updated_at.date().isoformat() if project.updated_at else None,
        "generated_from": {
            "project_id": project.id,
            "project_name": project.name,
            "spec_hash": harvest.get("spec_hash"),
            "spec_changed": harvest.get("spec_hash") != mapspec.spec_hash(spec),
        },
        "meta": {
            "brief": project.brief,
            "institution": project.institution_code,
            "scope": harvest.get("scope"),
            "modifier": harvest.get("modifier"),
            "calibration": cal,
            "noiseSimilarity": float(spec.get("noise_similarity", 0.35)),
            "skippedNoise": skipped,
        },
        "methods": [
            {
                **out_row,
                "scale": next(
                    (r.get("scale") for r in mapspec.rows(spec) if r["id"] == out_row["id"]), None
                ),
                "notes": next(
                    (r.get("notes") for r in mapspec.rows(spec) if r["id"] == out_row["id"]), {}
                ),
                "measured": measured.get(out_row["id"], {}),
                "patterns": [],
            }
            for out_row in harvest["rows"].values()
        ],
        "targets": list(harvest["columns"].values()),
        "cells": [dict(cell, key=key) for key, cell in cells_out.items()],
        "probes": [
            {
                "id": probe["id"],
                **probes_out.get(probe["id"], {}),
            }
            for probe in mapspec.probes(spec)
        ],
        "clusters": clusters_out,
        "papers": papers_out,
        "quotes": quotes,
        "institution": {
            "name": inst.name if inst else None,
            "code": project.institution_code,
            "people": _people_out(people_map, papers_out),
            **ecosystem_data,
        },
    }

    async with maker() as session:
        await save_artifact(session, project.id, "map.json", map_json)
        await projects.log_event(
            session,
            project.id,
            "map_build",
            {"papers": len(papers_out), "clusters": len(clusters_out), "quotes": len(quotes)},
        )
    handle.progress(stage="Done", done=4, total=4)
    return {
        "papers": len(papers_out),
        "clusters": len(clusters_out),
        "quotes": len(quotes),
        "skipped_noise": skipped,
    }


def _is_home(work_row: MapperWork, inst_dois: set[str]) -> bool:
    return bool(work_row.doi and work_row.doi.lower() in inst_dois)


def _in_map_refs(work_row: MapperWork, by_oaid: dict[str, MapperWork]) -> list[str]:
    out = []
    for ref in work_row.referenced_openalex_ids or []:
        if ref in by_oaid and by_oaid[ref].openalex_id:
            out.append(_short_id(ref))
    return out


def _author_line(authors: list[dict[str, Any]] | None) -> str:
    names = [a.get("name") or "" for a in (authors or []) if a.get("name")]
    return ", ".join(names[:3]) + (" et al." if len(names) > 3 else "")


def _primary_topic(work_row: MapperWork) -> str | None:
    for topic in work_row.topics or []:
        if topic.get("scheme") == "openalex":
            return topic.get("name")
    return (work_row.topics or [{}])[0].get("name")


def _candidate(work_row: MapperWork) -> dict[str, Any]:
    return {
        "work_id": work_row.id,
        "openalex_id": work_row.openalex_id,
        "doi": (work_row.doi or "").lower() or None,
        "pmcid": work_row.pmcid,
        "title": work_row.title,
        "year": work_row.year,
        "abstract": work_row.abstract,
        "cites": (work_row.cited_by or {}).get("openalex", 0),
    }


def _cluster(embeddings: np.ndarray, spec: dict[str, Any]) -> tuple[np.ndarray, np.ndarray]:
    """UMAP to 2D (normalised to 0..1) plus KMeans labels; degenerate
    inputs fall back to one centred cluster."""
    from sklearn.cluster import KMeans
    from umap import UMAP

    n = len(embeddings)
    if n < 8:
        xy = np.full((n, 2), 0.5)
        return xy, np.zeros(n, dtype=int)
    neighbors = int(min(15, n - 1))
    reducer = UMAP(
        n_neighbors=neighbors, min_dist=0.08, metric="cosine", random_state=42, n_components=2
    )
    xy = reducer.fit_transform(embeddings)
    mins, maxs = xy.min(axis=0), xy.max(axis=0)
    span = np.where(maxs - mins < 1e-9, 1.0, maxs - mins)
    xy = (xy - mins) / span
    requested = int(spec.get("k", 16))
    k = max(2, min(requested, max(2, n // 5)))
    labels = KMeans(n_clusters=k, n_init=10, random_state=42).fit_predict(embeddings)
    return xy, labels


def _noise_clusters(
    embeddings: np.ndarray,
    labels: np.ndarray,
    brief_vector: np.ndarray | None,
    spec: dict[str, Any],
) -> dict[int, bool]:
    """Clusters whose mean cosine to the brief sits below the threshold
    are keyword-noise (grey and hidden by default in the view)."""
    threshold = float(spec.get("noise_similarity", 0.35))
    if brief_vector is None or threshold <= 0:
        return {}
    out: dict[int, bool] = {}
    for c in np.unique(labels):
        members = embeddings[labels == c]
        sims = (members @ brief_vector) / (
            np.linalg.norm(members, axis=1) * np.linalg.norm(brief_vector) + 1e-9
        )
        out[int(c)] = bool(float(np.mean(sims)) < threshold)
    return out


def _ctfidf_labels(texts: list[str], labels: np.ndarray, k: int) -> dict[int, list[str]]:
    """Class-based TF-IDF: one document per cluster, top terms per class."""
    from sklearn.feature_extraction.text import TfidfVectorizer

    docs = [
        " ".join(t for t, label in zip(texts, labels, strict=True) if label == c) for c in range(k)
    ]
    try:
        vectorizer = TfidfVectorizer(
            stop_words="english",
            ngram_range=(1, 2),
            max_df=0.5,
            token_pattern=r"(?u)\b[a-zA-Z][a-zA-Z-]{2,}\b",
        )
        matrix = vectorizer.fit_transform(docs)
    except ValueError:
        return {}
    vocab = vectorizer.get_feature_names_out()
    out: dict[int, list[str]] = {}
    for c in range(k):
        scores = matrix[c].toarray()[0]
        order = np.argsort(-scores)[:6]
        out[c] = [str(vocab[i]) for i in order if scores[i] > 0]
    return out


def _cluster_chips(members: list[MapperWork]) -> tuple[dict[str, list[str]], list[str]]:
    """Per-cluster topic chips: the top three topic names per scheme, plus
    the consensus names that at least two schemes support (the
    side-by-side consensus row of the cluster view)."""
    by_scheme: dict[str, dict[str, int]] = {}
    for row in members:
        for topic in row.topics or []:
            scheme = str(topic.get("scheme") or "").strip()
            name = str(topic.get("name") or "").strip()
            if scheme and name:
                counts = by_scheme.setdefault(scheme, {})
                counts[name] = counts.get(name, 0) + 1
    chips = {
        scheme: [name for name, _ in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:3]]
        for scheme, counts in sorted(by_scheme.items())
    }
    support: dict[str, int] = {}
    display: dict[str, str] = {}
    for names in chips.values():
        for name in names:
            norm = name.lower()
            support[norm] = support.get(norm, 0) + 1
            display.setdefault(norm, name)
    consensus = [
        display[norm]
        for norm, n in sorted(support.items(), key=lambda kv: (-kv[1], kv[0]))
        if n >= 2
    ][:4]
    return chips, consensus


def _verdicts(
    harvest: dict[str, Any], spec: dict[str, Any]
) -> tuple[dict[str, dict[str, Any]], dict[str, float | None]]:
    """Per-cell totals, expected counts and verdicts (the calibrated gap
    rules), keeping each cell's stored top-work ids. `gap` marks the
    absolute rule (fewer than gap_papers papers in a bench row)."""
    cal = mapspec.calibration(spec)
    cells: dict[str, dict[str, Any]] = {}
    for key, cell in harvest["cells"].items():
        cells[key] = {
            "m": cell["m"],
            "t": cell["t"],
            "total": cell["total"],
            "inst": cell.get("inst"),
            "modifier": cell.get("modifier"),
            "modifier_inst": cell.get("modifier_inst"),
            "years": cell.get("years") or {},
            "top": cell.get("top") or [],
            "expected": None,
            "verdict": None,
            "gap": False,
        }
    baseline_rows = {
        row_id
        for row_id, info in harvest["rows"].items()
        if info.get("abstraction") not in mapspec.NO_BASELINE_ABSTRACTIONS
    }
    expected_map = gaps.expected_counts(
        [dict(c, key=key) for key, c in cells.items()],
        column_kinds={col_id: col["kind"] for col_id, col in harvest["columns"].items()},
        baseline_rows=baseline_rows,
    )
    for key, expected in expected_map.items():
        cells[key]["expected"] = expected
        cells[key]["verdict"] = gaps.verdict(
            cells[key]["total"],
            expected,
            min_expected=cal["min_expected"],
            deficit_ratio=cal["deficit_ratio"],
            surplus_ratio=cal["surplus_ratio"],
        )
    # The absolute gap flag rides on bench rows regardless of the verdict;
    # the view combines it with the verdict (gap / gap and deficit).
    for cell in cells.values():
        abstraction = harvest["rows"].get(cell["m"], {}).get("abstraction")
        bench_row = abstraction in ("in vitro", "ex vivo")
        cell["gap"] = gaps.is_gap(cell["total"], gap_papers=cal["gap_papers"], bench_row=bench_row)
    return cells, expected_map


def _people_out(
    people_map: dict[str, list[dict[str, str]]], papers: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Grouped institution people (the utPeople shape) from the DOI join."""
    by_id: dict[str, dict[str, Any]] = {}
    for doi, people in people_map.items():
        paper_ids = [p["id"] for p in papers if p.get("doi") == doi]
        for person in people:
            entry = by_id.setdefault(
                person["id"],
                {"id": person["id"], "name": person["name"], "groups": set(), "papers": set()},
            )
            entry["groups"].add(person["group"])
            entry["papers"].update(paper_ids)
    return sorted(
        (
            {
                "id": entry["id"],
                "name": entry["name"],
                "groups": sorted(entry["groups"]),
                "papers": sorted(entry["papers"]),
            }
            for entry in by_id.values()
        ),
        key=lambda e: (-len(e["papers"]), e["name"]),
    )
