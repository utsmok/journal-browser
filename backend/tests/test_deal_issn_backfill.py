"""The ISSN-L backfill of deal journals keeps the curation flag and its
reason consistent with the row check constraint."""

from sqlalchemy import select

from conftest import requires_db
from journal_browser.harvest import issn_backfill
from journal_browser.harvest.issn_backfill import backfill_deal_issn_l
from journal_browser.models import Deal, DealJournal, Publisher


async def _deal_with_flagged_row(db, issn):
    publisher = Publisher(name="Flagged Press", openaccess_nl_slug=None)
    db.add(publisher)
    await db.flush()
    deal = Deal(
        publisher_id=publisher.id,
        status="current",
        corresponding_authors_only=False,
        provenance=[],
    )
    db.add(deal)
    await db.flush()
    # Left behind by an earlier run whose ISSN-L lookup failed.
    db.add(
        DealJournal(
            deal_id=deal.id,
            issn=issn,
            source="jct",
            needs_curation=True,
            needs_curation_reason="issn could not be resolved to ISSN-L",
        )
    )
    await db.commit()
    return deal


@requires_db
async def test_backfill_clears_the_reason_of_a_resolved_row(db, monkeypatch):
    """A row that an earlier run flagged keeps that run's reason. Once the
    ISSN-L resolves, the flag and the reason must both be cleared, or the
    flush violates ck_deal_journals_curation_reason."""
    deal = await _deal_with_flagged_row(db, "1234-5678")

    async def _lookup(session, issn):
        return "1234-5678"

    monkeypatch.setattr(issn_backfill, "lookup_issn_l", _lookup)
    stats = await backfill_deal_issn_l(db)
    await db.commit()

    row = (await db.execute(select(DealJournal).where(DealJournal.deal_id == deal.id))).scalar_one()
    assert row.issn_l == "1234-5678"
    assert row.needs_curation is False and row.needs_curation_reason is None
    assert stats["resolved"] == 1 and stats["unresolved"] == 0
