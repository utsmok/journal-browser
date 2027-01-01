"""/cited/oa-trend: the open-access trend series and its rows.

Covers the addendum in docs/plans/cited-works-v2.md: shares divide by
known references, reliance per read agreement, the 30-known-reference
floor, first/last averages that leave out the current year, the
published axis with `earlier`, and unit rows that never multiply."""

from datetime import date

from sqlalchemy import select, text

from conftest import requires_db
from journal_browser.models import (
    CitedWorkUnit,
    HarvestRun,
    ReadDeal,
    ReadDealRule,
    Work,
)
from journal_browser.services.cache import FACET_CACHE
from test_cited_api import (  # noqa: F401
    P1,
    P2,
    _cited,
    _fact,
    _rebuild_rollup,
    cited_api,
)

THIS_YEAR = date.today().year


async def _run_id(db) -> int:
    return (await db.execute(select(HarvestRun.id).limit(1))).scalar_one()


async def _add_work(db, ut, pure: str, year: int) -> None:
    rid = await _run_id(db)
    db.add(
        Work(
            institution_id=ut.id,
            pure_uuid=pure,
            title=f"Citing {pure}",
            norm_title=f"citing {pure}",
            year=year,
            work_type="article",
            first_seen_run=rid,
            last_seen_run=rid,
        )
    )
    await db.flush()


async def _refs_for_work(db, ut, pure: str, year: int, n: int, **fact_kw) -> None:
    """One new citing work with n references to fresh cited works."""
    await _add_work(db, ut, pure, year)
    for i in range(n):
        w = f"W7{pure[1:]}{i:03d}"
        db.add(_cited(w, **fact_kw.pop("cited_kw", {})))
        await db.flush()
        db.add(_fact(ut.id, pure, w, year, **fact_kw))
    await db.flush()


async def _get(client, **params) -> dict:
    q = "&".join(f"{k}={v}" for k, v in params.items())
    path = "/api/v1/ut/cited/oa-trend" + (f"?{q}" if q else "")
    return (await client.get(path)).json()


@requires_db
async def test_oa_trend_series_and_floor(cited_api, client):  # noqa: F811
    """Series counts by citing year from the rollup; shares in the rows
    stay null while a row-year has fewer than 30 known references."""
    FACET_CACHE.clear()
    data = await _get(client)
    assert data["axis"] == "citing"
    assert data["earlier"] == 0
    by_year = {p["year"]: p for p in data["series"]}
    assert by_year[2021]["references"] == 4
    assert by_year[2021]["known"] == 4
    assert by_year[2021]["oa"]["gold"] == 1
    assert by_year[2021]["oa"]["closed"] == 3
    assert by_year[2021]["needs_read"] == 0
    assert by_year[2021]["needs_uncovered"] == 3
    assert by_year[2022]["references"] == 2
    assert by_year[2022]["oa"]["green"] == 1
    assert by_year[2022]["needs_uncovered"] == 0
    # Rows rank by references; Science covers w1 and w3 (4 references).
    assert [(r["key"], r["references"]) for r in data["rows"]] == [
        ("Science", 4),
        ("Health", 2),
    ]
    sci = data["rows"][0]
    assert all(v is None for v in sci["open_share"])
    assert all(v is None for v in sci["reliance"])
    assert sci["open_first"] is None and sci["reliance_last"] is None


@requires_db
async def test_oa_trend_publisher_rows_rollup(cited_api, client, db):  # noqa: F811
    """Publisher rows ride the rollup on the citing axis; the no-publisher
    reference lands in its own row."""
    await db.execute(
        text(
            "UPDATE cited_reference_facts SET top_publisher_name = 'Alpha Publishers' "
            "WHERE top_publisher_id = :p1"
        ),
        {"p1": P1},
    )
    await _rebuild_rollup(db, cited_api.id)
    await db.commit()
    FACET_CACHE.clear()
    data = await _get(client, rows="publisher")
    assert [(r["key"], r["references"]) for r in data["rows"]] == [
        (P1, 3),
        (P2, 2),
        ("none", 1),
    ]
    assert data["rows"][0]["name"] == "Alpha Publishers"
    assert data["rows"][-1]["name"] is None


@requires_db
async def test_oa_trend_reliance_rows_agreement(cited_api, client, db):  # noqa: F811
    """For rows=agreement the references are the ones the agreement
    covers, and the series splits the needs-access references into read
    and uncovered."""
    ut = cited_api
    rd = ReadDeal(
        institution_id=ut.id,
        key="oa-deal",
        name="OA Deal",
        kind="read_only",
        evidence="budget_list",
    )
    db.add(rd)
    await db.flush()
    db.add(ReadDealRule(read_deal_id=rd.id, rule_type="issn", value="2222-2222"))
    # The two closed Journal B references (C2) get the deal; the own C4
    # reference stays uncovered.
    await db.execute(
        text(
            "UPDATE cited_reference_facts SET read_deal_id = :rd "
            "WHERE oa_status = 'closed' AND journal_issn_l = '2222-2222'"
        ),
        {"rd": rd.id},
    )
    await _rebuild_rollup(db, ut.id)
    await db.commit()
    FACET_CACHE.clear()
    data = await _get(client, rows="agreement")
    row = data["rows"][0]
    assert (row["key"], row["name"], row["references"]) == (str(rd.id), "OA Deal", 2)
    by_year = {p["year"]: p for p in data["series"]}
    assert by_year[2021]["needs_read"] == 2
    assert by_year[2021]["needs_uncovered"] == 1
    assert by_year[2022]["needs_read"] == 0


@requires_db
async def test_oa_trend_floor_at_30_known(cited_api, client, db):  # noqa: F811
    """A row-year with exactly 30 known references shares, 29 stays null."""
    ut = cited_api
    year = THIS_YEAR - 2
    await _refs_for_work(db, ut, "wf29", year, 29, oa_status="gold")
    await _refs_for_work(db, ut, "wf30", year, 30, oa_status="gold")
    db.add_all(
        [
            CitedWorkUnit(institution_id=ut.id, pure_uuid="wf29", level="faculty", unit="Floor29"),
            CitedWorkUnit(institution_id=ut.id, pure_uuid="wf30", level="faculty", unit="Floor30"),
        ]
    )
    await db.commit()
    await _rebuild_rollup(db, ut.id)
    await db.commit()
    FACET_CACHE.clear()
    data = await _get(client)
    rows = {r["key"]: r for r in data["rows"]}
    i = data["years"].index(year)
    assert rows["Floor30"]["open_share"][i] == 1.0
    assert rows["Floor30"]["reliance"][i] == 0.0
    assert rows["Floor29"]["open_share"][i] is None
    assert rows["Floor29"]["reliance"][i] is None


@requires_db
async def test_oa_trend_first_last_exclude_current_year(cited_api, client, db):  # noqa: F811
    """*_first and *_last average the first and last two complete years;
    the current year's data never moves them."""
    ut = cited_api
    rd = ReadDeal(
        institution_id=ut.id,
        key="trend-deal",
        name="Trend Deal",
        kind="read_only",
        evidence="budget_list",
    )
    db.add(rd)
    await db.flush()
    db.add(ReadDealRule(read_deal_id=rd.id, rule_type="issn", value="7777-7777"))
    # First two complete years of the cited_api fixture (2021, 2022) give
    # reliance 1 then 0 (avg 0.5); the last two complete years give 1 and 1
    # (avg 1.0); the current year is 0 and must not move either average.
    await _refs_for_work(db, ut, "wtx", 2021, 30, oa_status="closed", journal_issn_l="7777-7777")
    for suffix, year, oa in (
        ("a", 2022, "gold"),
        ("b", THIS_YEAR - 2, "closed"),
        ("c", THIS_YEAR - 1, "closed"),
    ):
        await _refs_for_work(
            db, ut, f"wt{suffix}", year, 30, oa_status=oa, journal_issn_l="7777-7777"
        )
    # Current year: 30 gold references whose reliance is 0, opposite to
    # the last two complete years.
    await _refs_for_work(db, ut, "wtcur", THIS_YEAR, 30, oa_status="gold")
    db.add(CitedWorkUnit(institution_id=ut.id, pure_uuid="wtx", level="faculty", unit="Trend Fac"))
    db.add(CitedWorkUnit(institution_id=ut.id, pure_uuid="wta", level="faculty", unit="Trend Fac"))
    db.add(CitedWorkUnit(institution_id=ut.id, pure_uuid="wtb", level="faculty", unit="Trend Fac"))
    db.add(CitedWorkUnit(institution_id=ut.id, pure_uuid="wtc", level="faculty", unit="Trend Fac"))
    db.add(
        CitedWorkUnit(institution_id=ut.id, pure_uuid="wtcur", level="faculty", unit="Trend Fac")
    )
    await db.commit()
    await db.execute(
        text(
            "UPDATE cited_reference_facts SET read_deal_id = :rd WHERE journal_issn_l = '7777-7777'"
        ),
        {"rd": rd.id},
    )
    await _rebuild_rollup(db, ut.id)
    await db.commit()
    FACET_CACHE.clear()
    # partial=true counts the current year too; the *_first/*_last
    # averages must still leave it out.
    data = await _get(client, partial="true")
    row = next(r for r in data["rows"] if r["key"] == "Trend Fac")
    # complete years: reliance 0, 1, 1; the current year (0) is left out.
    assert row["reliance_first"] == 0.5
    assert row["reliance_last"] == 1.0
    assert row["open_last"] == 0.0


@requires_db
async def test_oa_trend_published_axis_earlier(cited_api, client, db):  # noqa: F811
    """The published axis groups by the cited work's publication year from
    1990 and counts older references in `earlier`."""
    ut = cited_api
    await _refs_for_work(db, ut, "wp85", 2021, 2, oa_status="gold", pub_year=1985)
    await _refs_for_work(db, ut, "wp90", 2021, 1, oa_status="gold", pub_year=1990)
    await _refs_for_work(db, ut, "wp94", 2022, 1, oa_status="green", pub_year=1994)
    await db.commit()
    await _rebuild_rollup(db, ut.id)
    await db.commit()
    FACET_CACHE.clear()
    data = await _get(client, axis="published")
    assert data["axis"] == "published"
    assert data["earlier"] == 2
    assert 1985 not in data["years"]
    by_year = {p["year"]: p for p in data["series"]}
    assert by_year[1990]["references"] == 1
    assert by_year[1994]["references"] == 1


@requires_db
async def test_oa_trend_unit_rows_not_multiplied(cited_api, client, db):  # noqa: F811
    """A citing work with two faculty units counts once per unit row, and
    the whole-population series keeps its total."""
    ut = cited_api
    db.add(CitedWorkUnit(institution_id=ut.id, pure_uuid="w1", level="faculty", unit="Second Fac"))
    await db.commit()
    FACET_CACHE.clear()
    data = await _get(client)
    rows = {r["key"]: r for r in data["rows"]}
    assert rows["Science"]["references"] == 4
    assert rows["Second Fac"]["references"] == 2
    assert sum(p["references"] for p in data["series"]) == 6


@requires_db
async def test_agreements_unit_cited_authors_and_oa_only(cited_api, client, db):  # noqa: F811
    """Agreements with unit=cited never double-counts a cited work across
    years; unit=authors succeeds on agreements and scenario; oa=gold keeps
    the agreement's publisher OA stats."""
    ut = cited_api
    rd = ReadDeal(
        institution_id=ut.id,
        key="p1-deal",
        name="P1 Deal",
        kind="read_only",
        evidence="budget_list",
    )
    db.add(rd)
    await db.flush()
    await db.execute(
        text(
            "UPDATE cited_reference_facts SET read_deal_id = :rd "
            "WHERE top_publisher_id = 'P1111111111'"
        ),
        {"rd": rd.id},
    )
    await _rebuild_rollup(db, ut.id)
    await db.commit()
    FACET_CACHE.clear()

    # C1 (gold) is cited in both 2021 (w1) and 2022 (w2); C3 (green) in 2022.
    # Unique cited works for P1 across 2021-2022 is 2 (not 3).
    agr = (await client.get("/api/v1/ut/cited/agreements?cy=2021-2022&unit=cited")).json()
    row = next(r for r in agr["rows"] if r["name"] == "P1 Deal")
    assert row["publisher_references"] == 2
    assert row["open_references"] == 2

    # unit=authors succeeds on both /agreements and /scenario.
    agr_auth = await client.get("/api/v1/ut/cited/agreements?cy=2021-2022&unit=authors")
    assert agr_auth.status_code == 200
    scen_auth = await client.get("/api/v1/ut/cited/scenario?cy=2021-2022&unit=authors")
    assert scen_auth.status_code == 200

    # With oa=gold (0 closed/needs-access references), publisher_id and OA
    # counts still resolve.
    agr_gold = (await client.get("/api/v1/ut/cited/agreements?cy=2021-2022&oa=gold")).json()
    gold_row = next(r for r in agr_gold["rows"] if r["name"] == "P1 Deal")
    assert gold_row["publisher_id"] == "P1111111111"
    assert gold_row["open_references"] >= 1


@requires_db
async def test_none_sentinel_filters_return_null_rows(cited_api, client):  # noqa: F811
    """pub=none and src=none match rows with NULL top_publisher_id / source_id."""
    FACET_CACHE.clear()
    by_pub = (await client.get("/api/v1/ut/cited?pub=none")).json()
    assert by_pub["totals"]["count"] == 1  # C4 has top_publisher_id=None
    by_src = (await client.get("/api/v1/ut/cited?src=none")).json()
    assert by_src["totals"]["count"] == 1  # C4 has source_id=None
