"""The warm pass and WarmSchedule (journal_browser/warm.py): a pass builds
the requests behind the default pages through the app's own routes, one
failing step does not stop the next, and a pass is due when a harvest wave
has finished rather than on a fixed clock."""

import asyncio
import importlib
import tempfile

import pytest

from conftest import requires_db
from journal_browser import warm
from journal_browser.config import reset_settings_cache
from journal_browser.main import app
from journal_browser.models import Author
from journal_browser.routers.cited import cited_filters
from journal_browser.services import cache
from journal_browser.services.cited.filters import last_complete_citing_year
from journal_browser.services.cited.summary import COVERAGE_TTL
from journal_browser.warm import WarmSchedule, warm_pass

SETTLE_S = 300.0
REFRESH_S = 6 * 3600.0
SUMMARY = "journal_browser.services.cited.summary"
REFERENCES = "journal_browser.services.cited.references"


def _schedule() -> WarmSchedule:
    return WarmSchedule(settle_s=SETTLE_S, refresh_s=REFRESH_S)


def test_first_pass_is_due_at_once() -> None:
    assert _schedule().due(0.0, 3) is True
    schedule = _schedule()
    assert schedule.due(0.0, None) is True
    assert schedule.is_periodic_refresh(None) is False
    schedule.done(1.0, None)
    assert schedule.due(2.0, None) is False
    assert schedule.is_periodic_refresh(None) is True
    assert schedule.due(1.0 + REFRESH_S, None) is True


def test_bump_is_due_once_the_epoch_has_stopped_moving() -> None:
    schedule = _schedule()
    assert schedule.due(1_000.0, 7) is True
    schedule.done(1_100.0, 7)
    assert schedule.due(1_200.0, 7) is False
    # Seen for the first time at 1210: the night may not be over.
    assert schedule.due(1_210.0, 8) is False
    assert schedule.due(1_509.0, 8) is False
    assert schedule.due(1_510.0, 8) is True
    schedule.done(1_600.0, 8)
    assert schedule.due(1_700.0, 8) is False


def test_second_bump_restarts_the_wait() -> None:
    schedule = _schedule()
    assert schedule.due(1_000.0, 7) is True
    schedule.done(1_100.0, 7)
    assert schedule.due(1_210.0, 8) is False
    assert schedule.due(1_400.0, 9) is False
    # 1510 is five minutes after the first bump only.
    assert schedule.due(1_509.0, 9) is False
    assert schedule.due(1_700.0, 9) is True


def test_bump_during_a_pass_is_followed_by_another_pass() -> None:
    schedule = _schedule()
    assert schedule.due(1_000.0, 7) is True
    # Epoch 8 arrived while the pass for 7 ran (until 1600).
    schedule.done(1_600.0, 7)
    assert schedule.due(1_630.0, 8) is False
    assert schedule.due(1_930.0, 8) is True


def test_pass_is_repeated_when_the_last_one_is_six_hours_old() -> None:
    schedule = _schedule()
    assert schedule.due(1_000.0, 7) is True
    schedule.done(1_100.0, 7)
    assert schedule.due(1_100.0 + REFRESH_S - 1, 7) is False
    assert schedule.due(1_100.0 + REFRESH_S, 7) is True


@pytest.fixture
async def ut(client, db, institution_factory, monkeypatch):
    """ut with one author and the cited-works flag on."""
    institution = await institution_factory(code="ut", data_window_start=2020)
    db.add(Author(institution_id=institution.id, pure_uuid="a1", name="A One", confirmed=True))
    await db.commit()
    monkeypatch.setenv("JB_ENABLE_CITED_WORKS", "true")
    reset_settings_cache()
    yield institution
    monkeypatch.undo()
    reset_settings_cache()


def _count_calls(monkeypatch, target: str) -> list[str]:
    """Count the calls of the function at `target`, which keeps running."""
    module_path, name = target.rsplit(".", 1)
    real = getattr(importlib.import_module(module_path), name)
    calls: list[str] = []

    async def _counting(*args, **kwargs):
        calls.append(target)
        return await real(*args, **kwargs)

    monkeypatch.setattr(importlib.import_module(module_path), name, _counting)
    return calls


def _recent() -> str:
    """The citing-years window the cited page opens with: the last three
    complete years."""
    complete = last_complete_citing_year()
    return f"{complete - 2}-{complete}"


#: What the /cited page requested from a browser with an empty cache and
#: no year lens, on the overview and on opening every tab and view, in both
#: counting units (recorded from the page on 2026-12-09).
PAGE_REQUESTS = (
    "cited?unit=references",
    "cited?cy={recent}&unit=references",
    "cited/scenario?cy={recent}&unit=references",
    "cited/publishers?cy={recent}&read=no&kind=serial&unit=references&sort=uncovered&dir=desc",
    "cited/agreements?cy={recent}&unit=references&dir=desc",
    "cited/oa-trend?axis=citing&rows=faculty",
    "cited/oa-trend?axis=citing&rows=institute",
    "cited/publishers?unit=references",
    "cited/publishers?unit=references&sort=uncovered&offset=0&limit=50",
    "cited/journals?unit=references&sort=uncovered&dir=desc&offset=0&limit=50",
    "cited/works?unit=references&sort=citing_works&dir=desc&offset=0&limit=50&fetched=true",
    "cited/coverage",
    "cited/citing-journals",
    "cited/citing?sort=year&dir=desc&offset=0&limit=50",
    "cited/trend?unit=references&series=top%3A5&measure=references",
    "cited/scenario?unit=references",
    "cited/age?unit=references",
    "cited?unit=cited",
    "cited?cy={recent}&unit=cited",
    "cited/scenario?cy={recent}&unit=cited",
    "cited/publishers?cy={recent}&read=no&kind=serial&unit=cited&sort=uncovered&dir=desc",
    "cited/agreements?cy={recent}&unit=cited&dir=desc",
    "cited/publishers?unit=cited",
    "cited/publishers?unit=cited&sort=uncovered&offset=0&limit=50",
    "cited/journals?unit=cited&sort=uncovered&dir=desc&offset=0&limit=50",
    "cited/trend?unit=cited&series=top%3A5&measure=references",
    "cited/scenario?unit=cited",
    "cited/age?unit=cited",
)


@requires_db
async def test_pass_builds_the_default_pages_before_the_first_visitor(client, ut) -> None:
    report = await warm_pass(app)

    assert report.institutions == ["ut"]
    assert report.failures == []
    assert report.steps > 20
    assert report.built[0] > 20
    # Every request of the page is then answered without a build.
    written = cache.inserted()
    for request in PAGE_REQUESTS:
        path = f"/api/v1/ut/{request.format(recent=_recent())}"
        response = await client.get(path)
        assert response.status_code == 200, path
    assert cache.inserted() == written


@requires_db
async def test_pass_follows_a_pinned_complete_year(client, ut, monkeypatch) -> None:
    """With `cited_complete_through_year` below the calendar, the pass
    warms the window that ends in the pinned year, and the summary answers
    for that window without a build."""
    monkeypatch.setenv("JB_CITED_COMPLETE_THROUGH_YEAR", "2023")
    reset_settings_cache()
    try:
        report = await warm_pass(app)
        assert report.failures == []
        builds = _count_calls(monkeypatch, f"{SUMMARY}._summary_rest")
        response = await client.get("/api/v1/ut/cited?cy=2021-2023&unit=references")
        assert response.status_code == 200
        assert builds == [], "the pinned window was not warm"
    finally:
        reset_settings_cache()


@requires_db
async def test_refused_request_does_not_stop_the_pass(client, ut, monkeypatch, caplog) -> None:
    builds = _count_calls(monkeypatch, f"{SUMMARY}._summary_rest")
    monkeypatch.setattr(
        warm,
        "_cited_requests",
        lambda recent: ["cited/missing", f"cited?cy={recent}&unit=references"],
    )

    with caplog.at_level("WARNING", logger="journal_browser.warm"):
        report = await warm_pass(app)

    assert report.failures == ["/api/v1/ut/cited/missing (404)"]
    # A request the app refuses is one warning line, without a traceback.
    assert [record.getMessage() for record in caplog.records] == [
        "snapshot warm: /api/v1/ut/cited/missing answered 404"
    ]
    assert not any(record.exc_info for record in caplog.records)
    builds.clear()
    response = await client.get(f"/api/v1/ut/cited?cy={_recent()}&unit=references")
    assert response.status_code == 200
    assert builds == []


@requires_db
async def test_failed_step_does_not_stop_the_pass(client, ut, monkeypatch, caplog) -> None:
    async def _broken(*args, **kwargs):
        raise RuntimeError("sources unavailable")

    monkeypatch.setattr(warm, "cocitation_sources", _broken)
    with caplog.at_level("WARNING", logger="journal_browser.warm"):
        report = await warm_pass(app)
    assert report.failures == ["/api/v1/ut/cited/cocitation sources"]
    # The steps after it ran.
    assert report.steps > 20
    # The failure is logged with its traceback.
    [record] = caplog.records
    assert record.getMessage() == "snapshot warm: /api/v1/ut/cited/cocitation sources failed"
    assert str(record.exc_info[1]) == "sources unavailable"


@requires_db
async def test_summary_answers_with_an_expired_coverage_block_and_rebuilds_it(
    client, ut, monkeypatch
) -> None:
    url = f"/api/v1/ut/cited?cy={_recent()}&unit=references"
    first = await client.get(url)
    assert first.status_code == 200
    key = ("cited_coverage", ut.id)
    stamp = cache.FACET_CACHE[key].stamp
    # Older than a coverage block lives, younger than the entries around it.
    cache.FACET_CACHE[key] = cache.FACET_CACHE[key]._replace(stamp=stamp - COVERAGE_TTL - 1)
    builds = _count_calls(monkeypatch, f"{SUMMARY}._coverage")

    response = await client.get(url)

    assert response.status_code == 200
    assert builds == [], "the answer did not wait for the coverage block"
    await asyncio.wait_for(asyncio.gather(*list(cache._rebuilds.values())), timeout=10)
    assert builds == [f"{SUMMARY}._coverage"]
    assert cache.FACET_CACHE[key][0] > stamp, "the rebuilt block replaced the old one"


@requires_db
@pytest.mark.parametrize("failure", ["rows", "sheet close"])
async def test_failed_workbook_leaves_no_file(db, ut, monkeypatch, tmp_path, failure) -> None:
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))

    async def _broken_rows(*args, **kwargs):
        raise RuntimeError("query failed")

    def _broken_close(self):
        raise RuntimeError("File size too large, try using force_zip64")

    if failure == "rows":
        monkeypatch.setattr(
            importlib.import_module(REFERENCES), "_stream_reference_rows", _broken_rows
        )
        message = "query failed"
    else:
        monkeypatch.setattr(
            importlib.import_module(REFERENCES)._XlsxWriter, "_finish_sheet", _broken_close
        )
        message = "File size too large"
    build = importlib.import_module(REFERENCES)._build_xlsx

    with pytest.raises(RuntimeError, match=message):
        await build(db, ut, cited_filters(institution=ut, cy=None), None)
    assert list(tmp_path.iterdir()) == []


@requires_db
async def test_request_id_logged_before_context_reset(client, ut, caplog) -> None:
    """RequestObservabilityMiddleware emits its access line while the
    request_id ContextVar is still active."""
    with caplog.at_level("INFO", logger="journal_browser.main"):
        resp = await client.get("/api/v1/healthz", headers={"x-request-id": "warm-check-1"})
    assert resp.status_code == 200
    assert resp.headers.get("x-request-id") == "warm-check-1"
    matching = [r for r in caplog.records if "/api/v1/healthz" in r.getMessage()]
    assert matching
    assert getattr(matching[-1], "request_id", None) == "warm-check-1"


@requires_db
async def test_warm_pass_resets_revalidating_contextvars(client, ut) -> None:
    cache._revalidating.set(False)
    cache._max_age_override.set(None)
    await warm_pass(app, max_age_s=60.0)
    assert cache._revalidating.get() is False
    assert cache._max_age_override.get() is None
