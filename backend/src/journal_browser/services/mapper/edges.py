"""Citation-edge storage for the mapper.

Rows land in ``mapper_citation_edges`` one per (citing, cited, source);
the generic merge rules live in ``canon_trial.edges``. Both ends must
already be ``mapper_works`` rows (the expansion resolves ids first).
Readers get the per-source rows here and the merged view (confidence,
reference-list rank) from ``canon_trial.edges.merge_edges``.
"""

import logging
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any, cast

from sqlalchemy import CursorResult, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from ...models import MapperCitationEdge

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
    values = [
        {
            "citing_id": citing,
            "cited_id": cited,
            "source": source,
            "from_reference_list": from_reference_list,
            "observed_at": datetime.now(UTC),
        }
        for citing, cited, source, from_reference_list in edges
    ]
    if not values:
        return 0
    stmt = pg_insert(MapperCitationEdge).values(values)
    stmt = stmt.on_conflict_do_update(
        index_elements=["citing_id", "cited_id", "source"],
        set_={
            "from_reference_list": MapperCitationEdge.from_reference_list
            | stmt.excluded.from_reference_list,
        },
    )
    result = await session.execute(stmt)
    await session.commit()
    return cast(CursorResult[Any], result).rowcount or 0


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
