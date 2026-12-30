"""Citation-edge storage for the mapper.

Rows land in ``mapper_citation_edges`` one per (citing, cited, source);
the generic merge rules live in ``bibliocanon.edges``. Both ends must
already be ``mapper_works`` rows (the expansion resolves ids first).
Readers get the per-source rows here and the merged view (confidence,
reference-list rank) from ``bibliocanon.edges.merge_edges``.
"""

import logging
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any, cast

from sqlalchemy import CursorResult, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from ...models import MapperCitationEdge, MapperWork
from . import works as works_service

logger = logging.getLogger(__name__)


async def record(
    session: AsyncSession,
    edges: Iterable[tuple[int, int, str, bool]],
) -> int:
    """Insert edge rows, one per (citing_id, cited_id, source).

    A row that exists keeps its first observation and gains the
    reference-list flag when the new observation read a reference list.
    Rows are one INSERT with ON CONFLICT, so a rerun is cheap. Returns
    how many rows were inserted (updates are not counted).
    """
    # One INSERT ... ON CONFLICT may not touch a row twice, and callers
    # can yield the same edge twice (a linked reference and its raw DOI).
    merged: dict[tuple[int, int, str], bool] = {}
    for citing, cited, source, from_reference_list in edges:
        key = (citing, cited, source)
        merged[key] = merged.get(key, False) or from_reference_list
    now = datetime.now(UTC)
    values = [
        {
            "citing_id": citing,
            "cited_id": cited,
            "source": source,
            "from_reference_list": from_reference_list,
            "observed_at": now,
        }
        for (citing, cited, source), from_reference_list in merged.items()
    ]
    inserted = 0
    # asyncpg caps a statement at 32,767 bind parameters (5 per row).
    for start in range(0, len(values), 5000):
        stmt = pg_insert(MapperCitationEdge).values(values[start : start + 5000])
        stmt = stmt.on_conflict_do_update(
            index_elements=["citing_id", "cited_id", "source"],
            set_={
                "from_reference_list": MapperCitationEdge.from_reference_list
                | stmt.excluded.from_reference_list,
            },
        )
        result = await session.execute(stmt)
        inserted += cast(CursorResult[Any], result).rowcount or 0
    await session.commit()
    return inserted


async def edges_between(
    session: AsyncSession,
    work_ids: list[int],
) -> list[MapperCitationEdge]:
    """Edges whose both ends are in ``work_ids`` (the local graph of one
    project view)."""
    if not work_ids:
        return []
    result = await session.execute(
        select(MapperCitationEdge).where(
            MapperCitationEdge.citing_id.in_(work_ids),
            MapperCitationEdge.cited_id.in_(work_ids),
        )
    )
    return list(result.scalars())


async def edges_touching(
    session: AsyncSession,
    work_ids: list[int],
) -> list[MapperCitationEdge]:
    """Edges with either end in ``work_ids`` (candidate connections to
    the selection, before filtering to the shown set)."""
    if not work_ids:
        return []
    result = await session.execute(
        select(MapperCitationEdge).where(
            MapperCitationEdge.citing_id.in_(work_ids) | MapperCitationEdge.cited_id.in_(work_ids)
        )
    )
    return list(result.scalars())


async def _version_record_keys(fused: list[Any]) -> list[tuple[str, Any, str]]:
    """Store record keys behind version links around the fused works: a
    work's own identifiers (the other side may declare IsVersionOf) and
    its version-link targets, so one inspector call shows the whole
    preprint/version-of-record group."""
    from bibliocanon.model import LinkKind

    pids: set[tuple[str, str]] = set()
    for work in fused:
        for pid in work.identifiers or []:
            pids.add((pid.scheme, pid.value))
        for link in work.links or []:
            if getattr(link, "kind", None) == LinkKind.VERSION and link.pid is not None:
                pids.add((link.pid.scheme, link.pid.value))
    return works_service.record_keys_for_version_pids(sorted(pids)) if pids else []


async def _missing_row_ids(session: AsyncSession, fused: list[Any], known: set[int]) -> set[int]:
    """mapper_works ids the fused works resolve to that are not loaded
    yet (versions found through record keys)."""
    scheme_column = works_service.row_scheme_columns()
    clauses = []
    for work in fused:
        for scheme, value in works_service._work_ids(work).items():
            column = scheme_column.get(scheme)
            if value and column:
                clauses.append(getattr(MapperWork, column) == value)
    if not clauses:
        return set()
    result = await session.execute(select(MapperWork.id).where(or_(*clauses)))
    return {row_id for row_id in result.scalars() if row_id not in known}


async def inspector_network(session: AsyncSession, work_id: int) -> dict[str, Any]:
    """Merged citation links and version groups for one work's inspector.

    The per-source rows touching ``work_id`` merge through
    :func:`bibliocanon.edges.merge_edges` (confidence = agreeing
    sources); version groups come from
    :func:`bibliocanon.versions.version_groups` over the re-fused rows,
    and :func:`bibliocanon.versions.rollup_edges` maps both edge ends to
    their group representative, so a citation of the preprint counts for
    the version of record. Ids in the result are mapper_works ids.
    """
    from bibliocanon.edges import EdgeObservation, merge_edges
    from bibliocanon.versions import rollup_edges, version_groups

    touching = await edges_touching(session, [work_id])
    row_ids = sorted({work_id, *(e.citing_id for e in touching), *(e.cited_id for e in touching)})
    result = await session.execute(
        select(MapperWork)
        .where(MapperWork.id.in_(row_ids))
        .options(defer(MapperWork.embedding), defer(MapperWork.embedding_text_hash))
    )
    rows = {row.id: row for row in result.scalars()}
    # VERSION links name works the edges may not touch; pull their
    # records (and rows, and edges) in so the group lists preprint and
    # record of record together even when only one has edge rows.
    base = works_service.refuse_rows(list(rows.values()))
    extra = await _version_record_keys(base)
    fused = works_service.refuse_rows(list(rows.values()), extra) if extra else base
    if extra:
        new_ids = await _missing_row_ids(session, fused, set(rows))
        if new_ids:
            result = await session.execute(
                select(MapperWork)
                .where(MapperWork.id.in_(sorted(new_ids)))
                .options(defer(MapperWork.embedding), defer(MapperWork.embedding_text_hash))
            )
            for row in result.scalars():
                rows[row.id] = row
            touching = await edges_touching(session, list(rows))

    # Map fused canonical ids to row ids and back (by the row's id
    # columns, so a re-fusion that splits a cluster still lands).
    scheme_column = works_service.row_scheme_columns()
    canon_of_row: dict[int, str] = {}
    row_of_canon: dict[str, MapperWork] = {}
    for work in fused:
        ids = works_service._work_ids(work)
        for row_id, row in sorted(rows.items()):
            if all(
                getattr(row, scheme_column[scheme]) == value
                for scheme, value in ids.items()
                if value
            ):
                if row_id not in canon_of_row:
                    canon_of_row[row_id] = work.canonical_id
                    row_of_canon.setdefault(work.canonical_id, row)
                break
    for row_id, row in rows.items():
        canon_of_row.setdefault(row_id, row.canonical_id)
        row_of_canon.setdefault(row.canonical_id, row)

    groups = version_groups(fused)
    observations = [
        EdgeObservation(
            citing=canon_of_row.get(edge.citing_id, str(edge.citing_id)),
            cited=canon_of_row.get(edge.cited_id, str(edge.cited_id)),
            source=edge.source,
            from_reference_list=edge.from_reference_list,
        )
        for edge in touching
    ]
    rolled = rollup_edges(merge_edges(observations), groups)

    def row_id_of(canon: str) -> int | None:
        row = row_of_canon.get(canon)
        return row.id if row is not None else None

    edges_out = [
        {
            "citing": citing,
            "cited": cited,
            "sources": list(edge.sources),
            "from_reference_list": edge.from_reference_list,
        }
        for edge in rolled
        if (citing := row_id_of(edge.citing)) is not None
        and (cited := row_id_of(edge.cited)) is not None
    ]

    versions: list[dict[str, Any]] = []
    seen: set[str] = set()
    for _canon, group in groups.items():
        if group.primary in seen or len(group.members) < 2:
            continue
        seen.add(group.primary)
        members = []
        for member_canon in sorted(group.members):
            row = row_of_canon.get(member_canon)
            if row is None:
                continue
            members.append(
                {
                    "work_id": row.id,
                    "primary": member_canon == group.primary,
                    "title": row.title,
                    "year": row.year,
                    "type": row.type,
                    "doi": row.doi,
                    "openalex_id": row.openalex_id,
                    "arxiv_id": row.arxiv_id,
                }
            )
        if len(members) >= 2:
            versions.append(
                {
                    "primary": row_id_of(group.primary),
                    "members": members,
                    "member_ids": [member["work_id"] for member in members],
                }
            )
    return {"edges": edges_out, "versions": versions}
