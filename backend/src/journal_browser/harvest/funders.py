"""Funder canon: OpenAlex + OpenAIRE sweeps and the JISC link matrix.

Identifier canon shared by all three tables: ror is the bare lowercase
ROR id ("04ad7pn51"), fundref the bare FundRef number ("100009795").
"""

import json
import logging
from typing import Any

from bibliofabric.openaire import OpenAireClient, ProjectsFilters
from bibliofabric.openalex import OpenAlexClient
from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from journal_browser.config import get_settings
from journal_browser.identifiers import normalize_fundref, normalize_ror
from journal_browser.models import (
    FunderLink,
    JiscFunder,
    OpenaireFunder,
    OpenaireFunderStream,
    OpenalexFunder,
    WorkFunder,
)

from .common import HarvestDataError, paced_single_gets, run_harvest
from .openalex_journals import openalex_id_to_pk

logger = logging.getLogger(__name__)

#: pg_advisory_xact_lock key serializing funder_links rebuilds. The three
#: writers (harvest_openalex_funders, harvest_openaire_funders,
#: funder-ror-map) each delete-all + rebuild the whole table from shared
#: canon columns, so concurrent runs could interleave deletes and inserts
#: and drop links; under the lock each rebuild sees a settled canon and
#: lands atomically. Same key family as follow.JOURNALS_WRITE_LOCK_KEY.
FUNDER_LINKS_LOCK_KEY = 7_340_003

OPENAIRE_PAGE_SIZE = 100  # OpenAIRE graph v3 pageSize maximum
UPSERT_CHUNK = 2_000  # asyncpg caps statements at 32,767 binds


async def _upsert(session: AsyncSession, model: Any, pk: str, rows: list[dict[str, Any]]) -> int:
    """Chunked INSERT ... ON CONFLICT (pk) DO UPDATE; updated_at re-stamps
    to now() on every rerun.

    Upstream can canonicalize two ids into one payload, so fetched rows
    may repeat a pk. A batch containing the same pk twice makes Postgres
    reject the whole statement ("cannot affect row a second time"), so
    repeats collapse to the last row before chunking.
    """
    seen: dict[str, dict[str, Any]] = {}
    for row in rows:
        seen[row[pk]] = row
    rows = list(seen.values())
    for at in range(0, len(rows), UPSERT_CHUNK):
        chunk = rows[at : at + UPSERT_CHUNK]
        stmt = pg_insert(model.__table__).values(chunk)
        await session.execute(
            stmt.on_conflict_do_update(
                index_elements=[pk],
                set_={
                    **{c: getattr(stmt.excluded, c) for c in chunk[0] if c != pk},
                    "updated_at": text("now()"),
                },
            )
        )
    return len(rows)


def _openalex_row(f: Any) -> dict[str, Any]:
    """openalex_funders row from a bibliofabric.openalex Funder entity."""
    ids = getattr(f, "ids", None)

    def _id(key: str) -> Any:
        return getattr(ids, key, None) if ids is not None else None

    openalex_id = getattr(f, "id", None)
    if not openalex_id:
        raise RuntimeError("openalex sweep: funder row without id")
    return {
        # Bare pk form ("F4320308302"), matching work_funders and the
        # journals table; reruns key their known-set on it.
        "openalex_id": openalex_id_to_pk(openalex_id),
        "ror": normalize_ror(_id("ror")),
        # OpenAlex has no "fundref" id key: the FundRef DOI lives under
        # ids.doi ("10.13039/...") with the bare number in ids.crossref.
        "fundref": normalize_fundref(_id("fundref"), _id("doi"), _id("crossref")),
        "display_name": getattr(f, "display_name", None),
        "country_code": getattr(f, "country_code", None),
        "description": getattr(f, "description", None),
        "grant_count": getattr(f, "awards_count", None),
        "works_count": getattr(f, "works_count", None),
        "cited_by_count": getattr(f, "cited_by_count", None),
    }


async def refresh_openalex_funders(session: AsyncSession) -> dict[str, int]:
    """Re-fetch every stored funder's full payload (free singleton GETs),
    refreshing works_count / cited_by_count / grant_count that upstream
    recomputes. Complements harvest_openalex_funders, which only fills
    gaps: this route exists for upstream corrections such as the
    2026-11 citation re-matcher."""
    ids = sorted(
        {
            openalex_id_to_pk(r)
            for (r,) in (await session.execute(select(OpenalexFunder.openalex_id))).all()
        }
    )
    stats: dict[str, int] = {
        "selected": len(ids),
        "fetched": 0,
        "failed": 0,
    }
    if not ids:
        return stats
    client_kwargs: dict[str, Any] = {}
    if api_key := get_settings().openalex_api_key:
        client_kwargs["api_key"] = api_key
    # Chunked fetch + per-chunk commit with a fresh client each chunk:
    # long-lived keepalive sockets die during ingest gaps and the next
    # burst hangs on them (see refresh_existing_journals).
    chunk_size = 2_000
    for start in range(0, len(ids), chunk_size):
        chunk = ids[start : start + chunk_size]
        async with OpenAlexClient(**client_kwargs) as client:
            payloads, failed = await paced_single_gets(
                client.funders.get, [f"https://openalex.org/{i}" for i in chunk]
            )
        stats["failed"] += len(failed)
        if failed:
            logger.warning(
                "openalex funder refresh: %d lookups failed, e.g. %s",
                len(failed),
                sorted(failed)[:5],
            )
        fetched = [_openalex_row(payload) for payload in payloads.values() if payload is not None]
        stats["fetched"] += len(fetched)
        if fetched:
            await _upsert(session, OpenalexFunder, "openalex_id", fetched)
        await session.commit()
        logger.info(
            "openalex funder refresh: %d/%d ids done",
            min(start + chunk_size, len(ids)),
            len(ids),
        )
    logger.info("refresh_openalex_funders: %s", stats)
    return stats


async def harvest_openalex_funders(session: AsyncSession) -> dict[str, int]:
    """Backfill openalex_funders from works-linked funder ids, as a
    harvest_runs run (openalex/funder) that bumps the cache epoch on
    close."""
    config = {"via": "work_funders"}

    async def body(_ingest: Any) -> dict[str, int]:
        return await _openalex_funder_backfill(session)

    return await run_harvest("openalex", "funder", "backfill", config, body, session)


async def _openalex_funder_backfill(session: AsyncSession) -> dict[str, int]:
    """Backfill openalex_funders from works-linked funder ids.

    work_funders rows (landed by the free per-DOI work-funder harvest)
    carry every funder the corpus actually cites; fetch full payloads for
    just the ids the table lacks via paced free single-entity GETs. The
    old full-universe listing is retired: the app only resolves
    works-linked funders, and singletons cost no credits so gap-filling
    works even with the daily budget at zero. Idempotent: reruns fetch
    nothing new. Ends with refresh_funder_links so canon links stay
    fresh."""
    stats: dict[str, int] = {
        "linked_ids": 0,
        "todo": 0,
        "fetched": 0,
        "failed": 0,
        "with_ror": 0,
        "with_fundref": 0,
        "funder_links": 0,
    }
    ids = sorted(
        {
            r
            for (r,) in (
                await session.execute(select(WorkFunder.funder_openalex_id).distinct())
            ).all()
        }
    )
    stats["linked_ids"] = len(ids)
    known = {
        openalex_id_to_pk(r)
        for (r,) in (await session.execute(select(OpenalexFunder.openalex_id))).all()
    }
    todo = [f"https://openalex.org/{i}" for i in ids if i not in known]
    stats["todo"] = len(todo)
    fetched: list[dict[str, Any]] = []
    if todo:
        client_kwargs: dict[str, Any] = {}
        if api_key := get_settings().openalex_api_key:
            client_kwargs["api_key"] = api_key
        async with OpenAlexClient(**client_kwargs) as client:
            payloads, failed = await paced_single_gets(client.funders.get, todo)
        for _pid, payload in payloads.items():
            if payload is not None:
                fetched.append(_openalex_row(payload))
        stats["fetched"] = len(fetched)
        stats["failed"] = len(failed)
        if failed:
            logger.warning(
                "openalex funder backfill: %d lookups failed, e.g. %s",
                len(failed),
                sorted(failed)[:5],
            )
        if fetched:
            await _upsert(session, OpenalexFunder, "openalex_id", fetched)
            stats["with_ror"] = sum(1 for r in fetched if r["ror"])
            stats["with_fundref"] = sum(1 for r in fetched if r["fundref"])
    stats["funder_links"] = await refresh_funder_links(session)
    logger.info("harvest_openalex_funders: %s", stats)
    return stats


#: Curated OpenAIRE funder codes for the canon pull. OpenAIRE Graph has
#: no funder enumeration endpoint (verified 2026-11-02 against v1/v2/v3 +
#: SKG-IF api-docs), but the projects endpoint accepts funding.funder.shortname
#: (V4; ProjectsFilters.funding_funder_shortname) and every hit carries the
#: funder canon in funding.funder. Codes verified live 2026-11-02 (projects
#: numFound): NWO 48170, EC 130457, WT 21507, NSF 601434. ERC/EU returned 0
#: (ERC projects ride under EC streams). Extend this list only after
#: live-verifying a code, never blind.
OPENAIRE_FUNDER_CODES = ("NWO", "EC", "WT", "NSF")


def _openaire_row(funder: Any) -> dict[str, Any]:
    """openaire_funders row from a bibliofabric.openaire FundingFunder payload."""
    oid = str(getattr(funder, "id", "") or "").strip()
    if not oid:
        raise RuntimeError("openaire sweep: funder row without id")
    jurisdiction = getattr(funder, "jurisdiction", None)
    pid = getattr(funder, "pid", None)
    return {
        "openaire_id": oid,
        "name": getattr(funder, "name", None),
        "short_name": getattr(funder, "shortname", None),
        "website_url": None,
        "jurisdiction": getattr(jurisdiction, "code", None),
        "ror": normalize_ror(pid, json.dumps(funder.model_dump(), default=str)),
    }


async def harvest_openaire_funders(session: AsyncSession) -> dict[str, int]:
    """Curated OpenAIRE funder canon pull -> openaire_funders upsert, as a
    harvest_runs run (openaire/funder) that bumps the cache epoch on
    close."""
    config = {"codes": list(OPENAIRE_FUNDER_CODES)}

    async def body(_ingest: Any) -> dict[str, int]:
        return await _openaire_funder_sweep(session)

    return await run_harvest("openaire", "funder", "canon", config, body, session)


async def _openaire_funder_sweep(session: AsyncSession) -> dict[str, int]:
    """Curated OpenAIRE funder canon pull -> openaire_funders upsert.

    OpenAIRE Graph exposes no funder enumeration (see
    OPENAIRE_FUNDER_CODES), so we sample one page of projects per verified
    funding.funder.shortname and collect the funder canon from funding.funder.
    Idempotent: reruns refresh every row.
    """
    stats = {"codes": 0, "projects_seen": 0, "upserted": 0, "with_ror": 0}
    by_id: dict[str, dict[str, Any]] = {}
    mailto = get_settings().contact_email or None
    async with OpenAireClient(mailto=mailto) as client:
        for code in OPENAIRE_FUNDER_CODES:
            resp = await client.projects.search(
                filters=ProjectsFilters(funding_funder_shortname=code),
                page_size=OPENAIRE_PAGE_SIZE,
                page=1,
            )
            stats["codes"] += 1
            results = resp.results or []
            stats["projects_seen"] += len(results)
            for project in results:
                # funding is one ProjectFunding object (hierarchical v3
                # structure); fundings, when present, is the flat list.
                fundings = list(project.fundings or [])
                if project.funding is not None:
                    fundings.append(project.funding)
                for f in fundings:
                    canon = getattr(f, "funder", None)
                    if canon is None or not getattr(canon, "id", None):
                        continue
                    by_id.setdefault(canon.id, _openaire_row(canon))
    rows = list(by_id.values())
    if not rows:
        raise RuntimeError("openaire sweep: zero funders returned")
    stats["upserted"] = await _upsert(session, OpenaireFunder, "openaire_id", rows)
    stats["with_ror"] = sum(1 for r in rows if r["ror"])
    stats["funder_links"] = await refresh_funder_links(session)
    stats["streams"] = await harvest_openaire_funder_streams(session)
    logger.info("harvest_openaire_funders: %s", stats)
    return stats


async def harvest_openaire_funder_streams(session: AsyncSession) -> int:
    """Top funding streams per OPENAIRE_FUNDER_CODES funder -> rebuild.

    Source is the official OpenAIRE Graph v4 projects facet
    funding.level0.id per funder short name, through bibliofabric
    (projects.facets): the funding the funder distributes, with project
    counts. We keep the top ten per funder by count (ties broken by
    level0_id, so the result is stable from run to run); grant amounts
    are deliberately not harvested (zero or missing for most funders, so
    sums would mislead). Idempotent: replaces the whole table every
    run."""
    funder_id_by_code = {
        str(short_name): str(openaire_id)
        for short_name, openaire_id in (
            await session.execute(
                select(OpenaireFunder.short_name, OpenaireFunder.openaire_id).where(
                    OpenaireFunder.short_name.in_(OPENAIRE_FUNDER_CODES)
                )
            )
        ).all()
        if short_name and openaire_id
    }
    seen_keys: set[tuple[str, str]] = set()
    rows: list[dict[str, Any]] = []
    mailto = get_settings().contact_email or None
    async with OpenAireClient(mailto=mailto) as client:
        for code in OPENAIRE_FUNDER_CODES:
            expected_funder_id = funder_id_by_code.get(code)
            if not expected_funder_id:
                continue
            facets = await client.projects.facets(
                "funding.level0.id",
                filters=ProjectsFilters(funding_funder_shortname=code),
                page_size=1,
            )
            counts = facets.get("funding.level0.id", {})
            # Filter to this funder's own streams BEFORE slicing the top 10
            # so co-funded foreign streams never consume slots or collide on PK.
            own_counts = [
                (level0_id, count)
                for level0_id, count in counts.items()
                if level0_id.rpartition("::")[0] == expected_funder_id
            ]
            ranked = sorted(own_counts, key=lambda kv: (-kv[1], kv[0]))[:10]
            for level0_id, count in ranked:
                funder_id, _, name = level0_id.rpartition("::")
                pk = (funder_id, level0_id)
                if pk in seen_keys:
                    continue
                seen_keys.add(pk)
                rows.append(
                    {
                        "funder_openaire_id": funder_id,
                        "level0_id": level0_id,
                        "name": name or None,
                        "n_projects": int(count),
                    }
                )
    if not rows:
        raise HarvestDataError("openaire funder streams: zero streams returned; refusing to wipe")
    await session.execute(text("delete from openaire_funder_streams"))
    for chunk in range(0, len(rows), UPSERT_CHUNK):
        await session.execute(
            pg_insert(OpenaireFunderStream).values(rows[chunk : chunk + UPSERT_CHUNK])
        )
    await session.commit()
    logger.info(
        "harvest_openaire_funder_streams: %d rows across %d funders",
        len(rows),
        len({r["funder_openaire_id"] for r in rows}),
    )
    return len(rows)


async def funder_link_matrix(session: AsyncSession) -> dict[str, int]:
    """How many jisc funders link to openalex/openaire canon via ror
    (and fundref -> openalex.fundref). Report only; no link table."""
    jisc = (await session.execute(select(JiscFunder.ror, JiscFunder.fundref))).all()
    jisc_ror = {r for (r, _) in jisc if r}
    jisc_fundref = {f for (_, f) in jisc if f}

    oa = (await session.execute(select(OpenalexFunder.ror, OpenalexFunder.fundref))).all()
    oa_ror = {r for (r, _) in oa if r}
    oa_fundref = {f for (_, f) in oa if f}

    aire_ror = {
        r
        for (r,) in (
            await session.execute(select(OpenaireFunder.ror).where(OpenaireFunder.ror.is_not(None)))
        ).all()
    }

    matrix = {
        "jisc_funders": len(jisc),
        "jisc_with_ror": len(jisc_ror),
        "jisc_with_fundref": len(jisc_fundref),
        "openalex_funders": len(oa),
        "openalex_with_ror": len(oa_ror),
        "openalex_with_fundref": len(oa_fundref),
        "openaire_funders": int(
            (
                await session.execute(select(func.count()).select_from(OpenaireFunder.__table__))
            ).scalar()
            or 0
        ),
        "openaire_with_ror": len(aire_ror),
        "jisc_ror_in_openalex": len(jisc_ror & oa_ror),
        "jisc_fundref_in_openalex": len(jisc_fundref & oa_fundref),
        "jisc_ror_in_openaire": len(jisc_ror & aire_ror),
        "jisc_ror_in_both_sources": len(jisc_ror & oa_ror & aire_ror),
    }
    logger.info("funder_link_matrix: %s", matrix)
    return matrix


async def refresh_funder_links(session: AsyncSession) -> int:
    """Rebuild funder_links from the ror/fundref columns (idempotent).

    Called after each funder harvest so the table never goes stale; the
    API's canon links, search aliases and OpenAIRE identity blocks read it.
    source_id is the bare OpenAlex id ("F4320320300") whatever form the
    openalex_funders row stores, so one twin is one link. One twin
    matching via both ror AND fundref links once (ror wins — insert
    order); ON CONFLICT DO NOTHING keeps the fundref pass from violating
    funder_links_pkey on that (funder_id, source, source_id).

    Concurrent rebuilds serialize on FUNDER_LINKS_LOCK_KEY: the delete +
    rebuild lands atomically from other transactions' point of view (the
    commit is the only visible moment), and no writer's rows are deleted
    out from under it mid-rebuild."""
    await session.execute(
        text("SELECT pg_advisory_xact_lock(:key)"), {"key": FUNDER_LINKS_LOCK_KEY}
    )
    # SQL twin of identifiers.bare_openalex_id.
    bare = "regexp_replace(o.openalex_id, '^https://openalex.org/', '')"
    await session.execute(text("delete from funder_links"))
    for source_sql in (
        "INSERT INTO funder_links (funder_id, source, source_id, via)"
        f" SELECT j.id, 'openalex', {bare}, 'ror'"
        " FROM jisc_funders j JOIN openalex_funders o ON o.ror = j.ror"
        " WHERE j.ror IS NOT NULL"
        " ON CONFLICT DO NOTHING",
        "INSERT INTO funder_links (funder_id, source, source_id, via)"
        f" SELECT j.id, 'openalex', {bare}, 'fundref'"
        " FROM jisc_funders j JOIN openalex_funders o ON o.fundref = j.fundref"
        " WHERE j.fundref IS NOT NULL"
        " ON CONFLICT DO NOTHING",
        "INSERT INTO funder_links (funder_id, source, source_id, via)"
        " SELECT j.id, 'openaire', a.openaire_id, 'ror'"
        " FROM jisc_funders j JOIN openaire_funders a ON a.ror = j.ror"
        " WHERE j.ror IS NOT NULL"
        " ON CONFLICT DO NOTHING",
    ):
        await session.execute(text(source_sql))
    await session.commit()
    n = int(
        (await session.execute(select(func.count()).select_from(FunderLink.__table__))).scalar()
        or 0
    )
    logger.info("refresh_funder_links: %d links", n)
    return n
