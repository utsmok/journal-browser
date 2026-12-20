"""Homepage link checks: link states, the fusion order they set, the
check job's guards, and the public page's link notes."""

import asyncio
from datetime import UTC, datetime

import httpx
import pytest
from sqlalchemy import select

from conftest import journal_factory, requires_db
from journal_browser.harvest import homepage_links
from journal_browser.harvest.homepage_links import check_homepages
from journal_browser.harvest.venue_fusion import fuse_journal
from journal_browser.homepage_links import LinkState, link_state, link_states
from journal_browser.models import HomepageCheck, Journal
from journal_browser.source_payloads import issn_record, wikidata_record

NOW = datetime(2026, 12, 20, tzinfo=UTC)
OLD = "http://www.elsevier.com/locate/x"
NEW = "https://www.sciencedirect.com/journal/x"


def test_link_state_reads_dead_moved_and_unknown():
    assert link_state(OLD, None, None, "connect") is LinkState.DEAD
    assert link_state(OLD, 404, OLD, None) is LinkState.DEAD
    assert link_state(OLD, 200, NEW, None) is LinkState.MOVED
    # A bot block, a timeout, and a country variant of one site say nothing.
    assert link_state(OLD, 403, OLD, None) is None
    assert link_state(OLD, None, None, "ReadTimeout") is None
    assert link_state("http://books.google.com/b", 200, "https://books.google.nl/b", None) is None


def _records():
    issn = issn_record(
        {
            "id": "https://portal.issn.org/resource/ISSN/1234-5679",
            "identifier": "1234-5679",
            "name": ["Journal of Links"],
            "url": [OLD],
            "isPartOf": [
                {
                    "id": "http://issn.org/resource/ISSN-L/1234-5679",
                    "identifiedBy": {
                        "#ISSN-L": {
                            "type": "bf:IssnL",
                            "value": "1234-5679",
                            "status": "idStatus:Valid",
                        }
                    },
                }
            ],
        },
        NOW,
    )
    wikidata = wikidata_record(
        {
            "item": {"type": "uri", "value": "http://www.wikidata.org/entity/Q12345"},
            "itemLabel": {"type": "literal", "value": "Journal of Links"},
            "issn": {"type": "literal", "value": "1234-5679"},
            "issnl": {"type": "literal", "value": "1234-5679"},
            "homepage": {"type": "uri", "value": NEW},
        },
        NOW,
    )
    return issn, wikidata


def test_a_moved_authority_homepage_yields_to_a_working_one():
    issn, wikidata = _records()
    kept = fuse_journal("1234-5679", None, None, None, wikidata, issn)
    assert kept is not None
    assert kept.provenance["homepage"].chosen == ["issn"]

    venue = fuse_journal(
        "1234-5679", None, None, None, wikidata, issn, links={OLD: LinkState.MOVED}
    )
    assert venue is not None
    homepage = venue.provenance["homepage"]
    assert venue.homepage == NEW
    assert homepage.chosen == ["wikidata"]
    assert homepage.dissent == ["issn"]


def _check(url: str, **kw) -> dict:
    return {"url": url, "status": None, "final_url": None, "error": None, "checked_at": NOW} | kw


async def _seed_disputed(db, issn_l: str, values: dict[str, str]) -> None:
    db.add(
        journal_factory(
            issn_l,
            fused_at=NOW,
            fused_provenance=[
                {
                    "field": "homepage",
                    "strategy": "authority",
                    "chosen": ["issn"],
                    "values": values,
                    "dissent": [s for s in values if s != "issn"],
                    "conflict": "conflict",
                    "pinned": False,
                }
            ],
        )
    )
    await db.commit()


@requires_db
async def test_check_requeues_journals_whose_link_state_changed(db, monkeypatch):
    await _seed_disputed(db, "1234-5679", {"issn": OLD, "wikidata": NEW})

    async def fake(urls):
        return [
            _check(OLD, status=200, final_url=NEW) if u == OLD else _check(u, status=200)
            for u in urls
        ]

    monkeypatch.setattr(homepage_links, "_check_all", fake)
    stats = await check_homepages(db)
    await db.commit()
    assert stats["checked"] == 2 and stats["moved"] == 1 and stats["journals_requeued"] == 1
    assert await db.scalar(select(Journal.fused_at).where(Journal.issn_l == "1234-5679")) is None
    stored = await db.get(HomepageCheck, OLD)
    assert stored is not None and stored.final_url == NEW
    # verify_discrepancies reads the states through a Core connection.
    conn = await db.connection()
    assert await conn.run_sync(link_states, _records()) == {OLD: LinkState.MOVED}


@requires_db
async def test_check_writes_nothing_when_most_hosts_do_not_answer(db, monkeypatch):
    await _seed_disputed(db, "1234-5679", {"issn": OLD, "wikidata": NEW})

    async def offline(urls):
        return [_check(u, error="connect") for u in urls]

    monkeypatch.setattr(homepage_links, "_check_all", offline)
    with pytest.raises(RuntimeError, match="failed to connect"):
        await check_homepages(db)
    await db.rollback()
    assert await db.get(HomepageCheck, OLD) is None
    assert await db.scalar(select(Journal.fused_at).where(Journal.issn_l == "1234-5679")) == NOW


async def test_a_malformed_redirect_is_an_error_not_a_crash():
    def answer(_request):
        return httpx.Response(302, headers={"Location": "http:foo"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(answer), follow_redirects=True) as c:
        row = await homepage_links._check(
            c, "http://example.org/", asyncio.Semaphore(1), asyncio.Semaphore(1)
        )
    assert row["error"] == "InvalidURL"
    assert link_state(row["url"], row["status"], row["final_url"], row["error"]) is None
