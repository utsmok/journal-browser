"""Where DOAJ and OpenAlex disagree about a journal.

harvest/venue_fusion.py stores each fused field's per-source values on
the journal (journals.fused_provenance, one bibliocanon FieldProvenance
per field). This module reads them the way bibliocanon's
``discrepancies()`` and ``agreement()`` read a fused entity: an entry
whose conflict level is not ``none`` is a disagreement (the rule of
``Canonical.conflicts``), its dissenting sources say who to tell, and
bibliocanon's CORRECTIONS say where and in which shape
(``correction_drafts``). The index is built once per cache epoch, which
the fusion pass bumps through its harvest run.
"""

from collections import Counter

from bibliocanon.discrepancies import CORRECTIONS, Discrepancy, correction_payload
from bibliocanon.model import ConflictLevel, EntityKind, FieldProvenance, Pid
from bibliocanon.venue import Venue
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Journal
from ..queries import cache_epoch
from ..schemas import (
    CorrectionChannel,
    VenueAgreementOut,
    VenueDiscrepancyGroupOut,
    VenueDiscrepancyIndex,
    VenueDiscrepancyOut,
    VenueDiscrepancyPageOut,
)
from .cache import SNAPSHOT_CACHE, SNAPSHOT_TTL, cache_build

_DISAGREEMENTS = text(
    "SELECT j.issn_l, j.title, j.openalex_id, entry"
    " FROM journals j CROSS JOIN LATERAL jsonb_array_elements(j.fused_provenance) entry"
    " WHERE entry->>'conflict' <> 'none'"
    " ORDER BY j.issn_l, entry->>'field'"
)

# One row per field and ordered pair of sources that both gave a value.
# shortcut: a pair's level is the field's stored conflict level, which is
# the pairwise level while two sources feed a field; with a third venue
# source, count the agreement in the fusion job with agreement() instead.
_PAIRS = text(
    "SELECT entry->>'field' AS field, a.key AS left_source, b.key AS right_source,"
    " entry->>'conflict' AS level, count(*) AS n"
    " FROM journals j CROSS JOIN LATERAL jsonb_array_elements(j.fused_provenance) entry"
    " CROSS JOIN LATERAL jsonb_each_text(entry->'values') a"
    " CROSS JOIN LATERAL jsonb_each_text(entry->'values') b"
    " WHERE entry->>'strategy' IN ('authority', 'any_true') AND a.key < b.key"
    " GROUP BY 1, 2, 3, 4"
)

_LEVELS = {"conflict": ConflictLevel.CONFLICT, "minor": ConflictLevel.MINOR}


def _channels(sources: list[str]) -> dict[str, CorrectionChannel]:
    return {
        source: CorrectionChannel(**CORRECTIONS[source].model_dump())
        for source in sources
        if source in CORRECTIONS
    }


async def _build(session: AsyncSession) -> VenueDiscrepancyIndex:
    rows = (await session.execute(_DISAGREEMENTS)).all()
    counts: dict[tuple[str, str, str], Counter[str]] = {}
    for field, left, right, level, n in (await session.execute(_PAIRS)).all():
        counts.setdefault((field, left, right), Counter())[level] += n
    return VenueDiscrepancyIndex(
        rows=[
            VenueDiscrepancyOut(
                issn_l=issn_l,
                title=title,
                openalex_id=openalex_id,
                field=entry["field"],
                level=entry["conflict"],
                chosen=entry["chosen"],
                values=entry["values"],
                dissent=entry["dissent"],
                fix_at=_channels(entry["dissent"]),
            )
            for issn_l, title, openalex_id, entry in rows
        ],
        agreement=[
            VenueAgreementOut(
                field=field,
                left=left,
                right=right,
                compared=sum(levels.values()),
                agreed=levels["none"],
                minor=levels["minor"],
                conflicted=levels["conflict"],
                rate=levels["none"] / total if (total := sum(levels.values())) else None,
            )
            for (field, left, right), levels in sorted(counts.items())
        ],
    )


async def _index(session: AsyncSession) -> VenueDiscrepancyIndex:
    epoch = await cache_epoch(session)
    return await cache_build(
        SNAPSHOT_CACHE,
        ("venue_discrepancies_v1", epoch),
        SNAPSHOT_TTL,
        lambda: _build(session),
    )


async def venue_discrepancies(
    session: AsyncSession,
    *,
    source: str | None = None,
    field: str | None = None,
    include_minor: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> VenueDiscrepancyPageOut:
    """The disagreements of the current fusion, optionally those where
    ``source`` dissents on ``field``; minor ones only on request. The
    groups count every disagreement at the selected levels per source."""
    index = await _index(session)
    levels = set(_LEVELS) if include_minor else {"conflict"}
    shown = [row for row in index.rows if row.level in levels]
    groups = Counter((s, row.field, row.level) for row in shown for s in row.dissent)
    selected = [
        row
        for row in shown
        if (source is None or source in row.dissent) and (field is None or row.field == field)
    ]
    return VenueDiscrepancyPageOut(
        total=len(selected),
        items=selected[offset : offset + limit],
        groups=[
            VenueDiscrepancyGroupOut(source=s, field=f, level=level, count=n)
            for (s, f, level), n in sorted(groups.items())
        ],
        agreement=index.agreement,
    )


async def correction_drafts(
    session: AsyncSession, issn_l: str, field: str
) -> dict[str, str] | None:
    """The text to send each dissenting source for one disagreement, in
    the shape its channel takes (bibliocanon correction_payload: an
    OpenAlex ticket draft, a plain paragraph elsewhere); None when the
    journal has no disagreement on ``field``."""
    row = (
        await session.execute(
            select(Journal.title, Journal.openalex_id, Journal.fused_provenance).where(
                Journal.issn_l == issn_l
            )
        )
    ).one_or_none()
    if row is None:
        return None
    entry = next(
        (
            FieldProvenance.model_validate(e)
            for e in row.fused_provenance or []
            if e.get("field") == field
        ),
        None,
    )
    if entry is None or entry.conflict not in _LEVELS.values():
        return None
    item = Discrepancy(
        kind=EntityKind.VENUE,
        canonical_id=f"urn:biblio:venue:issnl:{issn_l}",
        field=field,
        level=entry.conflict,
        chosen=entry.chosen,
        chosen_value=entry.values.get(entry.chosen[0]) if entry.chosen else None,
        values=entry.values,
        dissent=entry.dissent,
        fix_at={s: CORRECTIONS[s] for s in entry.dissent if s in CORRECTIONS},
    )
    venue = Venue(
        canonical_id=item.canonical_id,
        identifiers=[Pid(scheme="issnl", value=issn_l)]
        + ([Pid(scheme="openalex", value=row.openalex_id)] if row.openalex_id else []),
        name=row.title,
    )
    return correction_payload(item, venue)
