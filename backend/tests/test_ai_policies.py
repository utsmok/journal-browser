"""AI-policy probe job: host derivation from journals, publisher
stamping, 7-day idempotence, upsert and stale-row clearing, and the
journal-detail serve-time host fallback (routers are exercised through
detail_enrichment.ai_policy_for_journal)."""

from pathlib import Path

from conftest import journal_factory, requires_db
from journal_browser.harvest.ai_policies import probe_ai_policies
from journal_browser.models import AiPolicy, Publisher
from websources.aipolicy import HostProbe

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "websources" / "aipolicy"


def _probe(host, robots=None, tdm=None, error=None):
    probe = HostProbe(host=host, error=error)
    probe.robots_bots = {"gptbot": None, "ccbot": None, "google-extended": None, "claudebot": None}
    if robots:
        probe.robots_bots.update(robots)
    if tdm:
        probe.tdm_reservation, probe.tdm_policy_url, probe.tdm_source = tdm
    probe.http_statuses = {"robots_txt": 200, "tdmrep_json": None, "ai_txt": 404, "homepage": 200}
    return probe


def _patch_probes(monkeypatch, results):
    from journal_browser.harvest import ai_policies as module

    async def fake_probe(host, fetch):
        return results[host]

    monkeypatch.setattr(module, "probe_host", fake_probe)


@requires_db
async def test_probe_ai_policies_stamps_publishers_and_upserts(db, monkeypatch):
    db.add(Publisher(name="Wiley"))
    db.add(Publisher(name="Solo Press"))
    await db.flush()
    db.add(
        journal_factory(
            "1111-1111",
            publisher_id=1,
            publisher_canonical="Wiley",
            homepage_url="https://onlinelibrary.wiley.com/journal/a",
        )
    )
    db.add(
        journal_factory(
            "2222-2222",
            publisher_id=1,
            publisher_canonical="Wiley",
            doaj_homepage_url="https://www.wiley.com/b",
        )
    )
    db.add(journal_factory("3333-3333", homepage_url="https://solo.example.org"))
    await db.commit()

    _patch_probes(
        monkeypatch,
        {
            "wiley.com": _probe("wiley.com", robots={"gptbot": "disallow"}),
            "example.org": _probe("example.org", tdm=("reserved", "https://example.org/p", "json")),
        },
    )
    stats = await probe_ai_policies(db, host_delay=0)
    assert stats["hosts_due"] == 2
    assert stats["rows_written"] == 2
    assert stats["publishers_stamped"] == 1  # Solo Press has no homepage rows

    wiley = await db.get(AiPolicy, "wiley.com")
    assert wiley.gptbot == "disallow"
    assert wiley.star is None
    solo = await db.get(AiPolicy, "example.org")
    assert solo.tdm_reservation == "reserved"
    stamped = await db.get(Publisher, 1)
    assert stamped.platform_host == "wiley.com"


@requires_db
async def test_probe_ai_policies_is_weekly_idempotent(db, monkeypatch):
    db.add(journal_factory("1111-1111", homepage_url="https://wiley.com/a"))
    await db.commit()
    calls = []

    async def counting_probe(host, fetch):
        calls.append(host)
        return _probe(host, robots={"ccbot": "allow"})

    from journal_browser.harvest import ai_policies as module

    monkeypatch.setattr(module, "probe_host", counting_probe)
    await probe_ai_policies(db, host_delay=0)
    assert len(calls) == 1
    await db.commit()

    calls.clear()
    stats = await probe_ai_policies(db, host_delay=0)
    assert calls == []  # probed seconds ago: within the 7-day window
    assert stats["hosts_due"] == 0

    # max_age_days=0 forces the reprobe, and a vanished answer clears the fact
    # columns while keeping fetched_at stamped for the weekly TTL window.
    async def empty_probe(host, fetch):
        return _probe(host)  # nothing answered at all

    monkeypatch.setattr(module, "probe_host", empty_probe)
    stats = await probe_ai_policies(db, host_delay=0, max_age_days=0)
    assert stats["rows_cleared"] == 1
    assert stats["rows_written"] == 0
    await db.commit()
    cleared_row = await db.get(AiPolicy, "wiley.com")
    assert cleared_row is not None
    assert cleared_row.gptbot is None
    assert cleared_row.fetched_at is not None

    # A normal rerun must respect the TTL of the empty probe and skip re-probing.
    from journal_browser.services.detail_enrichment import ai_policy_for_host

    assert await ai_policy_for_host(db, "wiley.com") is None
    calls.clear()
    stats = await probe_ai_policies(db, host_delay=0)
    assert calls == []
    assert stats["hosts_due"] == 0


def _failed_probe(host, error, robots_status=None):
    """A probe whose robots.txt could not be read, as probe_host returns it."""
    probe = _probe(host, error=error)
    probe.http_statuses["robots_txt"] = robots_status
    return probe


@requires_db
async def test_failed_probe_keeps_stored_verdicts_and_stays_due(db, monkeypatch):
    """A probe that could not read the host leaves the stored verdicts and
    their stamp alone and records its error, so the next run asks again
    instead of waiting 28 days (367 rows read "no policy", 2026-12-21)."""
    from datetime import UTC, datetime, timedelta

    from journal_browser.harvest import ai_policies as module

    first_run = datetime(2026, 12, 27, tzinfo=UTC)
    verdict_read_at = first_run - timedelta(days=30)

    class Clock(datetime):
        now_at = first_run

        @classmethod
        def now(cls, tz=None):
            return cls.now_at

    monkeypatch.setattr(module, "datetime", Clock)
    db.add(journal_factory("1111-1111", homepage_url="https://blocked.example"))
    db.add(journal_factory("2222-2222", homepage_url="https://timedout.example"))
    db.add(AiPolicy(host="blocked.example", gptbot="disallow", fetched_at=verdict_read_at))
    await db.commit()
    calls: list[str] = []

    def answer(results):
        async def fake_probe(host, fetch):
            calls.append(host)
            return results[host]

        monkeypatch.setattr(module, "probe_host", fake_probe)

    answer(
        {
            "blocked.example": _failed_probe("blocked.example", "robots_txt: HTTP 403", 403),
            "timedout.example": _failed_probe("timedout.example", "robots_txt: ConnectTimeout: "),
        }
    )
    stats = await probe_ai_policies(db, host_delay=0)
    assert (stats["probe_errors"], stats["rows_written"], stats["rows_cleared"]) == (2, 0, 0)

    kept = await db.get(AiPolicy, "blocked.example")
    assert kept.gptbot == "disallow"  # the verdict read before the refusal
    assert (kept.error, kept.fetched_at) == ("robots_txt: HTTP 403", verdict_read_at)
    fresh = await db.get(AiPolicy, "timedout.example")  # no verdict stored before
    assert fresh.gptbot is None and fresh.tdm_reservation is None
    assert fresh.error == "robots_txt: ConnectTimeout: "
    assert fresh.fetched_at == first_run - timedelta(days=28)  # the cutoff: due at once

    # Both are due at the next run, which the weekly wave starts about a week later.
    Clock.now_at += timedelta(days=7)
    calls.clear()
    answer(
        {
            "blocked.example": _probe("blocked.example", robots={"gptbot": "allow"}),
            "timedout.example": _probe(
                "timedout.example", tdm=("open", "https://t.example/p", "json")
            ),
        }
    )
    assert (await probe_ai_policies(db, host_delay=0))["hosts_due"] == 2
    assert sorted(calls) == ["blocked.example", "timedout.example"]
    await db.refresh(kept)
    await db.refresh(fresh)
    # A probe that answers overwrites the row wholesale again.
    assert (kept.gptbot, kept.error, kept.fetched_at) == ("allow", None, Clock.now_at)
    assert (fresh.error, fresh.tdm_reservation, fresh.fetched_at) == (None, "open", Clock.now_at)

    # An answered host then waits the rest of the 28-day cycle.
    Clock.now_at += timedelta(days=7)
    calls.clear()
    assert (await probe_ai_policies(db, host_delay=0))["hosts_due"] == 0
    assert calls == []


@requires_db
async def test_ai_policy_for_journal_falls_back_to_publisher_host(db):
    from journal_browser.models import Journal
    from journal_browser.services.detail_enrichment import ai_policy_for_journal

    db.add(
        journal_factory(
            "4444-4444",
            homepage_url="https://onlinelibrary.wiley.com/journal/x",
        )
    )
    db.add(AiPolicy(host="wiley.com", gptbot="disallow"))
    await db.commit()
    journal = await db.get(Journal, "4444-4444")
    served = await ai_policy_for_journal(db, journal, "wiley.com")
    assert served is not None and served.host == "wiley.com"
    assert served.robots_txt_url == "https://wiley.com/robots.txt"

    # No row on either host -> None.
    db.add(journal_factory("5555-5555", homepage_url="https://unknown.example"))
    await db.commit()
    other = await db.get(Journal, "5555-5555")
    assert await ai_policy_for_journal(db, other, "alsounknown.example") is None


@requires_db
async def test_ai_policy_for_journal_prefers_own_host(db):
    from journal_browser.models import Journal
    from journal_browser.services.detail_enrichment import ai_policy_for_journal

    db.add(journal_factory("6666-6666", homepage_url="https://ownjournal.org"))
    db.add(AiPolicy(host="ownjournal.org", tdm_reservation="open", tdm_source="json"))
    db.add(AiPolicy(host="elsevier.com", gptbot="allow"))
    await db.commit()
    journal = await db.get(Journal, "6666-6666")
    served = await ai_policy_for_journal(db, journal, "elsevier.com")
    assert served is not None
    assert served.host == "ownjournal.org"
    assert served.tdm_reservation == "open"


@requires_db
async def test_ai_policy_for_journal_falls_back_when_own_host_is_empty_ttl_row(db):
    from journal_browser.models import Journal
    from journal_browser.services.detail_enrichment import ai_policy_for_journal

    db.add(journal_factory("7777-7777", homepage_url="https://quietjournal.org"))
    db.add(AiPolicy(host="quietjournal.org"))  # empty TTL stamp with no facts
    db.add(AiPolicy(host="springer.com", ccbot="disallow"))
    await db.commit()
    journal = await db.get(Journal, "7777-7777")
    served = await ai_policy_for_journal(db, journal, "springer.com")
    assert served is not None
    assert served.host == "springer.com"
    assert served.ccbot == "disallow"
