"""Publisher staleness fixes: the openalex_publishers lineage cache re-fetches
rows past its TTL, and the journals refresh-stale slice re-fetches stored
journals whose source payload aged out. Both surfaced as review finding P2
(publisher roots disagreeing with journal pages).
"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from sqlalchemy import select

from conftest import journal_factory, requires_db
from journal_browser.harvest.openalex_journals import refresh_existing_journals
from journal_browser.harvest.publishers import CACHE_TTL_DAYS, harvest_publishers
from journal_browser.ingest import content_hash
from journal_browser.models import HarvestRun, Journal, OpenalexPublisher, SourceRecord


class _FakePublishers:
    """Records requested ids; answers from a payload map."""

    def __init__(self, payloads):
        self.payloads = payloads
        self.requested: list[str] = []

    async def batch_get(self, ids, field="openalex_id"):
        self.requested.extend(ids)
        return {pid: self.payloads[pid] for pid in ids if pid in self.payloads}


class _FakeClient:
    def __init__(self, publishers):
        self.publishers = publishers

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _FakeSources:
    """Answers singleton source GETs from a payload map."""

    def __init__(self, payloads):
        self.payloads = payloads
        self.requested: list[str] = []

    async def get(self, id, **kw):
        self.requested.append(id)
        payload = self.payloads[id]
        if payload is None:
            from bibliofabric.exceptions import NotFoundError

            raise NotFoundError(f"404: {id}")
        return SimpleNamespace(model_dump=lambda mode="json": dict(payload))


def _entity(payload):
    return SimpleNamespace(model_dump=lambda mode="json": dict(payload))


async def _land(db, pk, payload, *, at):
    run = HarvestRun(
        source="openalex",
        entity_type="sources",
        config_fingerprint=f"test-{pk}",
        status="completed",
    )
    db.add(run)
    await db.flush()
    db.add(
        SourceRecord(
            source="openalex",
            entity_type="sources",
            source_pk=pk,
            payload=payload,
            content_hash=content_hash(payload),
            harvest_run_id=run.id,
            harvested_at=at,
        )
    )


@requires_db
async def test_publisher_cache_ttl_refetches_stale_rows(db, monkeypatch):
    now = datetime.now(UTC)
    old = now - timedelta(days=CACHE_TTL_DAYS + 10)
    db.add(journal_factory("2222-2227", openalex_id="S1TTL"))
    await _land(
        db, "S1TTL", {"id": "S1TTL", "host_organization": "https://openalex.org/POLD"}, at=now
    )
    db.add(
        OpenalexPublisher(
            openalex_id="POLD",
            display_name="Old Root",
            lineage=["POLD"],
            canonical_id="POLD",
            canonical_name="Old Root",
            fetched_at=old,
        )
    )
    db.add(
        OpenalexPublisher(
            openalex_id="PFRESH",
            display_name="Fresh Root",
            lineage=["PFRESH"],
            canonical_id="PFRESH",
            canonical_name="Fresh Root",
            fetched_at=now,
        )
    )
    await db.commit()

    fake = _FakePublishers(
        {
            "POLD": _entity(
                {
                    "id": "https://openalex.org/POLD",
                    "display_name": "Old Root",
                    "lineage": ["https://openalex.org/POLD", "https://openalex.org/PNEW"],
                }
            ),
            "PNEW": _entity(
                {"id": "https://openalex.org/PNEW", "display_name": "New Root", "lineage": None}
            ),
        }
    )

    async def _budget_ok(stage, stats=None):
        return True

    monkeypatch.setattr(
        "journal_browser.harvest.publishers.OpenAlexClient",
        lambda **kw: _FakeClient(fake),
    )
    monkeypatch.setattr("journal_browser.harvest.publishers.openalex_budget_ok", _budget_ok)

    stats = await harvest_publishers(db)
    await db.commit()

    assert "POLD" in fake.requested and "PNEW" in fake.requested
    assert "PFRESH" not in fake.requested
    row = (
        await db.execute(select(OpenalexPublisher).where(OpenalexPublisher.openalex_id == "POLD"))
    ).scalar_one()
    assert row.canonical_id == "PNEW" and row.canonical_name == "New Root"
    assert row.fetched_at > now - timedelta(minutes=5)
    assert stats["fetched"] == 2


@requires_db
async def test_refresh_stale_slice_picks_oldest_payload(db, monkeypatch):
    now = datetime.now(UTC)
    old_payload = {
        "id": "S2OLD",
        "issn_l": "2222-2227",
        "display_name": "Old Journal",
        "host_organization": "https://openalex.org/POLD",
        "type": "journal",
    }
    same_payload = {
        "id": "S2SAME",
        "issn_l": "4444-4443",
        "display_name": "Same Journal",
        "host_organization": "https://openalex.org/POLD",
        "type": "journal",
    }
    old_journal = journal_factory("2222-2227", openalex_id="S2OLD")
    fresh_journal = journal_factory("3333-3330", openalex_id="S2NEW")
    same_journal = journal_factory("4444-4443", openalex_id="S2SAME")
    fresh_journal.openalex_payload_at = now  # refreshed recently: excluded
    db.add_all([old_journal, fresh_journal, same_journal])
    await _land(db, "S2OLD", old_payload, at=now - timedelta(days=100))
    await _land(db, "S2NEW", {"id": "S2NEW", "host_organization": None}, at=now)
    await _land(db, "S2SAME", same_payload, at=now - timedelta(days=100))
    await db.commit()

    fake = _FakeSources(
        {
            # changed upstream: ingest stores a second version
            "https://openalex.org/S2OLD": {
                **old_payload,
                "host_organization": "https://openalex.org/PNEW",
            },
            # identical: ingest skips it, only the stamp must advance
            "https://openalex.org/S2SAME": same_payload,
        }
    )

    class _FakeJournalClient:
        def __init__(self):
            self.sources = fake

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr(
        "journal_browser.harvest.openalex_journals.OpenAlexClient",
        lambda **kw: _FakeJournalClient(),
    )

    stats = await refresh_existing_journals(db, limit=10, stale_days=30)
    await db.commit()

    assert stats["selected"] == 2
    assert sorted(fake.requested) == [
        "https://openalex.org/S2OLD",
        "https://openalex.org/S2SAME",
    ]
    rows = (
        (
            await db.execute(
                select(SourceRecord).where(
                    SourceRecord.source == "openalex",
                    SourceRecord.entity_type == "sources",
                    SourceRecord.source_pk.in_(["S2OLD", "S2SAME"]),
                )
            )
        )
        .scalars()
        .all()
    )
    counts: dict[str, int] = {}
    for r in rows:
        counts[r.source_pk] = counts.get(r.source_pk, 0) + 1
    assert counts == {"S2OLD": 2, "S2SAME": 1}  # unchanged payload stored once
    journals = (
        (await db.execute(select(Journal).where(Journal.openalex_id.in_(["S2OLD", "S2SAME"]))))
        .scalars()
        .all()
    )
    cutoff = now - timedelta(minutes=5)
    assert all(
        j.openalex_payload_at is not None and j.openalex_payload_at > cutoff for j in journals
    )


@requires_db
async def test_refresh_stale_checks_disputed_journals_first(db, monkeypatch):
    now = datetime.now(UTC)
    conflict = [
        {
            "field": "homepage",
            "conflict": "conflict",
            "chosen": ["doaj"],
            "values": {"doaj": "https://a.example/", "openalex": "https://b.example/"},
        }
    ]
    disputed = journal_factory("2222-2227", openalex_id="S2DIS")
    disputed.fused_provenance = conflict
    disputed.openalex_payload_at = now - timedelta(days=10)  # past the 7-day clock
    stale = journal_factory("3333-3330", openalex_id="S2STALE")
    stale.openalex_payload_at = now - timedelta(days=100)
    recent = journal_factory("4444-4443", openalex_id="S2RECENT")
    recent.fused_provenance = conflict
    recent.openalex_payload_at = now - timedelta(days=2)
    db.add_all([disputed, stale, recent])
    await db.commit()

    payloads = {
        f"https://openalex.org/{pk}": {"id": pk, "issn_l": issn, "type": "journal"}
        for pk, issn in (("S2DIS", "2222-2227"), ("S2STALE", "3333-3330"))
    }
    fake = _FakeSources(payloads)

    class _FakeJournalClient:
        def __init__(self):
            self.sources = fake

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr(
        "journal_browser.harvest.openalex_journals.OpenAlexClient",
        lambda **kw: _FakeJournalClient(),
    )

    # The disputed journal outranks the older undisputed one.
    await refresh_existing_journals(db, limit=1, stale_days=30)
    assert fake.requested == ["https://openalex.org/S2DIS"]
    # The next slice takes the stale one; the recently checked disputed
    # journal waits for its 7-day clock.
    await refresh_existing_journals(db, limit=10, stale_days=30)
    assert fake.requested[1:] == ["https://openalex.org/S2STALE"]
