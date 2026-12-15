"""log_request rows and the flush path."""

import pytest
from sqlalchemy import select

from journal_browser.models import MapperRequest
from journal_browser.services.mapper import requestlog


@pytest.fixture(autouse=True)
def _clean():
    requestlog.reset()
    yield
    requestlog.reset()


def _row(**overrides):
    row = {
        "project_id": "p-r",
        "source": "openalex",
        "method": "GET",
        "endpoint": "/works",
        "params": {"filter": "x"},
        "status": 200,
        "call_class": "filter",
        "cost_usd": 0.0001,
        "cache_hit": False,
        "credential": "server",
        "body": None,
    }
    row.update(overrides)
    return row


async def test_flush_writes_rows(db) -> None:
    requestlog.log_request(**_row())
    requestlog.log_request(
        **_row(
            endpoint="canon ask/openalex",
            params={"pids": 3},
            status=None,
            cache_hit=True,
        )
    )
    await requestlog.flush()
    rows = (await db.execute(select(MapperRequest))).scalars().all()
    assert len(rows) == 2
    by_endpoint = {r.endpoint: r for r in rows}
    direct = by_endpoint["/works"]
    assert direct.project_id == "p-r"
    assert direct.call_class == "filter"
    assert float(direct.cost_usd) == pytest.approx(0.0001)
    assert direct.status == 200
    assert direct.cache_hit is False
    assert direct.source == "openalex"
    ask = by_endpoint["canon ask/openalex"]
    assert ask.cache_hit is True
    assert ask.status is None
    # The queue drained; a second flush writes nothing.
    await requestlog.flush()
    rows = (await db.execute(select(MapperRequest))).scalars().all()
    assert len(rows) == 2


def test_reset_drops_queue() -> None:
    requestlog.log_request(**_row(project_id=None))
    requestlog.reset()
    # Nothing persisted after reset: flush finds an empty queue.
    assert len(requestlog._queue) == 0
