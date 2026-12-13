"""Funder harvest fixes: C1 stamp-only-attempted, C4 ror ownership,
L6 funder_links rebuild lock, E8 funder-ror-map release gate."""

import asyncio
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, text, update

from conftest import requires_db
from journal_browser.harvest.funders import FUNDER_LINKS_LOCK_KEY, refresh_funder_links
from journal_browser.models import (
    FunderAward,
    FunderLink,
    FunderRorMap,
    HarvestRun,
    JiscFunder,
    OpenaireFunder,
    OpenalexFunder,
    RawFile,
)
from test_funder_awards import _fake_awards_client, _mk_pair_work, _payload, _start_run
from test_funder_ror_map import _org, _write_dump


@requires_db
async def test_budget_gate_skipped_pairs_stay_unstamped(db, institution_factory, monkeypatch):
    """C1: match pairs the budget gate never reached get no row, so they
    are selected again next night instead of hiding behind a fresh
    harvested_at for the TTL; a gated night still records a completed
    run, and the pairs are matched once the budget returns."""
    from journal_browser.harvest import funder_awards as fam
    from journal_browser.harvest.common import openalex_budget_ok as real_gate

    inst = await institution_factory(code="ut")
    ingest = await _start_run(db)
    await _mk_pair_work(db, inst, "w-g1", "F1", "100", ingest.run_id)
    await _mk_pair_work(db, inst, "w-g2", "F2", "200", ingest.run_id)
    await db.commit()

    async def exhausted(stage, stats):
        if stats is not None:
            stats["openalex_reserve_stop"] = 1
        return False

    monkeypatch.setattr(fam, "openalex_budget_ok", exhausted)
    stats = await fam.harvest_funder_awards(db, ttl_days=90)
    assert stats["gate_skipped"] == 2
    assert stats["rows_upserted"] == 0
    assert (await db.execute(select(FunderAward))).scalars().all() == []
    run = (
        await db.execute(
            select(HarvestRun)
            .where(HarvestRun.source == "openalex", HarvestRun.entity_type == "award")
            .order_by(HarvestRun.id.desc())
            .limit(1)
        )
    ).scalar_one()
    assert run.status == "completed"

    # Next night, budget back: the same pairs are selected and matched.
    monkeypatch.setattr(fam, "openalex_budget_ok", real_gate)
    monkeypatch.setattr(
        fam,
        "OpenAlexClient",
        _fake_awards_client({"100": _payload("100"), "200": _payload("200")}),
    )
    stats2 = await fam.harvest_funder_awards(db, ttl_days=90)
    assert stats2["matched"] == 2 and stats2["gate_skipped"] == 0
    awards = {r.award: r for r in (await db.execute(select(FunderAward))).scalars()}
    assert set(awards) == {"100", "200"}
    assert awards["100"].openalex_award_id == "G1"


@requires_db
async def test_jisc_normalize_ror_ownership(db):
    """C4: the weekly Jisc upsert never blanks jisc_funders.ror — a
    Jisc-supplied ROR wins, and without one the mapped value survives —
    and the map then corrects the rows Jisc leaves unmarked."""
    from journal_browser.harvest.funder_ror_map import backfill_funder_rors
    from journal_browser.harvest.jisc_normalize import normalize_jisc
    from journal_browser.ingest import IngestSession
    from journal_browser.models import SourceRecord

    db.add_all(
        [
            JiscFunder(id=910, ror="0mappedaa", fundref="100009795"),
            JiscFunder(id=911, ror="0mappedbb", fundref="100009796"),
            FunderRorMap(fundref="100009796", ror="0mappedbb"),
        ]
    )
    ingest = IngestSession(db)
    await ingest.start_run("jisc_opf", "funder", "sweep", {})
    for pk, payload in (
        (
            "f/910",
            {
                "id": 910,
                "funder_metadata": {
                    "identifiers": [{"type": "ror", "identifier": "https://ror.org/0jisc0001"}]
                },
            },
        ),
        (
            "f/911",
            {
                "id": 911,
                "funder_metadata": {
                    "identifiers": [{"type": "fundref", "identifier": "10.13039/100009796"}]
                },
            },
        ),
    ):
        db.add(
            SourceRecord(
                source="jisc_opf",
                entity_type="funder",
                source_pk=pk,
                payload=payload,
                content_hash=pk,
                harvest_run_id=ingest.run_id,
            )
        )
    await db.commit()

    stats = await normalize_jisc(db)
    assert stats["jisc_funders"] == 2
    # Direction 1: Jisc supplies a ROR, the stored mapped value loses.
    assert (await db.get(JiscFunder, 910)).ror == "0jisc0001"
    # Direction 2: Jisc lists none, the stored mapped value survives.
    assert (await db.get(JiscFunder, 911)).ror == "0mappedbb"

    # The map owns 911: a corrected mapping is applied, not pinned.
    await db.execute(
        update(FunderRorMap)
        .where(FunderRorMap.fundref == "100009796")
        .values(ror="0newmap001")
        .execution_options(synchronize_session=False)
    )
    await backfill_funder_rors(db)
    assert (await db.get(JiscFunder, 911)).ror == "0newmap001"
    assert (await db.get(JiscFunder, 910)).ror == "0jisc0001"


@requires_db
async def test_funder_links_rebuild_lock_and_no_lost_links(db, db_engine):
    """L6: the rebuild serializes on its advisory lock, and concurrent
    rebuilds land exactly the derivable link set — no link lost, none
    duplicated."""
    from sqlalchemy.ext.asyncio import async_sessionmaker

    db.add_all(
        [
            JiscFunder(id=820, ror="0linkror1"),
            JiscFunder(id=821, fundref="100004001"),
            OpenalexFunder(openalex_id="F20", ror="0linkror1"),
            OpenalexFunder(openalex_id="F21", fundref="100004001"),
            OpenaireFunder(openaire_id="aire20", ror="0linkror1", name="Aire"),
        ]
    )
    await db.commit()

    maker = async_sessionmaker(db_engine, expire_on_commit=False)

    async def rebuild():
        async with maker() as s:
            n = await refresh_funder_links(s)
            await s.commit()
            return n

    # A foreign holder of the lock keeps the rebuild waiting: the lock is
    # the concurrency guarantee. Without it the rebuild would run at once.
    async with maker() as holder:
        await holder.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": FUNDER_LINKS_LOCK_KEY})
        task = asyncio.create_task(rebuild())
        for _ in range(50):
            if task.done():
                break
            await asyncio.sleep(0.01)
        assert not task.done(), "funder_links rebuild ran while the lock was held elsewhere"
        await holder.commit()
        await asyncio.wait_for(task, 10)

    def keys(rows):
        return sorted((x.funder_id, x.source, x.source_id, x.via) for x in rows)

    links = (await db.execute(select(FunderLink))).scalars().all()
    expected = keys(links)
    assert expected == [
        (820, "openaire", "aire20", "ror"),
        (820, "openalex", "F20", "ror"),
        (821, "openalex", "F21", "fundref"),
    ]

    # Two rebuilds at once (the future DAG's steady state) keep every
    # key: before/after row counts and keys agree.
    await asyncio.gather(rebuild(), rebuild())
    links2 = (await db.execute(select(FunderLink))).scalars().all()
    assert keys(links2) == expected
    assert len(links2) == len(expected)


@requires_db
async def test_funder_ror_map_release_gate(db, tmp_path, monkeypatch):
    """E8: an unchanged ROR dump release is not re-parsed (skip path,
    funder_ror_map left alone, backfill+links still run, completed run
    recorded); a new release rebuilds the map."""

    async def _no_download(session):
        return None  # refresh_ror_dump: newest release already stored

    monkeypatch.setattr("journal_browser.harvest.funder_ror_map.refresh_ror_dump", _no_download)
    from journal_browser.harvest.funder_ror_map import refresh_funder_ror_map

    t0 = datetime.now(UTC) - timedelta(hours=30)
    dump1 = tmp_path / "v1.json"
    _write_dump(dump1, [_org("04ad7pn51", ["100009795"], "NWO")])
    db.add_all(
        [
            RawFile(
                source="ror",
                entity_type="dump",
                source_pk="10.5281/v1",
                url="https://example/v1",
                content_hash="h1",
                path=str(dump1),
                size_bytes=1,
                fetched_at=t0,
            ),
            JiscFunder(id=830, fundref="100009795"),
            OpenalexFunder(openalex_id="F30", fundref="100009795", ror=None),
        ]
    )
    await db.commit()

    stats = await refresh_funder_ror_map(db)
    assert stats["dump_release"] == "10.5281/v1"
    assert "skip_dump_parse" not in stats  # first run: full build
    assert (await db.get(JiscFunder, 830)).ror == "04ad7pn51"

    # Second run, same release: no dump parse, map untouched, but the
    # owned ror column is corrected (here: back to the mapped value) and
    # links rebuilt; a completed run is still recorded.
    await db.execute(
        update(JiscFunder)
        .where(JiscFunder.id == 830)
        .values(ror="0stale000")
        .execution_options(synchronize_session=False)
    )
    await db.commit()
    stats2 = await refresh_funder_ror_map(db)
    assert stats2["skip_dump_parse"] == "release 10.5281/v1 is already mapped"
    assert "records" not in stats2  # the dump was not re-parsed
    assert (await db.get(JiscFunder, 830)).ror == "04ad7pn51"
    runs = (
        (
            await db.execute(
                select(HarvestRun)
                .where(HarvestRun.source == "ror", HarvestRun.entity_type == "funder_ror_map")
                .order_by(HarvestRun.id)
            )
        )
        .scalars()
        .all()
    )
    assert [r.status for r in runs] == ["completed", "completed"]

    # A new release rebuilds the map end to end.
    dump2 = tmp_path / "v2.json"
    _write_dump(dump2, [_org("0newror01", ["100009795"], "NWO renamed")])
    db.add(
        RawFile(
            source="ror",
            entity_type="dump",
            source_pk="10.5281/v2",
            url="https://example/v2",
            content_hash="h2",
            path=str(dump2),
            size_bytes=1,
            fetched_at=t0 + timedelta(hours=25),
        )
    )
    await db.commit()
    stats3 = await refresh_funder_ror_map(db)
    assert stats3["dump_release"] == "10.5281/v2"
    assert "skip_dump_parse" not in stats3
    mapped = await db.get(FunderRorMap, "100009795")
    assert mapped.ror == "0newror01"
    assert (await db.get(JiscFunder, 830)).ror == "0newror01"
