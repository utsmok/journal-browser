"""Funder awards: award_row parsing, the pair sweep, and the grants
endpoint. The harvest test drives a fake OpenAlex client, so no test
touches the live budget."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select

from conftest import requires_db
from journal_browser.harvest.funder_awards import (
    AWARD_RE,
    award_row,
    harvest_funder_awards,
)
from journal_browser.ingest import IngestSession
from journal_browser.models import (
    FunderAward,
    FunderLink,
    HarvestRun,
    JiscFunder,
    SourceRecord,
    Work,
    WorkFunder,
)


def _payload(award: str, funder: str = "F1", **kw):
    """Minimal award payload in both shapes the harvest reads; the model
    instance validates the fields against the real bibliofabric Award."""
    base: dict[str, Any] = {
        "id": "https://openalex.org/G1",
        "display_name": "A grant",
        "funder_award_id": award,
        "amount": 1_000.0,
        "amount_usd": None,
        "currency": "EUR",
        "start_date": "2020-01-01",
        "end_date": "2024-12-31",
        "funder_scheme": "Vidi",
        "funding_type": "grant",
        "funded_outputs_count": 3,
        "lead_investigator": {
            "given_name": "Ada",
            "family_name": "Lovelace",
            "author": {"orcid": "https://orcid.org/0000-0002-1825-0097"},
        },
    }
    base.update(kw)
    from bibliofabric.openalex import Award

    return Award(**base)


def test_award_row_reads_models_and_dicts():
    """The payload carries the row fields; the lead investigator's name
    joins and the ORCID lands bare."""
    row = award_row(_payload("408-13-056"))
    assert row["title"] == "A grant"
    assert row["amount"] == "1000.0" and row["currency"] == "EUR"
    assert row["start_date"] == "2020-01-01"
    assert row["lead_investigator_name"] == "Ada Lovelace"
    assert row["lead_investigator_orcid"] == "0000-0002-1825-0097"
    assert row["funded_works_count"] == 3
    # The dict shape (stored payloads, test fixtures) reads the same way.
    as_dict = {k: getattr(_payload("x"), k) for k in ("display_name", "amount")}
    assert (
        award_row({"display_name": as_dict["display_name"], "amount": as_dict["amount"]})["title"]
        == "A grant"
    )


def test_award_row_drops_an_end_date_before_the_start():
    """ck_funder_awards_period compares the stored strings; one upstream
    award ending before it starts failed the first live 19,047-row upsert."""
    reversed_period = award_row({"start_date": "2022-10-01", "end_date": "2021-09-30"})
    assert (reversed_period["start_date"], reversed_period["end_date"]) == ("2022-10-01", None)
    coarse_end = award_row({"start_date": "2020-05-01", "end_date": "2020"})
    assert coarse_end["end_date"] is None
    normal = award_row({"start_date": "2022-10-01", "end_date": "2027-09-30"})
    assert normal["end_date"] == "2027-09-30"


def test_award_regex_gate():
    """Award strings worth matching carry no spaces; the rest is a label."""
    import re

    ok = ["408-13-056", "231287", "101008233", "G/123", "ABC.1_2"]
    not_ok = ["", "714744 SAMBA", "2007–2013", "HORIZON2020 ", "a b"]
    for value in ok:
        assert re.match(AWARD_RE, value), value
    for value in not_ok:
        assert not re.match(AWARD_RE, value), value


def _fake_awards_client(matched, payloads=None, fetches=None):
    """OpenAlexClient stand-in: search answers the pipe-OR batches from
    `matched`, keyed by award number; get answers singleton refreshes,
    keyed by G-id, with a 404 for anything else."""

    class _Awards:
        async def search(self, filters, **kw):
            if fetches is not None:
                fetches["search"] += 1
            assert "funder.id" in filters
            requested = filters["funder_award_id"].split("|")
            results = [matched[a] for a in requested if a in matched]
            return SimpleNamespace(results=results, next_cursor=None)

        async def get(self, gid):
            if fetches is not None:
                fetches["get"] += 1
            known = payloads or {}
            if gid in known:
                return known[gid]
            from bibliofabric.exceptions import NotFoundError

            raise NotFoundError("no such award")

    class _Client:
        def __init__(self, **kwargs):
            self.awards = _Awards()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    return _Client


async def _mk_pair_work(db, inst, uuid: str, funder: str, award: str, run_id: int):
    db.add(
        Work(
            institution_id=inst.id,
            pure_uuid=uuid,
            title=uuid,
            norm_title=uuid,
            year=2023,
            work_type="article",
            doi_normalized=f"10.0.0/{uuid}",
            first_seen_run=run_id,
            last_seen_run=run_id,
        )
    )
    await db.flush()
    db.add(
        WorkFunder(institution_id=inst.id, pure_uuid=uuid, funder_openalex_id=funder, award=award)
    )


async def _start_run(db):
    ingest = IngestSession(db)
    await ingest.start_run("openalex", "award", "funder_awards", {})
    return ingest


@requires_db
async def test_harvest_matches_refreshes_and_is_idempotent(db, institution_factory, monkeypatch):
    """First run matches new pairs (budget-gated list requests) and
    refreshes known G-ids ($0 singletons); a rerun inside the TTL fetches
    nothing."""
    from journal_browser.harvest import funder_awards as fam

    inst = await institution_factory(code="ut")
    ingest = await _start_run(db)
    run_id = ingest.run_id
    await _mk_pair_work(db, inst, "w-a", "F1", "100", run_id)
    await _mk_pair_work(db, inst, "w-b", "F1", "200", run_id)
    await _mk_pair_work(db, inst, "w-d", "F1", "300", run_id)
    await _mk_pair_work(db, inst, "w-c", "F2", "a label with spaces", run_id)
    # A fresh pair rows the sweep skips, plus a stale one to refresh.
    db.add(
        FunderAward(
            funder_openalex_id="F1",
            award="300",
            openalex_award_id="G300",
            harvested_at=datetime.now(UTC) - timedelta(days=200),
        )
    )
    db.add(FunderAward(funder_openalex_id="F1", award="400", harvested_at=datetime.now(UTC)))
    await db.commit()

    fresh = _payload("100")
    stale = _payload("300", amount=5_000.0, funder_scheme=None)
    fetches = {"search": 0, "get": 0}
    monkeypatch.setattr(
        fam, "OpenAlexClient", _fake_awards_client({"100": fresh}, {"G300": stale}, fetches)
    )
    stats = await harvest_funder_awards(db, ttl_days=90)
    assert stats["pairs_total"] == 3  # distinct eligible work_funders pairs
    assert stats["matched"] == 1 and stats["refreshed"] == 1
    assert stats["unmatched"] == 1  # award 200: nothing upstream
    assert fetches["search"] == 1  # F1's two unknown numbers share one batch
    assert fetches["get"] == 1

    rows = {
        r.award: r
        for r in (await db.execute(select(FunderAward).order_by(FunderAward.award))).scalars()
    }
    assert rows["100"].openalex_award_id == "G1"
    assert rows["100"].amount == 1000.0
    assert rows["300"].amount == 5000.0  # refreshed through the singleton route
    assert rows["200"].openalex_award_id is None  # kept as checked-and-missing
    assert rows["400"].harvested_at is not None  # fresh row untouched
    raw = (
        await db.execute(
            select(SourceRecord).where(
                SourceRecord.source == "openalex",
                SourceRecord.entity_type == "award",
                SourceRecord.source_pk == "G1",
            )
        )
    ).scalar_one()
    assert raw.payload["funder_award_id"] == "100"
    assert (await db.get(HarvestRun, raw.harvest_run_id)).status == "completed"

    # Rerun inside the TTL: every pair is fresh, no requests go out.
    fetches["search"] = fetches["get"] = 0
    stats2 = await harvest_funder_awards(db, ttl_days=90)
    assert stats2["refresh_targets"] == 0 and stats2["match_targets"] == 0
    assert fetches["search"] == 0 and fetches["get"] == 0


@requires_db
async def test_harvest_requires_eligible_pairs(db):
    with pytest.raises(RuntimeError, match="zero eligible award pairs"):
        await harvest_funder_awards(db, ttl_days=90)


@pytest.fixture
async def awards_fixture(db, institution_factory):
    """Funder 1 with one OpenAlex twin, one matched grant, one unmatched
    line, and the work rows behind them."""
    ut = await institution_factory(code="ut")
    ingest = await _start_run(db)
    run_id = ingest.run_id
    db.add(JiscFunder(id=1, name="NWO", country="nl"))
    await db.flush()
    db.add(FunderLink(funder_id=1, source="openalex", source_id="F1", via="ror"))
    await _mk_pair_work(db, ut, "w-1", "F1", "100", run_id)
    await _mk_pair_work(db, ut, "w-2", "F1", "100", run_id)
    await _mk_pair_work(db, ut, "w-3", "F1", "200", run_id)
    db.add(
        FunderAward(
            funder_openalex_id="F1",
            award="100",
            openalex_award_id="G1",
            title="A grant",
            amount=1000.0,
            currency="EUR",
            start_date="2020-01-01",
            end_date="2024-12-31",
            lead_investigator_name="Ada Lovelace",
            lead_investigator_orcid="0000-0002-1825-0097",
            funded_works_count=3,
        )
    )
    db.add(FunderAward(funder_openalex_id="F1", award="200"))
    await db.commit()
    return ut


@requires_db
async def test_funder_awards_endpoint(db, client, awards_fixture):
    body = (await client.get("/api/v1/ut/funders/1/awards")).json()
    assert body["total"] == 2 and body["matched"] == 1 and body["currencies"] == ["EUR"]
    items = body["items"]
    # Sorted by the institution's works count first.
    assert [(i["award"], i["n_ut_works"]) for i in items] == [("100", 2), ("200", 1)]
    top = items[0]
    assert top["openalex_award_id"] == "G1"
    assert top["title"] == "A grant" and top["amount"] == 1000.0
    assert top["lead_investigator_name"] == "Ada Lovelace"
    assert top["harvested_at"]  # provenance: the frontend can say when this landed
    # The unmatched line carries the award number and nothing else.
    assert items[1]["openalex_award_id"] is None and items[1]["amount"] is None

    missing = await client.get("/api/v1/ut/funders/999/awards")
    assert missing.status_code == 404


@requires_db
async def test_harvest_keeps_stale_row_when_refresh_fails(db, institution_factory, monkeypatch):
    """A singleton GET that errors (not a 404) leaves the stored row and
    its stamp untouched, so the pair retries next run instead of losing
    its fields and stalling for the whole TTL."""
    from journal_browser.harvest import funder_awards as fam

    inst = await institution_factory(code="ut")
    ingest = await _start_run(db)
    run_id = ingest.run_id
    await _mk_pair_work(db, inst, "w-a", "F1", "100", run_id)
    await _mk_pair_work(db, inst, "w-b", "F1", "200", run_id)
    old_stamp = datetime.now(UTC) - timedelta(days=200)
    db.add(
        FunderAward(
            funder_openalex_id="F1",
            award="100",
            openalex_award_id="G1",
            title="A grant",
            amount=1000.0,
            currency="EUR",
            harvested_at=old_stamp,
        )
    )
    db.add(
        FunderAward(
            funder_openalex_id="F1",
            award="200",
            openalex_award_id="G2",
            title="Another grant",
            harvested_at=old_stamp,
        )
    )
    await db.commit()

    class _Awards:
        async def get(self, gid):
            if gid == "G1":
                return _payload("100", id="https://openalex.org/G1")
            raise RuntimeError("upstream 500")

    class _Client:
        def __init__(self, **kwargs):
            self.awards = _Awards()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr(fam, "OpenAlexClient", _Client)
    stats = await harvest_funder_awards(db, ttl_days=90)
    assert stats["refresh_errors"] == 1 and stats["refresh_skipped"] == 1

    rows = {
        r.award: r
        for r in (await db.execute(select(FunderAward).order_by(FunderAward.award))).scalars()
    }
    # Fields and stamp survived on the failed pair; the healthy one updated.
    bad = rows["200"]
    assert bad.title == "Another grant" and bad.harvested_at == old_stamp
    assert rows["100"].amount == 1000.0 and rows["100"].harvested_at != old_stamp
    run = (await db.execute(select(HarvestRun).order_by(HarvestRun.id.desc()))).scalars().first()
    assert run.status == "completed"
    assert run.stats["refresh_errors"] == 1


@requires_db
async def test_harvest_quiet_night_records_completed_run(db, institution_factory):
    """A night with nothing due still opens and closes a harvest_runs
    row, so the freshness table never ages the source as overdue."""
    inst = await institution_factory(code="ut")
    ingest = await _start_run(db)
    run_id = ingest.run_id
    await _mk_pair_work(db, inst, "w-a", "F1", "100", run_id)
    db.add(FunderAward(funder_openalex_id="F1", award="100", harvested_at=datetime.now(UTC)))
    await db.commit()

    stats = await harvest_funder_awards(db, ttl_days=90)
    assert stats["refresh_targets"] == 0 and stats["match_targets"] == 0
    runs = (
        (
            await db.execute(
                select(HarvestRun).where(
                    HarvestRun.source == "openalex", HarvestRun.entity_type == "award"
                )
            )
        )
        .scalars()
        .all()
    )
    # The fixture's seeded run and the quiet run both closed for
    # openalex/award; the last one (this harvest) completed.
    assert runs[-1].status == "completed" and len(runs) == 2
