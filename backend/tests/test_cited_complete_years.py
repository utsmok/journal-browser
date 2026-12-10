"""Complete citing years (docs/plans/cited-works-v2.md, addendum section 3):
without `partial` every /cited endpoint counts up to the last complete
year, the summary reports it in `year_range.complete_max`, and averages
and axes never move above it. Case 10 (the warm pass follows a pin) is
`test_pass_follows_a_pinned_complete_year` in `test_warm.py`.
"""

from datetime import date

from conftest import requires_db
from journal_browser.config import get_settings, reset_settings_cache
from journal_browser.services.cache import FACET_CACHE
from test_cited_api import _cited, _fact, _rebuild_rollup, cited_api  # noqa: F401
from test_cited_oa_trend import THIS_YEAR, _add_work, _get, _refs_for_work


async def _seed(db, ut, pure: str, year: int) -> None:
    """One citing work with one gold reference to a fresh cited work."""
    await _add_work(db, ut, pure, year)
    w = f"W5{pure[1:]}"
    db.add(_cited(w, oa_status="gold", publication_year=year - 2))
    await db.flush()
    db.add(_fact(ut.id, pure, w, year, year - 2, oa_status="gold"))
    await db.flush()


async def _sum(client, **params) -> dict:
    q = "&".join(f"{k}={v}" for k, v in params.items())
    path = "/api/v1/ut/cited" + (f"?{q}" if q else "")
    return (await client.get(path)).json()


@requires_db
async def test_default_counts_up_to_the_last_complete_year(cited_api, client, db):  # noqa: F811
    """Case 1: without parameters, the fact in THIS_YEAR stays out and
    the fact in THIS_YEAR - 1 counts."""
    ut = cited_api
    await _seed(db, ut, "wc1", THIS_YEAR - 1)
    await _seed(db, ut, "wc0", THIS_YEAR)
    await _rebuild_rollup(db, ut.id)
    await db.commit()
    FACET_CACHE.clear()
    data = await _sum(client)
    assert data["totals"]["count"] == 7  # 6 scenario facts + wc1
    assert data["year_range"]["complete_max"] == THIS_YEAR - 1


@requires_db
async def test_partial_counts_the_current_year(cited_api, client, db):  # noqa: F811
    """Case 2: with partial=true the fact in THIS_YEAR counts."""
    ut = cited_api
    await _seed(db, ut, "wc1", THIS_YEAR - 1)
    await _seed(db, ut, "wc0", THIS_YEAR)
    await _rebuild_rollup(db, ut.id)
    await db.commit()
    FACET_CACHE.clear()
    data = await _sum(client, partial="true")
    assert data["totals"]["count"] == 8


@requires_db
async def test_explicit_range_is_cut_at_the_last_complete_year(cited_api, client, db):  # noqa: F811
    """Cases 3 and 4: cy=2020-THIS_YEAR without partial counts up to
    THIS_YEAR - 1, and cy=THIS_YEAR alone selects nothing."""
    ut = cited_api
    await _seed(db, ut, "wc1", THIS_YEAR - 1)
    await _seed(db, ut, "wc0", THIS_YEAR)
    await _rebuild_rollup(db, ut.id)
    await db.commit()
    FACET_CACHE.clear()
    data = await _sum(client, cy=f"2020-{THIS_YEAR}")
    assert data["totals"]["count"] == 7
    data = await _sum(client, cy=str(THIS_YEAR))
    assert data["totals"]["count"] == 0


@requires_db
async def test_setting_pins_the_last_complete_year(cited_api, client, db, monkeypatch):  # noqa: F811
    """Case 5: a setting below the previous calendar year lowers
    complete_max and the counted range."""
    ut = cited_api
    await _seed(db, ut, "wc1", THIS_YEAR - 1)
    await _rebuild_rollup(db, ut.id)
    await db.commit()
    FACET_CACHE.clear()
    monkeypatch.setenv("JB_CITED_COMPLETE_THROUGH_YEAR", str(THIS_YEAR - 2))
    reset_settings_cache()
    try:
        data = await _sum(client)
        assert data["totals"]["count"] == 6  # the scenario facts only
        assert data["year_range"]["complete_max"] == THIS_YEAR - 2
    finally:
        reset_settings_cache()


@requires_db
async def test_setting_above_the_previous_year_is_ignored(cited_api, client, monkeypatch):  # noqa: F811
    """Case 6: a pin at the current calendar year changes nothing; the
    current year is never complete."""
    monkeypatch.setenv("JB_CITED_COMPLETE_THROUGH_YEAR", str(THIS_YEAR))
    reset_settings_cache()
    try:
        data = await _sum(client)
        assert data["year_range"]["complete_max"] == THIS_YEAR - 1
    finally:
        reset_settings_cache()


@requires_db
async def test_complete_max_survives_an_empty_selection(cited_api, client, monkeypatch):  # noqa: F811
    """Case 7: the summary carries complete_max also when the selection
    itself is empty."""
    monkeypatch.delenv("JB_CITED_COMPLETE_THROUGH_YEAR", raising=False)
    reset_settings_cache()
    data = await _sum(client, kind="serial")
    assert data["totals"]["count"] == 0
    assert data["year_range"]["complete_max"] == date.today().year - 1


@requires_db
async def test_oa_trend_published_axis_ends_at_the_last_complete_year(cited_api, client, db):  # noqa: F811
    """Case 8 (published half): with partial=true the series counts the
    current citing year, but the published axis still ends at
    THIS_YEAR - 1. The averages' half is
    test_oa_trend_first_last_exclude_current_year."""
    ut = cited_api
    await _refs_for_work(db, ut, "wp1", THIS_YEAR - 1, 2, oa_status="gold", pub_year=2010)
    await _refs_for_work(db, ut, "wp0", THIS_YEAR, 1, oa_status="gold", pub_year=THIS_YEAR)
    await _rebuild_rollup(db, ut.id)
    await db.commit()
    FACET_CACHE.clear()
    data = await _get(client, axis="published", partial="true")
    assert THIS_YEAR not in data["years"]
    assert THIS_YEAR not in [p["year"] for p in data["series"]]
    # 5 dated scenario references (publications 2010, 2015 and 2018; C4 has
    # publication_year=None) plus the two 2010 references above; the THIS_YEAR
    # publication drops out of both years and series.
    assert sum(p["references"] for p in data["series"]) == 7

    # Without partial, an ahead-of-print THIS_YEAR publication cited in THIS_YEAR - 1
    # still stays out of both years and series.
    await _refs_for_work(
        db, ut, "wp_ahead", THIS_YEAR - 1, 1, oa_status="closed", pub_year=THIS_YEAR
    )
    await db.commit()
    FACET_CACHE.clear()
    data_default = await _get(client, axis="published")
    assert THIS_YEAR not in data_default["years"]
    assert THIS_YEAR not in [p["year"] for p in data_default["series"]]
    assert sum(p["references"] for p in data_default["series"]) == 7


@requires_db
async def test_heatmap_x_years_end_at_the_last_publication_year(cited_api, client, db):  # noqa: F811
    """Case 9: the heatmap axis ends at the last publication year with
    references, not at the current calendar year."""
    ut = cited_api
    await db.commit()  # the scenario's rows are visible to the request
    FACET_CACHE.clear()
    data = (await client.get("/api/v1/ut/cited/age")).json()
    # The scenario cites publications from 2010, 2015 and 2018.
    assert data["heatmap"]["x_years"][-1] == 2018

    await _refs_for_work(db, ut, "wh1", THIS_YEAR - 1, 1, oa_status="gold", pub_year=2024)
    await _rebuild_rollup(db, ut.id)
    await db.commit()
    FACET_CACHE.clear()
    data = (await client.get("/api/v1/ut/cited/age")).json()
    assert data["heatmap"]["x_years"][-1] == 2024


@requires_db
async def test_partial_default_window_starts_at_the_configured_first_year(client, monkeypatch):
    """The partial default runs from cited_works_from_year to the current
    calendar year, the pinned shape of resolve_citing_years. DB-backed so
    the app settings cache starts from the test environment."""
    monkeypatch.setenv("JB_CITED_WORKS_FROM_YEAR", "2015")
    reset_settings_cache()
    try:
        assert get_settings().cited_works_from_year == 2015
        from journal_browser.services.cited.filters import resolve_citing_years

        lo, hi = resolve_citing_years(None, partial=True)
        assert (lo, hi) == (2015, date.today().year)
        lo, hi = resolve_citing_years(None, partial=False)
        assert (lo, hi) == (2015, date.today().year - 1)
    finally:
        reset_settings_cache()
