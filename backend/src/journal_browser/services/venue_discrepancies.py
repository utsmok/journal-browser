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

bibliocanon also reports the cross-field contradiction of a fused
``has_apc`` false beside a listed ``apc_prices`` entry (the rule of its
``_apc_cross_field``, new in 0.5.0). That rule spans two stored entries,
so the SQL synthesizes the same row (``APC_CROSS_FIELD``) the way the
library builds it from a fused entity; the agreement table still counts
only the stored fields, like bibliocanon's ``agreement()``.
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

APC_CROSS_FIELD = "has_apc.apc_prices"
"""The field name of the cross-field contradiction: fused ``has_apc``
false beside a listed ``apc_prices`` entry. bibliocanon names it
``APC_CROSS_FIELD`` (0.5.0), which the pinned 0.4.2 lacks."""

DISAGREEMENTS_SQL = text(
    "SELECT u.issn_l, u.title, u.openalex_id, u.entry FROM ("
    " SELECT j.issn_l, j.title, j.openalex_id, entry"
    " FROM journals j CROSS JOIN LATERAL jsonb_array_elements(j.fused_provenance) entry"
    " WHERE entry->>'conflict' <> 'none'"
    " UNION ALL"
    # The cross-field row: values merge like bibliocanon's setdefault,
    # the has_apc winner source (jsonb || keeps the right side's key),
    # and the price-listing sources outside it dissent.
    " SELECT j.issn_l, j.title, j.openalex_id, jsonb_build_object("
    "  'field', :apc_cross, 'conflict', 'conflict', 'chosen', h.entry->'chosen',"
    "  'values', coalesce(p.entry->'values', '{}'::jsonb) || (h.entry->'values'),"
    "  'dissent', coalesce((SELECT jsonb_agg(s) FROM jsonb_array_elements_text(p.entry->'chosen') s"
    "   WHERE s NOT IN (SELECT jsonb_array_elements_text(h.entry->'chosen'))), '[]'::jsonb))"
    " FROM journals j"
    " CROSS JOIN LATERAL (SELECT entry FROM jsonb_array_elements(j.fused_provenance) AS e(entry)"
    "  WHERE e.entry->>'field' = 'has_apc'"
    "   AND (e.entry->'values'->(e.entry->'chosen'->>0)) = 'false'::jsonb) h"
    " CROSS JOIN LATERAL (SELECT entry FROM jsonb_array_elements(j.fused_provenance) AS e(entry)"
    "  WHERE e.entry->>'field' = 'apc_prices' AND EXISTS ("
    "   SELECT 1 FROM jsonb_each(e.entry->'values') kv, jsonb_array_elements(kv.value) a"
    # A 0.0 price says "no APC" too, so only a positive price contradicts.
    "   WHERE (a->>'value')::numeric > 0)) p"
    ") u ORDER BY issn_l, entry->>'field'"
).bindparams(apc_cross=APC_CROSS_FIELD)

# One row per field and ordered pair of sources that both gave a value.
# shortcut: a pair's level is the field's stored conflict level, which is
# the pairwise level while two sources feed a field; with a third venue
# source, count the agreement in the fusion job with agreement() instead.
PAIRS_SQL = text(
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
    rows = (await session.execute(DISAGREEMENTS_SQL)).all()
    counts: dict[tuple[str, str, str], Counter[str]] = {}
    for field, left, right, level, n in (await session.execute(PAIRS_SQL)).all():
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
    if field == APC_CROSS_FIELD:
        # No stored entry carries this field: the listing synthesizes it
        # from the has_apc and apc_prices entries, so read that row.
        listed = next(
            (r for r in (await _index(session)).rows if r.issn_l == issn_l and r.field == field),
            None,
        )
        if listed is None:
            return None
        level, chosen, values, dissent = (
            _LEVELS[listed.level],
            listed.chosen,
            listed.values,
            listed.dissent,
        )
    else:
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
        level, chosen, values, dissent = (
            entry.conflict,
            entry.chosen,
            entry.values,
            entry.dissent,
        )
    item = Discrepancy(
        kind=EntityKind.VENUE,
        canonical_id=f"urn:biblio:venue:issnl:{issn_l}",
        field=field,
        level=level,
        chosen=chosen,
        chosen_value=values.get(chosen[0]) if chosen else None,
        values=values,
        dissent=dissent,
        fix_at={s: CORRECTIONS[s] for s in dissent if s in CORRECTIONS},
    )
    venue = Venue(
        canonical_id=item.canonical_id,
        identifiers=[Pid(scheme="issnl", value=issn_l)]
        + ([Pid(scheme="openalex", value=row.openalex_id)] if row.openalex_id else []),
        name=row.title,
    )
    return correction_payload(item, venue)
