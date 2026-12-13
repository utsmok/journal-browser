"""Publisher-type labels shared by services and harvest.

A journal's publisher-type indicator (services/bibliodiversity.py)
resolves from three sources in precedence order: the journal's Jisc Open
Policy Finder record, the host-organisation typing that
harvest/journal_host_types.py stores on the journal, and the canonical
publisher row's ROR types. The maps and resolvers live here so both
sides read one definition (the importlinter contract forbids harvest and
services from importing each other; this module imports neither).
"""

from typing import Any

from sqlalchemy import Text, and_, cast, select
from sqlalchemy.ext.asyncio import AsyncSession

from .models import JiscPublication, SourceRecord

#: harvest/jisc_opf.SOURCE (services never import harvest code).
JISC_SOURCE = "jisc_opf"

#: Jisc Open Policy Finder publisher relationship (a publication's
#: publisher entries) -> indicator label. Journal-level and covering most
#: of the catalogue, so it comes first; the host typing and ROR types are
#: the fallbacks. Imprint and co-publisher relationships name no kind of
#: publisher.
JISC_TYPE_MAP: dict[str, str] = {
    "university_publisher": "university_press",
    "society_publisher": "society_nonprofit",
    "commercial_publisher": "commercial",
    "independent_journal": "independent",
    "governmental_publisher": "government",
}

#: ROR organisation type -> indicator label (publishers.ror_types, and
#: journals.host_ror_types). ROR lists an organisation's roles in no
#: particular order, so when a record carries several mapped types the
#: first hit in this order wins: what an organisation is comes before how
#: it trades.
PUBLISHER_TYPE_MAP: dict[str, str] = {
    "education": "university_press",
    "company": "commercial",
    "nonprofit": "society_nonprofit",
    "facility": "society_nonprofit",
    "other": "society_nonprofit",
}
#: Precedence of the mapped labels when several apply.
PUBLISHER_TYPE_ORDER = ("university_press", "commercial", "society_nonprofit")

#: Wikidata-derived host class (journals.host_wikidata_class) ->
#: indicator label. Classes outside this dict never override the ROR
#: reading: a Wikidata "publisher" (publishing house / business) must not
#: turn an education-typed ROR record away from university_press (MIT
#: Press), and thin P31 values ("organization") say too little to
#: override anything.
WIKIDATA_CLASS_LABEL: dict[str, str] = {
    "learned_society": "society_nonprofit",
    "scholarly_society": "society_nonprofit",
    "professional_association": "society_nonprofit",
    "university_press": "university_press",
}


def publisher_type(ror_types: list[Any] | None) -> str | None:
    """Indicator label for a publisher's ROR types; None stays unknown.

    government/healthcare/archive/funder records map to None: the report's
    categories (university press, society, commercial) do not cover them,
    and an unmapped type must not silently become "society"."""
    mapped = {
        PUBLISHER_TYPE_MAP[str(t).strip().lower()]
        for t in (ror_types or [])
        if str(t).strip().lower() in PUBLISHER_TYPE_MAP
    }
    for label in PUBLISHER_TYPE_ORDER:
        if label in mapped:
            return label
    return None


def host_publisher_type(ror_types: list[Any] | None, wikidata_class: str | None) -> str | None:
    """Indicator label for a journal's stored host typing.

    A Wikidata society class or university press wins over the ROR types
    (ROR types the IEEE's duplicate record education, which would label
    the world's largest society publisher a university press); everything
    else reads the host's ROR types like a publisher row would."""
    label = WIKIDATA_CLASS_LABEL.get(wikidata_class or "")
    if label:
        return label
    return publisher_type(ror_types)


async def jisc_publisher_types(session: AsyncSession, issns: Any) -> dict[str, str]:
    """issn_l -> publisher-type label from the stored Jisc publication
    payloads: the first publisher entry whose relationship maps, newest
    payload first. `issns` is a list or a select of issn_l values."""
    rows = await session.execute(
        select(JiscPublication.issn_l, SourceRecord.payload["publishers"])
        .join(
            SourceRecord,
            and_(
                SourceRecord.source == JISC_SOURCE,
                SourceRecord.entity_type == "publication",
                SourceRecord.source_pk == cast(JiscPublication.id, Text),
            ),
        )
        .where(JiscPublication.issn_l.in_(issns))
        .order_by(JiscPublication.issn_l, JiscPublication.id, SourceRecord.harvested_at.desc())
    )
    types: dict[str, str] = {}
    for issn, publishers in rows:
        if issn is None or issn in types:
            continue
        for entry in publishers or []:
            label = JISC_TYPE_MAP.get((entry or {}).get("relationship_type"))
            if label:
                types[issn] = label
                break
    return types
