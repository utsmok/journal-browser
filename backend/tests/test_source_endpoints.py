"""Live API filter names and download hosts that the harvests send."""

from types import SimpleNamespace
from typing import Any, cast

import pytest
from jobs.enrich_usage_geo import URL_TEMPLATE

import journal_browser.harvest.funders as funders
import journal_browser.harvest.openaire as oa


def _funder(code: str = "xt-e9c0d5ee"):
    return SimpleNamespace(
        id=code,
        name="Example Funder",
        shortname="EX",
        jurisdiction=SimpleNamespace(code="NL"),
        pid=None,
        model_dump=lambda: {"id": code},
    )


@pytest.mark.asyncio
async def test_funder_harvest_sends_live_shortname_filter(monkeypatch):
    calls = []

    class FakeProjects:
        async def search(self, **kwargs):
            calls.append(kwargs)
            return SimpleNamespace(
                results=[SimpleNamespace(fundings=[], funding=SimpleNamespace(funder=_funder()))]
            )

    class FakeClient:
        def __init__(self):
            self.projects = FakeProjects()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    async def fake_upsert(session, model, pk, rows):
        return len(rows)

    async def fake_links(session):
        return 0

    async def fake_streams(session):
        return 0

    monkeypatch.setattr(funders, "OpenAireClient", FakeClient)
    monkeypatch.setattr(funders, "_upsert", fake_upsert)
    monkeypatch.setattr(funders, "refresh_funder_links", fake_links)
    monkeypatch.setattr(funders, "harvest_openaire_funder_streams", fake_streams)
    await funders.harvest_openaire_funders(session=cast(Any, None))
    assert len(calls) == len(funders.OPENAIRE_FUNDER_CODES)
    assert all(
        call["filters"] == {"funding.funder.shortname": code}
        for call, code in zip(calls, funders.OPENAIRE_FUNDER_CODES, strict=True)
    )


@pytest.mark.asyncio
async def test_openaire_work_harvest_sends_live_org_filter(monkeypatch):
    calls = []

    async def fake_iterate(**kwargs):
        calls.append(kwargs)
        return
        yield  # pragma: no cover - makes this an async generator

    class FakeResearchProducts:
        iterate = staticmethod(fake_iterate)

    class FakeClient:
        def __init__(self):
            self.research_products = FakeResearchProducts()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    class FakeIngest:
        def __init__(self, *a, **kw):
            pass

        async def start_run(self, *a, **kw):
            return None

        async def finish_run(self, *a, **kw):
            return {}

        async def commit(self):
            return None

    monkeypatch.setattr(oa, "OpenAireClient", FakeClient)
    monkeypatch.setattr(oa, "IngestSession", FakeIngest)
    institution = SimpleNamespace(code="ut", id="inst-1", openaire_org_id="05v2v1256")

    async def fake_execute(*a, **kw):
        return SimpleNamespace(all=lambda: [])

    session = SimpleNamespace(execute=fake_execute)
    # Stop after the filter dict is captured: the fake iterate yields nothing.
    await oa.harvest_openaire_products(cast(Any, session), institution)
    assert calls and calls[0]["filters"] == {"organizations.id": "05v2v1256"}


def test_dbip_url_host():
    assert URL_TEMPLATE.startswith("https://download.db-ip.com/free/dbip-country-lite-")
