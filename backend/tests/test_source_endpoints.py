"""Live API filter names and download hosts that the harvests send."""

from types import SimpleNamespace
from typing import Any, cast

import pytest
from bibliofabric.openaire import ProjectsFilters, ResearchProductsFilters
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
        isinstance(call["filters"], ProjectsFilters)
        and call["filters"].funding_funder_shortname == code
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
    assert calls and isinstance(calls[0]["filters"], ResearchProductsFilters)
    assert calls[0]["filters"].organizations_id == "05v2v1256"


@pytest.mark.asyncio
async def test_funder_streams_uses_projects_facets_and_keeps_top_ten(monkeypatch):
    facet_calls = []

    class FakeProjects:
        async def facets(self, *fields, **kwargs):
            facet_calls.append((fields, kwargs))
            return {
                "funding.level0.id": {
                    "nwo_________::NWO::A": 5,
                    "nwo_________::NWO::C": 3,
                    "nwo_________::NWO::B": 3,  # tie with C, wins on level0_id
                    "nwo_________::NWO::D": 2,
                    "ec_________::EC::X": 99,  # funder not in the canon -> dropped
                    **{f"nwo_________::NWO::S{i:02d}": 1 for i in range(10)},
                }
            }

    class FakeClient:
        def __init__(self):
            self.projects = FakeProjects()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    inserted = []

    def fake_pg_insert(model):
        def values(rows):
            inserted.extend(rows)
            return SimpleNamespace()

        return SimpleNamespace(values=values)

    async def fake_execute(*a, **kw):
        # The known-funder select returns the NWO funder id.
        return SimpleNamespace(scalars=lambda: iter(["nwo_________::NWO"]))

    session = SimpleNamespace(execute=fake_execute)

    async def fake_commit():
        return None

    session.commit = fake_commit
    monkeypatch.setattr(funders, "OpenAireClient", FakeClient)
    monkeypatch.setattr(funders, "pg_insert", fake_pg_insert)
    n = await funders.harvest_openaire_funder_streams(cast(Any, session))

    assert len(facet_calls) == len(funders.OPENAIRE_FUNDER_CODES)
    fields, kwargs = facet_calls[0]
    assert fields == ("funding.level0.id",)
    assert kwargs["page_size"] == 1
    assert isinstance(kwargs["filters"], ProjectsFilters)
    assert kwargs["filters"].funding_funder_shortname == funders.OPENAIRE_FUNDER_CODES[0]

    assert n == 36  # 4 codes x (10 ranked - the unknown-funder bucket)
    assert [(r["level0_id"], r["n_projects"], r["name"]) for r in inserted] == [
        ("nwo_________::NWO::A", 5, "A"),
        ("nwo_________::NWO::B", 3, "B"),  # 3-3 tie sorted by level0_id
        ("nwo_________::NWO::C", 3, "C"),
        ("nwo_________::NWO::D", 2, "D"),
        ("nwo_________::NWO::S00", 1, "S00"),
        ("nwo_________::NWO::S01", 1, "S01"),
        ("nwo_________::NWO::S02", 1, "S02"),
        ("nwo_________::NWO::S03", 1, "S03"),
        ("nwo_________::NWO::S04", 1, "S04"),
    ] * 4  # the same recorded facet dict feeds every funder code
    assert all(r["funder_openaire_id"] == "nwo_________::NWO" for r in inserted)


def test_dbip_url_host():
    assert URL_TEMPLATE.startswith("https://download.db-ip.com/free/dbip-country-lite-")
