"""/deals/read: one institution's read deals with rules and cited stats.

The list covers exactly the requesting institution's read deals. Rule
labels resolve display names where cheap: ISSN rules through the
journals table, source rules through journals or the cited works'
source names, publisher rules through the OpenAlex publisher cache.
The per-deal stats come from `cited_reference_rollup` (grouped by
read_deal_id, clean references only) over the last three complete
citing years, so the query stays cheap; the rollup is rebuilt by the
same projection that stamps the facts.
"""

from datetime import date
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import (
    CitedReferenceRollup,
    CitedWork,
    Deal,
    Institution,
    Journal,
    OpenalexPublisher,
    Publisher,
    ReadDeal,
    ReadDealRule,
)
from ..queries import cache_epoch
from ..schemas import ReadDealOut, ReadDealRuleOut
from .cache import SWR_CACHE, swr_fetch, swr_put, swr_schedule

#: Complete citing years the stats window covers.
STATS_YEARS = 3


def _stat_years(today: date) -> tuple[int, int]:
    """(lo, hi) citing-year bounds of the last three complete years."""
    hi = today.year - 1
    return hi - STATS_YEARS + 1, hi


async def _rule_label(
    session: AsyncSession, rule: ReadDealRule, deal_publisher: str | None
) -> str | None:
    """Display name of the rule's matched thing, or None."""
    if rule.rule_type == "issn" and rule.value:
        return await session.scalar(select(Journal.title).where(Journal.issn_l == rule.value))
    if rule.rule_type == "source" and rule.value:
        title = await session.scalar(select(Journal.title).where(Journal.openalex_id == rule.value))
        if title:
            return title
        return await session.scalar(
            select(CitedWork.source_name).where(CitedWork.source_id == rule.value).limit(1)
        )
    if rule.rule_type == "publisher" and rule.value:
        return await session.scalar(
            select(OpenalexPublisher.display_name).where(
                OpenalexPublisher.openalex_id == rule.value
            )
        )
    if rule.rule_type == "deal_journals":
        return f"Journals of the {deal_publisher or 'linked'} deal"
    return None


async def _stats_by_deal(
    session: AsyncSession, institution: Institution, read_deal_ids: list[int]
) -> dict[int, tuple[int, int]]:
    """(references_read, closed_read) per read deal, over the last three
    complete citing years, clean references only, from the rollup."""
    if not read_deal_ids:
        return {}
    lo, hi = _stat_years(date.today())
    rows = await session.execute(
        select(
            CitedReferenceRollup.read_deal_id,
            func.sum(CitedReferenceRollup.ref_count).filter(
                CitedReferenceRollup.is_retracted.is_(False),
                CitedReferenceRollup.is_paratext.is_(False),
            ),
            func.sum(CitedReferenceRollup.ref_count).filter(
                CitedReferenceRollup.is_retracted.is_(False),
                CitedReferenceRollup.is_paratext.is_(False),
                CitedReferenceRollup.oa_status == "closed",
            ),
        )
        .where(
            CitedReferenceRollup.institution_id == institution.id,
            CitedReferenceRollup.citing_year >= lo,
            CitedReferenceRollup.citing_year <= hi,
            CitedReferenceRollup.read_deal_id.in_(read_deal_ids),
        )
        .group_by(CitedReferenceRollup.read_deal_id)
    )
    return {int(row[0]): (int(row[1] or 0), int(row[2] or 0)) for row in rows if row[0] is not None}


async def _build_read_deals(session: AsyncSession, institution: Institution) -> list[ReadDealOut]:
    deals = (
        await session.scalars(
            select(ReadDeal)
            .where(ReadDeal.institution_id == institution.id)
            .order_by(ReadDeal.name, ReadDeal.id)
        )
    ).all()
    if not deals:
        return []
    rules = (
        await session.scalars(
            select(ReadDealRule)
            .where(ReadDealRule.read_deal_id.in_([d.id for d in deals]))
            .order_by(ReadDealRule.read_deal_id, ReadDealRule.id)
        )
    ).all()
    deal_ids = {d.deal_id for d in deals if d.deal_id is not None}
    linked_publishers: dict[int, str | None] = {}
    if deal_ids:
        rows = await session.execute(
            select(Deal.id, Publisher.name)
            .outerjoin(Publisher, Publisher.id == Deal.publisher_id)
            .where(Deal.id.in_(deal_ids))
        )
        linked_publishers = {row[0]: row[1] for row in rows}
    rules_by_deal: dict[int, list[ReadDealRule]] = {}
    for rule in rules:
        rules_by_deal.setdefault(rule.read_deal_id, []).append(rule)
    stats = await _stats_by_deal(session, institution, [d.id for d in deals])

    out: list[ReadDealOut] = []
    for deal in deals:
        deal_publisher = linked_publishers.get(deal.deal_id)
        rule_rows = [
            ReadDealRuleOut(
                rule_type=rule.rule_type,
                value=rule.value,
                label=await _rule_label(session, rule, deal_publisher),
                source_types=rule.source_types,
                from_year=rule.from_year,
                to_year=rule.to_year,
                note=rule.note,
            )
            for rule in rules_by_deal.get(deal.id, [])
        ]
        references_read, closed_read = stats.get(deal.id, (0, 0))
        out.append(
            ReadDealOut(
                id=deal.id,
                key=deal.key,
                name=deal.name,
                publisher_name=deal.publisher_name,
                platform_url=deal.platform_url,
                kind=deal.kind,
                deal_id=deal.deal_id,
                deal_publisher_name=deal_publisher,
                start_year=deal.start_year,
                end_year=deal.end_year,
                evidence=deal.evidence,
                evidence_note=deal.evidence_note,
                summary=deal.summary,
                rules=rule_rows,
                references_read=references_read,
                closed_read=closed_read,
            )
        )
    return out


def _read_deals_factory(iid: int) -> Any:
    async def _factory():
        from sqlalchemy.ext.asyncio import async_sessionmaker

        from ..db import get_engine

        async with async_sessionmaker(get_engine(), expire_on_commit=False)() as session:
            inst = (await session.scalars(select(Institution).where(Institution.id == iid))).one()
            # swr_schedule expects (epoch, bundle); read the epoch first so
            # a harvest bump during the build leaves the entry stale.
            epoch = await cache_epoch(session)
            return epoch, await _build_read_deals(session, inst)

    return _factory


async def read_deals_list(session: AsyncSession, institution: Institution) -> list[ReadDealOut]:
    """The institution's read deals, SWR-cached per cache epoch like the
    publishing register (services/deals.py)."""
    swr_key = ("read_deals_list", institution.id)
    epoch = await cache_epoch(session)
    fresh, built = await swr_fetch(SWR_CACHE, swr_key, epoch)
    if fresh:
        return built
    if built is not None:
        swr_schedule(SWR_CACHE, swr_key, _read_deals_factory(institution.id))
        return built
    epoch, built = await cache_epoch(session), await _build_read_deals(session, institution)
    swr_put(SWR_CACHE, swr_key, epoch, built)
    return built
