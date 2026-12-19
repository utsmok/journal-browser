"""Where the Opindx OJF scores disagree with the stored OpenAlex record.

The Opindx harvest (harvest/opindx.py) keeps one row per canonical
journal identity and citation year. For the journals OJB also knows --
matched on ISSN-L or on the OpenAlex id -- this module rebuilds both
sides as bibliocanon SourceRecords (the Opindx row straight from its
columns, the OpenAlex side from the stored sweep payload through the
same adapter venue fusion uses), fuses the pair, and reports what
bibliocanon's ``discrepancies()`` and ``agreement()`` make of it.
Opindx is not in bibliocanon's CORRECTIONS registry, so a disagreement
carries no fix_at channel: the answer is the table itself, for the
dataset curators. Building the page takes about four minutes on 117,000
journals, too slow for a request, so jobs/harvest_opindx.py builds it after
each load (the same weekly wave refreshes the OpenAlex payloads first) and
stores it as JSON under the landing dir; the admin endpoint reads that file.
"""

import logging
from datetime import UTC, datetime
from itertools import batched
from pathlib import Path
from typing import Any

from bibliocanon.discrepancies import agreement, discrepancies
from bibliocanon.fusion import fuse
from bibliocanon.model import EntityKind, Link, LinkKind, Pid
from bibliocanon.record import SourceRecord
from bibliocanon.venue import VenueFacts
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..schemas import (
    OpindxDiscrepancyOut,
    OpindxDiscrepancyPageOut,
    VenueAgreementOut,
)
from ..source_payloads import openalex_record, stored_payloads

logger = logging.getLogger(__name__)

#: The newest citation year in the table (one year per harvest run).
_CHUNK = 2000
_NEWEST_YEAR = text("SELECT max(score_year) AS year FROM opindx_journals")

#: Opindx rows of one year that match a journal OJB knows, on ISSN-L or
#: on the OpenAlex id (the dataset's oa:-keyed rows).
_JOIN = text(
    "SELECT o.*, j.issn_l AS journal_issn_l, j.title AS journal_title,"
    " j.openalex_id AS journal_openalex_id"
    " FROM opindx_journals o JOIN journals j"
    " ON (o.issn_l IS NOT NULL AND o.issn_l = j.issn_l)"
    " OR (o.openalex_id IS NOT NULL AND o.openalex_id = j.openalex_id)"
    " WHERE o.score_year = :year"
)


def _issns(raw: str | None) -> list[str]:
    """The row's ISSNs, stored "; "-separated."""
    if not raw:
        return []
    return [part.strip() for part in raw.split(";") if part.strip()]


def opindx_record(row: Any, fetched_at: datetime) -> SourceRecord | None:
    """One opindx_journals row as a SourceRecord; None when the row
    carries neither an ISSN-L nor an OpenAlex id, which fuses nowhere."""
    issn_l = row.issn_l
    openalex_id = row.openalex_id
    if not issn_l and not openalex_id:
        return None
    links = []
    if issn_l:
        links.append(Link(kind=LinkKind.SAME, pid=Pid(scheme="issnl", value=issn_l)))
    if openalex_id:
        links.append(Link(kind=LinkKind.SAME, pid=Pid(scheme="openalex", value=openalex_id)))
    return SourceRecord(
        source="opindx",
        record_id=row.canonical_journal_key,
        fetched_at=fetched_at,
        links=links,
        facts=VenueFacts(
            kind=EntityKind.VENUE,
            name=row.title,
            publisher=row.publisher,
            issn_l=issn_l,
            issns=_issns(row.issns),
            open_access=row.is_open_access,
        ),
    )


async def build_page(session: AsyncSession) -> OpindxDiscrepancyPageOut:
    newest = (await session.execute(_NEWEST_YEAR)).scalar()
    if newest is None:
        return OpindxDiscrepancyPageOut(score_year=0, total=0, items=[], agreement=[])
    rows = (await session.execute(_JOIN, {"year": newest})).all()

    conn = await session.connection()
    now = datetime.now(UTC)
    items: list[OpindxDiscrepancyOut] = []
    counts: dict[tuple[str, str, str], list[int]] = {}
    compared = 0
    # All 117,000 OpenAlex payloads at once exceed the 3 GB container limit.
    for chunk in batched(rows, _CHUNK):
        payloads = await conn.run_sync(
            stored_payloads,
            "openalex",
            "sources",
            [r.journal_openalex_id for r in chunk if r.journal_openalex_id],
        )
        for row in chunk:
            op = opindx_record(row, now)
            if op is None:
                continue
            stored = payloads.get(row.journal_openalex_id) if row.journal_openalex_id else None
            if stored is None:
                continue
            ox = openalex_record(stored[0], stored[1])
            if ox is None:
                continue
            fused = fuse([op, ox])[0]
            compared += 1
            for d in discrepancies([fused]):
                items.append(
                    OpindxDiscrepancyOut(
                        issn_l=row.journal_issn_l,
                        title=row.journal_title,
                        openalex_id=row.journal_openalex_id,
                        canonical_journal_key=row.canonical_journal_key,
                        score_year=row.score_year,
                        field=d.field,
                        level=d.level.value,
                        chosen=list(d.chosen),
                        chosen_value=d.chosen_value,
                        values=dict(d.values),
                        dissent=list(d.dissent),
                    )
                )
            for a in agreement([fused]):
                slot = counts.setdefault((a.field, a.left, a.right), [0, 0, 0, 0])
                slot[0] += a.compared
                slot[1] += a.agreed
                slot[2] += a.minor
                slot[3] += a.conflicted
    logger.info(
        "opindx discrepancies: %d journals compared, %d disagreements",
        compared,
        len(items),
    )
    return OpindxDiscrepancyPageOut(
        score_year=newest,
        total=len(items),
        items=items,
        agreement=[
            VenueAgreementOut(
                field=field,
                left=left,
                right=right,
                compared=slot[0],
                agreed=slot[1],
                minor=slot[2],
                conflicted=slot[3],
                rate=slot[1] / slot[0] if slot[0] else None,
            )
            for (field, left, right), slot in sorted(counts.items())
        ],
    )


def _page_path() -> Path:
    return Path(get_settings().landing_dir) / "cache" / "opindx_discrepancies.json"


async def store_page(session: AsyncSession) -> OpindxDiscrepancyPageOut:
    """Build the page and replace the stored file in one rename."""
    page = await build_page(session)
    path = _page_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(page.model_dump_json())
    tmp.replace(path)
    return page


def opindx_discrepancies() -> OpindxDiscrepancyPageOut | None:
    """The stored page for the newest citation year; None before the first build."""
    path = _page_path()
    if not path.exists():
        return None
    return OpindxDiscrepancyPageOut.model_validate_json(path.read_bytes())
