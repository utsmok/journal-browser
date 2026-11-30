"""works.oa_status keeps the OpenAlex canon colour, and the pure_canon stats
rows carry the OA split of the works they count.

The journal and publisher "Open access over time" charts draw those rows,
so every writer of the colour and of the rows is pinned here.
"""

from datetime import UTC, datetime

from sqlalchemy import select, update

from conftest import journal_factory, requires_db
from journal_browser.harvest.common import OA_STATUSES
from journal_browser.harvest.institution_stats import write_pure_canon_stats
from journal_browser.harvest.openalex_works import rebuild_openalex_works
from journal_browser.models import InstitutionWorksStats, OpenalexWork, Work

# Shared fixtures of the harvest sources suite (runs, works, OpenAlex sweeps).
from test_harvest_sources import _mk_work, _run, _seed_sweep, _work

# ── Pure re-harvest vs OpenAlex canon OA colour (folded from
#    test_harvest2_store_oa_canon.py) ─────────────────────────────────────


def _pure_payload(uuid: str, doi: str, rights: str) -> dict:
    """Minimal Pure payload; the Eprints rights literal maps
    closedAccess -> closed and openAccess -> green."""
    return {
        "oai_identifier": f"oai:ris.utwente.nl:publications:{uuid}",
        "dc": {
            "title": ["A work"],
            "rights": [f"info:eu-repo/semantics/{rights}"],
            "type": ["article"],
        },
        "doi_normalized": doi,
        "cerif": {},
    }


@requires_db
async def test_pure_reharvest_keeps_canon_oa_color(db, institution_factory):
    """The OpenAlex canon sync is the authoritative oa_status writer for
    DOI-matched works: a Pure re-harvest of a re-seen record must not
    downgrade the canon colour."""
    from journal_browser.harvest.pure.store import upsert_work

    ut = await institution_factory(code="ut")
    run = await _run(db, "pure", "work", ut)
    await upsert_work(
        db,
        _pure_payload("u1", "10.1000/abc", "closedAccess"),
        institution_id=ut.id,
        year=2024,
        run_id=run.id,
    )
    await db.commit()
    stored = dict(
        (
            await db.execute(
                select(Work.pure_uuid, Work.oa_status).where(Work.institution_id == ut.id)
            )
        ).all()
    )
    assert stored == {"u1": "closed"}

    # The canon sync upgrades the colour and OpenAlex carries it.
    await db.execute(
        update(Work)
        .where(Work.institution_id == ut.id, Work.pure_uuid == "u1")
        .values(oa_status="gold")
    )
    db.add(
        OpenalexWork(
            institution_id=ut.id, w_id="W1", doi_normalized="10.1000/abc", oa_status="gold"
        )
    )
    await db.commit()

    # A Pure re-harvest of the same record must not downgrade it.
    await upsert_work(
        db,
        _pure_payload("u1", "10.1000/abc", "closedAccess"),
        institution_id=ut.id,
        year=2024,
        run_id=run.id,
    )
    await db.commit()
    stored = dict(
        (
            await db.execute(
                select(Work.pure_uuid, Work.oa_status).where(Work.institution_id == ut.id)
            )
        ).all()
    )
    assert stored == {"u1": "gold"}


@requires_db
async def test_pure_fills_color_without_openalex_row(db, institution_factory):
    """Without an OpenAlex row for the DOI, Pure rights remain
    authoritative: an upgraded rights value lands on the re-seen record."""
    from journal_browser.harvest.pure.store import upsert_work

    ut = await institution_factory(code="ut")
    run = await _run(db, "pure", "work", ut)
    await upsert_work(
        db,
        _pure_payload("u2", "10.1000/def", "closedAccess"),
        institution_id=ut.id,
        year=2024,
        run_id=run.id,
    )
    await db.commit()
    stored = dict(
        (
            await db.execute(
                select(Work.pure_uuid, Work.oa_status).where(Work.institution_id == ut.id)
            )
        ).all()
    )
    assert stored == {"u2": "closed"}

    await upsert_work(
        db,
        _pure_payload("u2", "10.1000/def", "openAccess"),
        institution_id=ut.id,
        year=2024,
        run_id=run.id,
    )
    await db.commit()
    stored = dict(
        (
            await db.execute(
                select(Work.pure_uuid, Work.oa_status).where(Work.institution_id == ut.id)
            )
        ).all()
    )
    assert stored == {"u2": "green"}


@requires_db
async def test_pure_canon_rule_is_per_doi(db, institution_factory):
    """The keep-canon rule must correlate on the row's own DOI, not apply
    institution-wide: work A (OpenAlex colour) keeps it while work B (no
    OpenAlex row) takes the Pure rights upgrade in the same institution."""
    from journal_browser.harvest.pure.store import upsert_work

    ut = await institution_factory(code="ut")
    run = await _run(db, "pure", "work", ut)
    await upsert_work(
        db,
        _pure_payload("a1", "10.1000/aaa", "closedAccess"),
        institution_id=ut.id,
        year=2024,
        run_id=run.id,
    )
    await upsert_work(
        db,
        _pure_payload("b1", "10.1000/bbb", "closedAccess"),
        institution_id=ut.id,
        year=2024,
        run_id=run.id,
    )
    await db.commit()

    # Only work A is DOI-matched in OpenAlex; the canon sync upgraded it.
    await db.execute(
        update(Work)
        .where(Work.institution_id == ut.id, Work.pure_uuid == "a1")
        .values(oa_status="gold")
    )
    db.add(
        OpenalexWork(
            institution_id=ut.id, w_id="W1", doi_normalized="10.1000/aaa", oa_status="gold"
        )
    )
    await db.commit()

    # One re-harvest sees both records: A's Pure rights are still closed
    # (must keep the canon gold), B's rights upgrade to green (no canon
    # row, so Pure is authoritative — the institution-wide bug kept it
    # closed because A matched).
    await upsert_work(
        db,
        _pure_payload("a1", "10.1000/aaa", "closedAccess"),
        institution_id=ut.id,
        year=2024,
        run_id=run.id,
    )
    await upsert_work(
        db,
        _pure_payload("b1", "10.1000/bbb", "openAccess"),
        institution_id=ut.id,
        year=2024,
        run_id=run.id,
    )
    await db.commit()
    stored = dict(
        (
            await db.execute(
                select(Work.pure_uuid, Work.oa_status).where(Work.institution_id == ut.id)
            )
        ).all()
    )
    assert stored == {"a1": "gold", "b1": "green"}


@requires_db
async def test_cerif_backfill_keeps_canon_oa_color(db, institution_factory):
    """The CERIF backfill is the second Pure writer of oa_status and keeps
    the rule of the re-harvest: for a DOI that OpenAlex covers it leaves
    the stored colour alone (the nightly sync writes the OpenAlex one).
    Without the rule the weekly cerif pass turned every DOI-matched work
    back to the Pure rights colour (PLOS ONE: gold -> green)."""
    from journal_browser.harvest.pure.store import backfill_cerif

    ut = await institution_factory(code="ut")
    run = await _run(db, "pure", "work", ut)
    _mk_work(db, ut, "a1", run, doi="10.1000/aaa", oa_status="gold")
    # b1 receives its DOI from this backfill and is covered from then on.
    _mk_work(db, ut, "b1", run, doi=None, oa_status="closed")
    # c1 has no OpenAlex row: Pure rights stay authoritative.
    _mk_work(db, ut, "c1", run, doi="10.1000/ccc", oa_status="closed")
    await db.flush()
    db.add_all(
        [
            OpenalexWork(
                institution_id=ut.id, w_id="W1", doi_normalized="10.1000/aaa", oa_status="gold"
            ),
            OpenalexWork(
                institution_id=ut.id, w_id="W2", doi_normalized="10.1000/bbb", oa_status="hybrid"
            ),
        ]
    )
    await db.flush()
    green = {"oa_status": "info:eu-repo/semantics/openAccess"}

    await backfill_cerif(db, "a1", green, institution_id=ut.id)
    await backfill_cerif(
        db, "b1", {**green, "doi": "https://doi.org/10.1000/bbb"}, institution_id=ut.id
    )
    await backfill_cerif(db, "c1", green, institution_id=ut.id)
    await db.flush()

    rows = {
        r.pure_uuid: (r.doi_normalized, r.oa_status)
        for r in (await db.execute(select(Work).where(Work.institution_id == ut.id))).scalars()
    }
    assert rows == {
        "a1": ("10.1000/aaa", "gold"),
        "b1": ("10.1000/bbb", "closed"),
        "c1": ("10.1000/ccc", "green"),
    }


@requires_db
async def test_pure_canon_stats_carry_their_own_oa_split(db, institution_factory):
    """The journal and publisher charts draw the pure_canon rows, so each
    row's split is the split of the works it counts: retired rows and
    excluded types stay out, a NULL status counts as closed."""
    db.add(journal_factory("1234-5678"))
    ut = await institution_factory(code="ut")
    rug = await institution_factory(code="rug")
    run = await _run(db, "pure", "work", ut)
    issn = "1234-5678"
    _mk_work(db, ut, "a1", run, issn=issn, year=2021, oa_status="gold")
    _mk_work(db, ut, "a2", run, issn=issn, year=2021, oa_status=None)
    _mk_work(db, ut, "a3", run, issn=issn, year=2021, oa_status="green")
    _mk_work(db, ut, "a4", run, issn=issn, year=2021, oa_status="gold", work_type="preprint")
    _mk_work(
        db, ut, "a5", run, issn=issn, year=2021, oa_status="bronze", retired_at=datetime.now(UTC)
    )
    _mk_work(db, ut, "a6", run, issn=issn, year=2022, oa_status="diamond")
    _mk_work(db, rug, "r1", run, issn=issn, year=2021, oa_status="closed")
    await db.flush()

    assert await write_pure_canon_stats(db, ut) == 2

    rows = {
        (r.institution_id, r.issn_l, r.year): r
        for r in (await db.execute(select(InstitutionWorksStats))).scalars()
    }
    assert set(rows) == {(ut.id, issn, 2021), (ut.id, issn, 2022)}
    first = rows[(ut.id, issn, 2021)]
    assert first.source == "pure_canon" and first.works_count == 3
    # bronze, closed, diamond, gold, green, hybrid
    assert [getattr(first, f"oa_{s}") for s in sorted(OA_STATUSES)] == [0, 1, 0, 1, 1, 0]
    assert rows[(ut.id, issn, 2022)].oa_diamond == 1


@requires_db
async def test_foldback_refreshes_pure_canon_split(db, institution_factory):
    """The pure_canon split is read from works.oa_status, so the fold-back
    rebuilds those rows in the same pass: a colour the sync changes lands
    in the charts without waiting for a second job."""
    db.add(journal_factory("1234-5678"))
    ut = await institution_factory(code="ut")
    run = await _run(db, "pure", "work", ut)
    _mk_work(
        db, ut, "a1", run, issn="1234-5678", doi="10.1234/went-green", year=2023, oa_status="closed"
    )
    await db.flush()
    assert await write_pure_canon_stats(db, ut) == 1
    row = (await db.execute(select(InstitutionWorksStats))).scalar_one()
    assert (row.oa_closed, row.oa_green) == (1, 0)

    await _seed_sweep(
        db,
        ut,
        [("W1", _work("W1", doi="10.1234/went-green", oa="green"))],
        filter_set="institutions.id=UT",
    )
    stats = await rebuild_openalex_works(db, ut)
    assert (stats["works_oa_synced"], stats["pure_canon_rows"]) == (1, 1)
    row = (await db.execute(select(InstitutionWorksStats))).scalar_one()
    assert (row.works_count, row.oa_closed, row.oa_green) == (1, 0, 1)
