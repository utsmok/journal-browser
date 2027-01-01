"""Read deals: projection precedence and bounds, the read-based
uncovered gap, the seed job's idempotency, and GET /deals/read.

Scenario (institution ut, one citing work w1, citing year 2023):
  Wissn    issn A 2018  issn rule (from_year 2010) beats the publisher rule
  Wpub     issn B 2019  publisher rule only
  Wsrc     issn C 2020  source rule, inside its from_year 2019
  Wsrcold  issn C 2015  source rule below its from_year: no match
  Wdj      issn D 2021  deal_journals fallback via the publishing deal
  Wend     lin P777     only the ended read deal matches: no match
  Wnone    lin P555     nothing matches
"""

import pytest
from jobs.seed_read_deals import seed_read_deals
from sqlalchemy import and_, func, select, text

from conftest import requires_db
from journal_browser.harvest import cited_works as cw_mod
from journal_browser.harvest.cited_works import _PROJECT_ROLLUP_SQL
from journal_browser.models import (
    CitedReferenceFact,
    CitedReferenceRollup,
    CitedWork,
    Deal,
    DealInstitution,
    DealJournal,
    HarvestRun,
    ReadDeal,
    ReadDealRule,
    Work,
    WorkIdentity,
    WorkReference,
)
from journal_browser.services.cited.filters import (
    CitedFilters,
    conditions,
    covered_need_condition,
    uncovered_need_condition,
)

ISSN_A, ISSN_B, ISSN_C, ISSN_D = "1111-1111", "2222-2222", "3333-3333", "4444-4444"
P_PUB, P_ENDED, P_NONE = "P1000000001", "P7770000001", "P5550000001"


async def _deals(db, ut) -> tuple[ReadDeal, ReadDeal, ReadDeal, ReadDeal]:
    """Read deals: issn+publisher winners, a bounded source rule, a
    deal_journals fallback, and one ended deal. Plus the publishing deal
    the fallback points at."""
    rd_issn = ReadDeal(
        institution_id=ut.id,
        key="issn-deal",
        name="ISSN Deal",
        kind="read_only",
        evidence="budget_list",
    )
    rd_pub = ReadDeal(
        institution_id=ut.id,
        key="pub-deal",
        name="Publisher Deal",
        kind="read_only",
        evidence="budget_list",
    )
    rd_src = ReadDeal(
        institution_id=ut.id,
        key="src-deal",
        name="Source Deal",
        kind="read_only",
        evidence="budget_list",
    )
    rd_dj = ReadDeal(
        institution_id=ut.id,
        key="dj-deal",
        name="Deal Journals",
        kind="read_publish",
        evidence="budget_list",
    )
    rd_ended = ReadDeal(
        institution_id=ut.id,
        key="ended",
        name="Ended Deal",
        kind="read_only",
        evidence="budget_list",
        end_year=2020,
    )
    db.add_all([rd_issn, rd_pub, rd_src, rd_dj, rd_ended])
    await db.flush()
    pub_deal = Deal(status="current", start_year=2020, end_year=2030)
    db.add(pub_deal)
    await db.flush()
    rd_dj.deal_id = pub_deal.id
    db.add(DealInstitution(deal_id=pub_deal.id, institution_id=ut.id))
    db.add(DealJournal(deal_id=pub_deal.id, issn=ISSN_D, issn_l=ISSN_D, source="jct"))
    db.add_all(
        [
            # issn beats publisher: both rules match the same work.
            ReadDealRule(read_deal_id=rd_issn.id, rule_type="issn", value=ISSN_A, from_year=2010),
            ReadDealRule(read_deal_id=rd_pub.id, rule_type="publisher", value=P_PUB),
            ReadDealRule(
                read_deal_id=rd_src.id, rule_type="source", value="S1000000001", from_year=2019
            ),
            ReadDealRule(read_deal_id=rd_dj.id, rule_type="deal_journals"),
            ReadDealRule(read_deal_id=rd_ended.id, rule_type="publisher", value=P_ENDED),
        ]
    )
    await db.commit()
    return rd_issn, rd_pub, rd_src, rd_dj


@requires_db
async def test_project_assigns_read_deal_id(db, institution_factory):
    ut = await institution_factory(code="ut")
    rd_issn, rd_pub, rd_src, rd_dj = await _deals(db, ut)

    run = HarvestRun(
        source="pure",
        entity_type="works",
        institution_id=ut.id,
        status="completed",
        config_fingerprint="test",
    )
    db.add(run)
    await db.flush()
    db.add(
        Work(
            institution_id=ut.id,
            pure_uuid="w1",
            title="Citing work",
            norm_title="citing work",
            year=2023,
            work_type="article",
            first_seen_run=run.id,
            last_seen_run=run.id,
        )
    )
    db.add(
        WorkIdentity(
            institution_id=ut.id,
            source="openalex",
            source_pk="W1",
            work_id="w1",
            matched_by="doi",
            status="confirmed",
        )
    )
    await db.flush()
    await cw_mod.seed(db, ut, 2020)

    def cited(w_id, issn, year, lineage):
        return CitedWork(
            w_id=w_id,
            status="ok",
            publication_year=year,
            work_type="article",
            source_type="journal",
            source_id="S1000000001" if w_id.startswith("Wsrc") else "S2000000002",
            journal_issn_l=issn,
            publisher_lineage=lineage,
            top_publisher_id=lineage[-1],
            is_retracted=False,
            is_paratext=False,
            oa_status="closed",
        )

    for w_id, issn, year, lineage in (
        ("Wissn", ISSN_A, 2018, ["P9999999999", P_PUB]),
        ("Wpub", ISSN_B, 2019, [P_PUB]),
        ("Wsrc", ISSN_C, 2020, [P_PUB]),
        ("Wsrcold", ISSN_C, 2015, [P_NONE]),
        ("Wdj", ISSN_D, 2021, [P_NONE]),
        ("Wend", ISSN_B, 2019, [P_ENDED]),
        ("Wnone", ISSN_B, 2019, [P_NONE]),
    ):
        db.add(cited(w_id, issn, year, lineage))
        db.add(WorkReference(institution_id=ut.id, pure_uuid="w1", cited_w_id=w_id))
    await db.commit()

    await cw_mod.project(db, ut)
    facts = {
        row.cited_w_id: row
        for row in (await db.execute(select(CitedReferenceFact))).scalars().all()
    }

    # Precedence: issn beats publisher on the same work.
    assert facts["Wissn"].read_deal_id == rd_issn.id
    assert facts["Wissn"].deal_id is None  # publishing deals unchanged
    assert facts["Wpub"].read_deal_id == rd_pub.id
    # Bounded source rule matches inside its window, never below it.
    assert facts["Wsrc"].read_deal_id == rd_src.id
    assert facts["Wsrcold"].read_deal_id is None
    # deal_journals fallback through the linked publishing deal.
    assert facts["Wdj"].read_deal_id == rd_dj.id
    # The ended read deal never matches.
    assert facts["Wend"].read_deal_id is None
    assert facts["Wnone"].read_deal_id is None

    rollups = (
        (
            await db.execute(
                select(CitedReferenceRollup).where(CitedReferenceRollup.read_deal_id.is_not(None))
            )
        )
        .scalars()
        .all()
    )
    assert {r.read_deal_id for r in rollups} == {rd_issn.id, rd_pub.id, rd_src.id, rd_dj.id}


@requires_db
async def test_uncovered_gap_uses_read_access(db, institution_factory):
    ut = await institution_factory(code="ut")
    rd = ReadDeal(
        institution_id=ut.id,
        key="rd",
        name="Read Deal",
        kind="read_only",
        evidence="budget_list",
    )
    db.add(rd)
    await db.flush()
    db.add(ReadDealRule(read_deal_id=rd.id, rule_type="issn", value=ISSN_A))

    # FK targets: the citing work and one publishing deal.
    run = HarvestRun(
        source="pure",
        entity_type="works",
        institution_id=ut.id,
        status="completed",
        config_fingerprint="test",
    )
    db.add(run)
    await db.flush()
    db.add(
        Work(
            institution_id=ut.id,
            pure_uuid="w1",
            title="Citing work",
            norm_title="citing work",
            year=2023,
            work_type="article",
            first_seen_run=run.id,
            last_seen_run=run.id,
        )
    )
    pub_deal = Deal(status="current", start_year=2020, end_year=2030)
    db.add(pub_deal)
    await db.flush()
    for cited_w in ("Wread", "Wclosed", "Wpubdeal"):
        db.add(
            CitedWork(
                w_id=cited_w,
                status="ok",
                publication_year=2018,
                work_type="article",
                is_retracted=False,
                is_paratext=False,
            )
        )
    await db.flush()

    def fact(cited_w, **kw):
        return CitedReferenceFact(
            institution_id=ut.id,
            pure_uuid="w1",
            cited_w_id=cited_w,
            citing_year=2023,
            cited_is_own=False,
            publication_year=2018,
            is_retracted=False,
            is_paratext=False,
            oa_status="closed",
            **kw,
        )

    db.add(fact("Wread", read_deal_id=rd.id))
    db.add(fact("Wclosed"))
    db.add(fact("Wpubdeal", deal_id=pub_deal.id))  # publishing deal is not read access
    await db.commit()

    filters = CitedFilters(year_range=(2020, 2025))
    conds = conditions(ut, filters)
    uncovered = await db.scalar(
        select(func.count())
        .select_from(CitedReferenceFact)
        .where(and_(*conds, uncovered_need_condition(filters)))
    )
    covered = await db.scalar(
        select(func.count())
        .select_from(CitedReferenceFact)
        .where(and_(*conds, covered_need_condition(filters)))
    )
    assert uncovered == 2  # the publishing-deal row stays uncovered
    assert covered == 1


@requires_db
async def test_read_deals_endpoint(db, institution_factory, client):
    ut = await institution_factory(code="ut")
    rd = ReadDeal(
        institution_id=ut.id,
        key="elsevier-read",
        name="Elsevier ScienceDirect",
        publisher_name="Elsevier",
        platform_url="https://sciencedirect.com/",
        kind="read_only",
        evidence="budget_list",
        evidence_note="budget list",
        summary="Read access.",
    )
    db.add(rd)
    await db.flush()
    db.add(
        ReadDealRule(
            read_deal_id=rd.id,
            rule_type="publisher",
            value="P2000000001",
            source_types=["journal"],
            note="all Elsevier",
        )
    )
    run = HarvestRun(
        source="pure",
        entity_type="works",
        institution_id=ut.id,
        status="completed",
        config_fingerprint="test",
    )
    db.add(run)
    await db.flush()
    from datetime import date

    last_complete = date.today().year - 1
    prev_complete = last_complete - 1
    db.add(
        Work(
            institution_id=ut.id,
            pure_uuid="w1",
            title="Citing work",
            norm_title="citing work",
            year=prev_complete,
            work_type="article",
            first_seen_run=run.id,
            last_seen_run=run.id,
        )
    )
    await db.flush()
    for cited_w in ("W1", "W2"):
        db.add(
            CitedWork(
                w_id=cited_w,
                status="ok",
                publication_year=2020,
                work_type="article",
                is_retracted=False,
                is_paratext=False,
            )
        )
    await db.flush()

    def fact(cited_w, year, oa_status):
        return CitedReferenceFact(
            institution_id=ut.id,
            pure_uuid="w1",
            cited_w_id=cited_w,
            citing_year=year,
            cited_is_own=False,
            publication_year=2020,
            read_deal_id=rd.id,
            is_retracted=False,
            is_paratext=False,
            oa_status=oa_status,
        )

    db.add(fact("W1", last_complete, "closed"))
    db.add(fact("W2", prev_complete, "gold"))
    await db.execute(
        text("DELETE FROM cited_reference_rollup WHERE institution_id = :iid"), {"iid": ut.id}
    )
    await db.execute(_PROJECT_ROLLUP_SQL, {"iid": ut.id})
    await db.commit()

    res = await client.get("/api/v1/ut/deals/read")
    assert res.status_code == 200
    rows = res.json()
    assert len(rows) == 1
    row = rows[0]
    assert row["key"] == "elsevier-read"
    assert row["publisher_name"] == "Elsevier"
    assert row["deal_publisher_name"] is None
    rule = row["rules"][0]
    assert rule["rule_type"] == "publisher"
    assert rule["value"] == "P2000000001"
    assert rule["label"] is None  # no cached publisher row, label stays None
    assert rule["source_types"] == ["journal"]
    assert row["references_read"] == 2  # 2023 and 2024, both clean
    assert row["closed_read"] == 1

    # Only the requesting institution's deals show up.
    other = await institution_factory(code="uu")
    db.add(
        ReadDeal(
            institution_id=other.id,
            key="uu-only",
            name="UU Deal",
            kind="read_only",
            evidence="manual",
        )
    )
    await db.commit()
    assert len((await client.get("/api/v1/ut/deals/read")).json()) == 1


@requires_db
async def test_seed_job_idempotent(db, institution_factory):
    await institution_factory(code="ut")
    spec = {
        "institution": "ut",
        "deals": [
            {
                "key": "ieee-iel",
                "name": "IEEE/IEL",
                "kind": "read_only",
                "evidence": "budget_list",
                "summary": "Full text of IEEE journals.",
                "rules": [{"type": "publisher", "value": P_NONE}],
            },
            {
                "key": "dropped",
                "name": "To Remove",
                "kind": "read_only",
                "evidence": "manual",
                "rules": [],
            },
        ],
    }
    first = await seed_read_deals(db, spec)
    assert first["kept"] == 2 and first["removed"] == []
    # The publisher id matches no cited_works row: a warning, not a failure.
    assert first["warnings"] == ["ieee-iel: publisher P5550000001 matches no cited_works row"]
    rows = (await db.execute(select(ReadDeal))).scalars().all()
    assert sorted(r.key for r in rows) == ["dropped", "ieee-iel"]
    rules = (await db.execute(select(ReadDealRule))).scalars().all()
    assert len(rules) == 1

    # Second run: same keys update in place, rules replaced wholesale.
    spec["deals"][0]["rules"] = [{"type": "issn", "value": ISSN_B}]
    second = await seed_read_deals(db, spec)
    assert second["kept"] == 2 and second["removed"] == []
    assert second["warnings"] == []
    rules = (await db.execute(select(ReadDealRule))).scalars().all()
    assert [(r.rule_type, r.value) for r in rules] == [("issn", ISSN_B)]

    # A key missing from the file is deleted.
    spec["deals"] = [spec["deals"][0]]
    third = await seed_read_deals(db, spec)
    assert third["removed"] == ["dropped"]
    rows = (await db.execute(select(ReadDeal))).scalars().all()
    assert [r.key for r in rows] == ["ieee-iel"]

    # Validation failures name the deal key.
    bad = {
        "institution": "ut",
        "deals": [{"key": "bad", "name": "X", "kind": "weird", "evidence": "manual"}],
    }
    with pytest.raises(ValueError, match="bad"):
        await seed_read_deals(db, bad)


@requires_db
async def test_works_row_read_deal_name(client, db, institution_factory, monkeypatch):
    """A works row with a read deal carries the deal's NAME, not its id
    (regression: the JSON row and the CSV once emitted read_deal_id)."""
    from journal_browser.config import reset_settings_cache

    monkeypatch.setenv("JB_ENABLE_CITED_WORKS", "true")
    reset_settings_cache()
    try:
        ut = await institution_factory(code="ut", data_window_start=2020)
        rd = ReadDeal(
            institution_id=ut.id,
            key="ieee-iel",
            name="IEEE/IEL Read",
            kind="read_only",
            evidence="budget_list",
        )
        db.add(rd)
        await db.flush()
        run = HarvestRun(
            source="pure",
            entity_type="works",
            institution_id=ut.id,
            status="completed",
            config_fingerprint="test",
        )
        db.add(run)
        await db.flush()
        db.add(
            Work(
                institution_id=ut.id,
                pure_uuid="w1",
                title="Citing work",
                norm_title="citing work",
                year=2023,
                work_type="article",
                first_seen_run=run.id,
                last_seen_run=run.id,
            )
        )
        await db.flush()
        db.add(
            CitedWork(
                w_id="Wread",
                status="ok",
                publication_year=2018,
                work_type="article",
                source_type="journal",
                journal_issn_l=ISSN_A,
                is_retracted=False,
                is_paratext=False,
            )
        )
        await db.flush()
        db.add(
            CitedReferenceFact(
                institution_id=ut.id,
                pure_uuid="w1",
                cited_w_id="Wread",
                citing_year=2023,
                cited_is_own=False,
                publication_year=2018,
                read_deal_id=rd.id,
                is_retracted=False,
                is_paratext=False,
                oa_status="closed",
            )
        )
        await db.commit()

        data = (await client.get("/api/v1/ut/cited/works")).json()
        row = data["rows"][0]
        assert row["read_deal_name"] == "IEEE/IEL Read"
        assert row["in_read"] is True

        csv = (await client.get("/api/v1/ut/cited/works.csv")).text
        assert ",IEEE/IEL Read,true," in csv
    finally:
        monkeypatch.undo()
        reset_settings_cache()
