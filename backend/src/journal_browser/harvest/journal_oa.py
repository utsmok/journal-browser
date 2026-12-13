"""Observe a journal's real OA color from locally held works.

OpenAlex marks many venues `is_oa` without saying which OA color applies
(DOAJ membership and APC prices cover only part of the corpus). Instead
of sampling works per venue over the API, aggregate the stored oa_status
of works already linked to each journal and store the modal non-green
status in journals.oa_status_observed. Green is ignored because it
reflects repository copies, not the venue's model (owner decision
2026-10-27). The color is re-derived whenever the stored one no longer
matches the current work mix (change-driven, not fill-once), so it costs
zero API calls and never flaps: the modal rule is deterministic over the
same works.
"""

import logging
from typing import Any, cast

from sqlalchemy import Table, bindparam, func, select
from sqlalchemy import update as sa_update
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Journal, Work
from .common import run_harvest
from .follow import journals_write_lock

logger = logging.getLogger(__name__)

SOURCE = "openalex"
ENTITY_TYPE = "works"
FILTER_SET = "oa-color-local"
#: Deterministic tie-break order for the modal color.
_COLOR_ORDER = ("gold", "diamond", "hybrid", "bronze", "closed", "green")
#: Statuses that say something about the venue itself; green reflects
#: repository copies, not the venue's model.
_AT_VENUE = ("gold", "diamond", "hybrid", "bronze", "closed")


def observed_color(counts: dict[str, int]) -> str | None:
    """Modal non-green oa_status from per-status work counts.

    Empty counts (no status-bearing work) give None (= no evidence);
    counts without a venue status store 'green' (= venue color unknown);
    ties and unexpected values resolve deterministically via _COLOR_ORDER.
    """
    if not counts:
        return None
    known = [s for s in counts if s in _COLOR_ORDER]
    if not known:
        return "green"
    return max(known, key=lambda s: (counts[s], -_COLOR_ORDER.index(s)))


async def derive_oa_colors_local(session: AsyncSession) -> dict[str, Any]:
    """Derive journals.oa_status_observed from stored works; no API calls.

    Aggregates oa_status over every stored work linked via
    works.journal_issn_l, then writes journals whose stored color differs
    from the current modal color: first fills, plus re-derivations when
    the work mix moved. The write runs in chunked transactions under the
    journals write lock, so a full first fill does not block other
    writers for minutes.
    """
    write_chunk = 5_000

    async def body(ingest: Any) -> dict[str, int]:
        counts: dict[str, dict[str, int]] = {}
        for issn_l, status, n in (
            await session.execute(
                select(Work.journal_issn_l, Work.oa_status, func.count())
                .where(
                    Work.oa_status.is_not(None),
                    Work.journal_issn_l.is_not(None),
                    # Orphaned ISSNs (journal row gone) have nothing to write.
                    Work.journal_issn_l.in_(select(Journal.issn_l)),
                )
                .group_by(Work.journal_issn_l, Work.oa_status)
            )
        ).all():
            # Both columns are filtered non-NULL above.
            counts.setdefault(cast("str", issn_l), {})[cast("str", status)] = n
        stored = dict(
            (
                await session.execute(
                    select(Journal.issn_l, Journal.oa_status_observed).where(
                        Journal.issn_l.in_(counts)
                    )
                )
            ).all()
        )
        fills: list[dict[str, Any]] = []
        rederived = 0
        for issn_l, mix in counts.items():
            color = observed_color(mix)
            prev = stored.get(issn_l)
            if color is None or prev == color:
                continue
            fills.append({"b_issn_l": issn_l, "b_color": color})
            rederived += prev is not None
        journals_t = cast(Table, Journal.__table__)
        written = 0
        for at in range(0, len(fills), write_chunk):
            chunk = fills[at : at + write_chunk]
            await journals_write_lock(session)
            await session.execute(
                sa_update(journals_t)
                .values(oa_status_observed=bindparam("b_color"))
                .where(
                    journals_t.c.issn_l == bindparam("b_issn_l"),
                    journals_t.c.oa_status_observed.is_distinct_from(bindparam("b_color")),
                ),
                chunk,
            )
            written += len(chunk)
            await ingest.commit()
        stats = {
            "journals_with_works": len(counts),
            "colored": written,
            "rederived": rederived,
        }
        if written:
            logger.info("oa colors: %s", stats)
        return stats

    return await run_harvest(SOURCE, ENTITY_TYPE, FILTER_SET, {"via": "local_works"}, body, session)
