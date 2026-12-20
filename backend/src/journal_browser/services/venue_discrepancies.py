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
from collections.abc import Iterable
from typing import Any

from bibliocanon.discrepancies import (
    APC_CROSS_FIELD,
    CORRECTIONS,
    Discrepancy,
    correction_payload,
)
from bibliocanon.discrepancies import agreement as bc_agreement
from bibliocanon.model import ConflictLevel, EntityKind, FieldProvenance, Pid
from bibliocanon.venue import Venue
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..homepage_links import LinkState, link_state, site_of
from ..models import HomepageCheck, Journal
from ..queries import cache_epoch
from ..schemas import (
    CorrectionChannel,
    HomepageLinkOut,
    VenueAgreementOut,
    VenueDiscrepancyGroupOut,
    VenueDiscrepancyIndex,
    VenueDiscrepancyOut,
    VenueDiscrepancyPageOut,
)
from .cache import SNAPSHOT_CACHE, SNAPSHOT_TTL, cache_build

DISAGREEMENTS_SQL = text(
    "SELECT u.issn_l, u.title, u.openalex_id, u.entry FROM ("
    " SELECT j.issn_l, j.title, j.openalex_id, entry"
    " FROM journals j CROSS JOIN LATERAL jsonb_array_elements(j.fused_provenance) entry"
    " WHERE entry->>'conflict' <> 'none'"
    "  OR coalesce(entry->'rejected', '{}'::jsonb) <> '{}'::jsonb"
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

# Pairwise agreement across 2, 3, or more sources per field is computed
# via bibliocanon.discrepancies.agreement() over reconstructed Venue
# entities in _build(), so each ordered source pair gets its true comparator
# outcome instead of the field's aggregate conflict level (JB-12).
PROVENANCE_ROWS_SQL = text(
    "SELECT issn_l, fused_provenance FROM journals WHERE fused_provenance IS NOT NULL"
)

_LEVELS = {"conflict": ConflictLevel.CONFLICT, "minor": ConflictLevel.MINOR}


def listed_entry(entry: dict[str, Any]) -> dict[str, Any]:
    """One stored provenance entry as the listing shows it, the way
    bibliocanon lists discrepancies: a value that fails the field's check
    is wrong whatever the other sources say, so it dissents at conflict
    level, beside the reason."""
    rejected = entry.get("rejected") or {}
    return {
        "level": "conflict" if rejected else entry["conflict"],
        "values": {**entry["values"], **{s: r["value"] for s, r in rejected.items()}},
        "dissent": [*entry["dissent"], *rejected],
        "rejected": {s: r["reason"] for s, r in rejected.items()},
    }


def correction_channels(sources: list[str]) -> dict[str, CorrectionChannel]:
    return {
        source: CorrectionChannel(**CORRECTIONS[source].model_dump())
        for source in sources
        if source in CORRECTIONS
    }


async def agreement_rows(session: AsyncSession) -> list[VenueAgreementOut]:
    """Compute pairwise agreement across 2, 3, or more sources per field via
    bibliocanon.discrepancies.agreement() over reconstructed Venue entities."""
    venues: list[Venue] = []
    for issn_l, prov_entries in (await session.execute(PROVENANCE_ROWS_SQL)).all():
        if not isinstance(prov_entries, list):
            continue
        provenance: dict[str, FieldProvenance] = {}
        for entry in prov_entries:
            if not isinstance(entry, dict) or not entry.get("field"):
                continue
            try:
                provenance[entry["field"]] = FieldProvenance.model_validate(entry)
            except Exception:
                continue
        if provenance:
            venues.append(
                Venue(
                    canonical_id=f"urn:biblio:venue:issnl:{issn_l}",
                    identifiers=[Pid(scheme="issnl", value=issn_l)],
                    provenance=provenance,
                )
            )
    return [
        VenueAgreementOut(
            field=row.field,
            left=row.left,
            right=row.right,
            compared=row.compared,
            agreed=row.agreed,
            minor=row.minor,
            conflicted=row.conflicted,
            rate=row.agreed / row.compared if row.compared else None,
        )
        for row in bc_agreement(venues)
    ]


async def _build(session: AsyncSession) -> VenueDiscrepancyIndex:
    rows = (await session.execute(DISAGREEMENTS_SQL)).all()
    agreement = await agreement_rows(session)
    return VenueDiscrepancyIndex(
        rows=[
            VenueDiscrepancyOut(
                issn_l=issn_l,
                title=title,
                openalex_id=openalex_id,
                field=entry["field"],
                chosen=entry["chosen"],
                fix_at=correction_channels(listed["dissent"]),
                **listed,
            )
            for issn_l, title, openalex_id, entry in rows
            for listed in [listed_entry(entry)]
        ],
        agreement=agreement,
    )


async def _index(session: AsyncSession) -> VenueDiscrepancyIndex:
    epoch = await cache_epoch(session)
    return await cache_build(
        SNAPSHOT_CACHE,
        ("venue_discrepancies_v2", epoch),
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


async def homepage_links(session: AsyncSession, urls: Iterable[str]) -> dict[str, HomepageLinkOut]:
    """The homepages among ``urls`` whose last link check found them dead
    or moved (harvest/homepage_links.py), keyed on the URL."""
    wanted = set(urls)
    if not wanted:
        return {}
    rows = (
        await session.execute(select(HomepageCheck).where(HomepageCheck.url.in_(wanted)))
    ).scalars()
    links: dict[str, HomepageLinkOut] = {}
    for row in rows:
        state = link_state(row.url, row.status, row.final_url, row.error)
        if state is None:
            continue
        links[row.url] = HomepageLinkOut(
            state=state.value,
            status=row.status if state is LinkState.DEAD else None,
            moved_to=site_of(row.final_url) if state is LinkState.MOVED and row.final_url else None,
            checked_at=row.checked_at,
        )
    return links


def link_sentence(url: str, link: HomepageLinkOut) -> str:
    """The link check as one sentence of evidence for a correction report."""
    day = link.checked_at.date().isoformat()
    if link.state == "moved":
        return f"On {day}, {url} redirected to another site, {link.moved_to}."
    if link.status is not None:
        return f"On {day}, {url} answered HTTP {link.status}."
    return f"On {day}, the host of {url} did not answer."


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
        level, chosen, values, dissent, rejected = (
            _LEVELS[listed.level],
            listed.chosen,
            listed.values,
            listed.dissent,
            {},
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
        if entry is None or (entry.conflict not in _LEVELS.values() and not entry.rejected):
            return None
        level, chosen, values, dissent = (
            ConflictLevel.CONFLICT if entry.rejected else entry.conflict,
            entry.chosen,
            {**entry.values, **{s: r.value for s, r in entry.rejected.items()}},
            [*entry.dissent, *entry.rejected],
        )
        rejected = {s: r.reason for s, r in entry.rejected.items()}
    item = Discrepancy(
        kind=EntityKind.VENUE,
        canonical_id=f"urn:biblio:venue:issnl:{issn_l}",
        field=field,
        level=level,
        chosen=chosen,
        chosen_value=values.get(chosen[0]) if chosen else None,
        values=values,
        dissent=dissent,
        rejected=rejected,
        fix_at={s: CORRECTIONS[s] for s in dissent if s in CORRECTIONS},
    )
    venue = Venue(
        canonical_id=item.canonical_id,
        identifiers=[Pid(scheme="issnl", value=issn_l)]
        + ([Pid(scheme="openalex", value=row.openalex_id)] if row.openalex_id else []),
        name=row.title,
    )
    drafts = correction_payload(item, venue)
    if field == "homepage":
        links = await homepage_links(session, (values[s] for s in drafts if s in values))
        for source, draft in drafts.items():
            link = links.get(values.get(source))
            if link is not None:
                drafts[source] = f"{draft}\n\n{link_sentence(values[source], link)}"
    return drafts
