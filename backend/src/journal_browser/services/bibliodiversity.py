"""Bibliodiversity indicators over stored journal and works columns.

Framing: Ithaka S+R, "Assessing collections for bibliodiversity"
(November 2026) — there is no single metric, so every indicator is
served as a plain share with its unknown bucket kept visible. The QSS
2025 OpenAlex coverage study (10.1162/qss.a.1) warns that language and
publisher-country metadata are thin outside gold and diamond OA, which
is exactly why the unknown buckets are served instead of dropped.

Per journal (`journal_indicators`): publication language, publisher
country, publisher type, business model, and Shannon/Simpson diversity
over the journal's topic shares. Per institution (`portfolio`): the same
dimensions work-weighted over the institution's Pure works of a recent
window, the population every other count in the browser uses. Everything
is computed from stored columns and payloads at request time; no schema,
no harvest job.
"""

import math
from datetime import date
from typing import Any

from sqlalchemy import Text, and_, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import (
    Institution,
    JiscPublication,
    Journal,
    JournalApcAggregate,
    JournalFlags,
    Publisher,
    SourceRecord,
    Work,
)
from ..queries import work_type_not_excluded
from ..topics import topic_shares
from .search.classify import oa_type_value

#: A publisher is "small" when fewer than this many journals in the
#: journals table share its canonical name (`publisher_canonical`, else
#: `publisher_name`). The cutoff separates the large commercial presses
#: and university-press houses (Taylor & Francis 3261, Wiley 2461, CUP
#: 716 on the 2026-12 store) from society and university publishers at
#: the long tail (196 names at >= 50, ~17k below). Served with every
#: response so the definition travels with the number.
SMALL_PUBLISHER_JOURNALS = 50

#: Rows kept in the served publisher type/country breakdowns before the
#: rest folds into an "other" row (the unknown bucket is always its own
#: row, never folded away).
TOP_ROWS = 10

#: Jisc Open Policy Finder publisher relationship (a publication's
#: publisher entries) -> indicator label. Journal-level and covering most
#: of the catalogue, so it comes first; ROR types are the fallback.
#: Imprint and co-publisher relationships name no kind of publisher.
JISC_TYPE_MAP: dict[str, str] = {
    "university_publisher": "university_press",
    "society_publisher": "society_nonprofit",
    "commercial_publisher": "commercial",
    "independent_journal": "independent",
    "governmental_publisher": "government",
}
#: harvest/jisc_opf.SOURCE (services never import harvest code).
JISC_SOURCE = "jisc_opf"

#: ROR organisation type -> indicator label (publishers.ror_types), the
#: fallback for journals without a Jisc record. ROR lists an
#: organisation's roles in no particular order, so when a record carries
#: several mapped types the first hit in this order wins: what an
#: organisation is comes before how it trades.
PUBLISHER_TYPE_MAP: dict[str, str] = {
    "education": "university_press",
    "company": "commercial",
    "nonprofit": "society_nonprofit",
    "facility": "society_nonprofit",
    "other": "society_nonprofit",
}
#: Precedence of the mapped labels when several apply.
PUBLISHER_TYPE_ORDER = ("university_press", "commercial", "society_nonprofit")

#: Diversity index vocabulary, kept next to the math that fills it.
#: shannon: natural-log entropy, exp(shannon) is the effective number of
#:   equally sized groups.
#: simpson: Gini-Simpson (1 - sum p^2), the probability that two works
#:   drawn at random land in different groups.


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


def diversity(shares: dict[str, float] | None) -> tuple[float | None, float | None]:
    """(Shannon nat, Gini-Simpson) over a label -> share mapping.

    (None, None) when there is nothing to divide: an empty portfolio or
    one without any shareable mass is unknown, not zero diversity."""
    if not shares:
        return None, None
    total = sum(shares.values())
    if total <= 0:
        return None, None
    probs = [v / total for v in shares.values() if v > 0]
    shannon = -sum(p * math.log(p) for p in probs)
    simpson = 1.0 - sum(p * p for p in probs)
    return shannon, simpson


def topic_diversity(topics: list[Any] | None) -> tuple[float | None, float | None, int]:
    """Shannon/Simpson over one journal's topic shares (`journals.topics`).

    Labels follow the house topic convention (topics.topic_mass): the
    subfield when OpenAlex serves one, else the topic name — coarser
    labels make the index comparable across journals. Journals without
    any topic work-count return (None, None, 0)."""
    shares = topic_shares(topics)
    shannon, simpson = diversity(shares)
    return shannon, simpson, len(shares or {})


def journal_indicators(
    journal: Journal, publisher: Publisher | None, oa_model: str, jisc_type: str | None = None
) -> dict[str, Any]:
    """The per-journal bibliodiversity block of the detail response.

    `publisher` is the canonical registry row when the journal has one;
    `jisc_type` is the journal's Jisc publisher-type label, preferred over
    the publisher's ROR types. Language prefers the modal work language
    (OpenAlex, or the Wikidata gap fill) and falls back to the journal's
    first DOAJ manuscript language; country prefers the publisher's ROR
    record and falls back to the journal's own OpenAlex country."""
    language = journal.language
    language_source = journal.language_source if language else None
    if language is None and journal.doaj_languages:
        language, language_source = journal.doaj_languages[0], "doaj"

    country_code = country_name = country_source = None
    if publisher is not None and publisher.ror_country_code:
        country_code, country_name, country_source = (
            publisher.ror_country_code,
            publisher.ror_country_name,
            "publisher",
        )
    elif journal.country_code:
        country_code, country_source = journal.country_code, "journal"

    shannon, simpson, n_subfields = topic_diversity(journal.topics)
    return {
        "language": language,
        "language_source": language_source,
        "publisher_country_code": country_code,
        "publisher_country_name": country_name,
        "publisher_country_source": country_source,
        "publisher_type": jisc_type or (publisher_type(publisher.ror_types) if publisher else None),
        "oa_model": oa_model,
        "topic_diversity": (
            {"shannon": shannon, "simpson": simpson, "subfields": n_subfields}
            if n_subfields
            else None
        ),
    }


# ── Institution portfolio ───────────────────────────────────────────────────


def _pub_name_expr():
    """The canonical grouping the publisher directory and small-publisher
    test share (journals.publisher_canonical, else publisher_name)."""
    return func.coalesce(Journal.publisher_canonical, Journal.publisher_name)


def _share_rows(works: dict[str, int], venue_works: int) -> list[dict[str, Any]]:
    """Work-weighted rows sorted by share, top `TOP_ROWS` + an "other"
    row. An "unknown" key the caller passed stays a row of its own."""
    if venue_works <= 0:
        return []
    ordered = sorted(works.items(), key=lambda kv: (-kv[1], kv[0]))
    rows = [
        {"value": value, "works": n, "share": n / venue_works} for value, n in ordered[:TOP_ROWS]
    ]
    rest = sum(n for _, n in ordered[TOP_ROWS:])
    if rest:
        rows.append({"value": "other", "works": rest, "share": rest / venue_works})
    return rows


async def portfolio(session: AsyncSession, institution: Institution, years: int) -> dict[str, Any]:
    """Work-weighted bibliodiversity over the institution's live Pure
    works of the last `years` complete years (this year is excluded
    until it is over). Served cached; see routers/bibliodiversity."""
    now = date.today().year
    win_to = now - 1
    if institution.data_window_end is not None:
        win_to = min(win_to, institution.data_window_end)
    win_from = max(now - years, institution.data_window_start)
    if win_from > win_to:
        win_from = win_to

    # One grouped query over the window; the venue set stays server-side
    # (passing it as a literal IN list could pass asyncpg's parameter cap).
    venue_group = (
        select(Work.journal_issn_l, func.count())
        .where(
            Work.institution_id == institution.id,
            Work.retired_at.is_(None),
            Work.year.between(win_from, win_to),
            work_type_not_excluded(Work.work_type),
        )
        .group_by(Work.journal_issn_l)
    )
    venue_counts: dict[str | None, int] = dict((await session.execute(venue_group)).all())
    works = sum(venue_counts.values())
    venues_sq = venue_group.subquery()
    venue_issn = select(venues_sq.c.journal_issn_l).scalar_subquery()

    # One row per venue journal: the columns every indicator reads, with
    # the per-institution flags (deal coverage, OpenAIRE diamond) and the
    # canonical publisher registry row when the journal has one.
    # Explicit columns, not the whole entity: the query must run against
    # a store whose journals table may predate other slices' columns.
    facts: dict[str, Any] = {}
    charged: set[str] = set()
    jisc_types: dict[str, str] = {}
    jcols = (
        Journal.issn_l,
        Journal.is_in_doaj,
        Journal.is_oa,
        Journal.apc_prices,
        Journal.latest_apc_euro,
        Journal.oa_status_observed,
        Journal.fused_oa_model,
        Journal.fused_has_apc,
        Journal.doaj_in_doaj,
        Journal.doaj_has_apc,
        Journal.language,
        Journal.country_code,
        Journal.topics,
        Journal.publisher_canonical,
        Journal.publisher_name,
    )
    if works:
        rows = (
            await session.execute(
                select(
                    *jcols,
                    Publisher.ror_types,
                    Publisher.ror_country_code,
                    Publisher.ror_country_name,
                    JournalFlags.deal_covered,
                    JournalFlags.openaire_diamond,
                )
                .outerjoin(Publisher, Publisher.id == Journal.publisher_id)
                .outerjoin(
                    JournalFlags,
                    (JournalFlags.institution_id == institution.id)
                    & (JournalFlags.issn_l == Journal.issn_l),
                )
                .where(Journal.issn_l.in_(venue_issn))
            )
        ).all()
        facts = {row.issn_l: row for row in rows}
        charged = set(
            (
                await session.execute(
                    select(JournalApcAggregate.issn_l).where(
                        JournalApcAggregate.issn_l.in_(venue_issn)
                    )
                )
            ).scalars()
        )
        jisc_types = await jisc_publisher_types(session, venue_issn)
        # Big names only: any known name outside this set is small.
        big_publishers = set(
            (
                await session.execute(
                    select(_pub_name_expr())
                    .where(_pub_name_expr().is_not(None))
                    .group_by(_pub_name_expr())
                    .having(func.count() >= SMALL_PUBLISHER_JOURNALS)
                )
            ).scalars()
        )

    diamond = non_english = unknown_language = small_publisher = no_publisher = 0
    pub_types: dict[str, int] = {}
    pub_countries: dict[str, int] = {}
    subfield_mass: dict[str, float] = {}

    for issn, n in venue_counts.items():
        if issn is None:
            continue
        row = facts.get(issn)
        if row is None:
            # Matched ISSN-L outside the normalized journal store.
            no_publisher += n
            continue
        j = row
        oa = oa_type_value(
            j.is_in_doaj,
            j.is_oa,
            issn in charged or j.latest_apc_euro is not None,
            bool(j.apc_prices),
            bool(row.deal_covered),
            j.oa_status_observed,
            doaj_in_doaj=j.doaj_in_doaj,
            doaj_has_apc=j.doaj_has_apc,
            openaire_diamond=bool(row.openaire_diamond),
            fused_oa_model=j.fused_oa_model,
            fused_has_apc=j.fused_has_apc,
        )
        if oa == "diamond":
            diamond += n
        if j.language is not None and j.language != "en":
            non_english += n
        elif j.language is None:
            unknown_language += n
        pub_name = j.publisher_canonical or j.publisher_name
        if pub_name is None:
            no_publisher += n
        else:
            if pub_name not in big_publishers:
                small_publisher += n
        type_label = jisc_types.get(issn) or publisher_type(row.ror_types) or "unknown"
        pub_types[type_label] = pub_types.get(type_label, 0) + n
        country = row.ror_country_code or j.country_code or "unknown"
        pub_countries[country] = pub_countries.get(country, 0) + n
        # The works-weighted topic spread (topics.topic_mass semantics):
        # each work lands in its journal's subfields in proportion to the
        # journal's own topic counts.
        shares = topic_shares(j.topics)
        if shares:
            for label, share in shares.items():
                subfield_mass[label] = subfield_mass.get(label, 0.0) + n * share

    venue_works = works - venue_counts.get(None, 0) - no_publisher
    shannon, simpson = diversity(subfield_mass)
    return {
        "window_start": win_from,
        "window_end": win_to,
        "works": works,
        "venue_works": venue_works,
        "small_publisher_journals": SMALL_PUBLISHER_JOURNALS,
        "diamond_share": diamond / venue_works if venue_works else 0.0,
        "non_english_share": non_english / venue_works if venue_works else 0.0,
        "unknown_language_share": unknown_language / venue_works if venue_works else 0.0,
        "small_publisher_share": small_publisher / venue_works if venue_works else 0.0,
        "publisher_types": _share_rows(pub_types, venue_works),
        "publisher_countries": _share_rows(pub_countries, venue_works),
        "subject_diversity": (
            {"shannon": shannon, "simpson": simpson, "subfields": len(subfield_mass)}
            if subfield_mass
            else None
        ),
    }
