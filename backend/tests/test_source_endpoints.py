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
        def __init__(self, mailto=None):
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
    # The sweep body: the run wrapper (harvest_openalex_funders' sibling)
    # adds harvest_runs bookkeeping this request-shape test does not need.
    await funders._openaire_funder_sweep(session=cast(Any, None))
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
        def __init__(self, mailto=None):
            self.research_products = FakeResearchProducts()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    class FakeIngest:
        def __init__(self, *a, **kw):
            pass

        async def start_run(self, *a, **kw):
            return 1

        async def finish_run(self, *a, **kw):
            return {}

        async def commit(self):
            return None

    import journal_browser.harvest.common as harvest_common

    monkeypatch.setattr(oa, "OpenAireClient", FakeClient)
    monkeypatch.setattr(oa, "IngestSession", FakeIngest)
    monkeypatch.setattr(harvest_common, "IngestSession", FakeIngest)
    institution = SimpleNamespace(code="ut", id="inst-1", openaire_org_id="05v2v1256")

    async def fake_execute(*a, **kw):
        return SimpleNamespace(all=lambda: [])

    async def fake_noop():
        return None

    session = SimpleNamespace(execute=fake_execute, commit=fake_noop, rollback=fake_noop)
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
                    "ec_________::EC::X": 99,  # co-funded foreign bucket -> filtered BEFORE [:10]
                    **{f"nwo_________::NWO::S{i:02d}": 1 for i in range(10)},
                }
            }

    class FakeClient:
        def __init__(self, mailto=None):
            self.projects = FakeProjects()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    inserted = []
    deleted = []

    def fake_pg_insert(model):
        def values(rows):
            inserted.extend(rows)
            return SimpleNamespace()

        return SimpleNamespace(values=values)

    async def fake_execute(stmt, *a, **kw):
        if "delete from" in str(stmt).lower():
            deleted.append(str(stmt))
            return SimpleNamespace()
        # Only NWO is in canon here, proving foreign buckets don't steal [:10] slots.
        return SimpleNamespace(all=lambda: [("NWO", "nwo_________::NWO")])

    session = SimpleNamespace(execute=fake_execute)

    async def fake_commit():
        return None

    session.commit = fake_commit
    monkeypatch.setattr(funders, "OpenAireClient", FakeClient)
    monkeypatch.setattr(funders, "pg_insert", fake_pg_insert)
    n = await funders.harvest_openaire_funder_streams(cast(Any, session))

    assert len(facet_calls) == 1
    fields, kwargs = facet_calls[0]
    assert fields == ("funding.level0.id",)
    assert kwargs["page_size"] == 1
    assert isinstance(kwargs["filters"], ProjectsFilters)
    assert kwargs["filters"].funding_funder_shortname == "NWO"

    assert len(deleted) == 1
    assert n == 10  # foreign EC::X did not consume one of the 10 NWO slots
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
        ("nwo_________::NWO::S05", 1, "S05"),
    ]
    assert all(r["funder_openaire_id"] == "nwo_________::NWO" for r in inserted)


@pytest.mark.asyncio
async def test_funder_streams_empty_raises_without_wiping(monkeypatch):
    from journal_browser.harvest.common import HarvestDataError

    class FakeProjects:
        async def facets(self, *fields, **kwargs):
            return {"funding.level0.id": {}}

    class FakeClient:
        def __init__(self, mailto=None):
            self.projects = FakeProjects()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    executed = []

    async def fake_execute(stmt, *a, **kw):
        executed.append(str(stmt))
        return SimpleNamespace(all=lambda: [("NWO", "nwo_________::NWO")])

    session = SimpleNamespace(execute=fake_execute)
    monkeypatch.setattr(funders, "OpenAireClient", FakeClient)
    with pytest.raises(HarvestDataError, match="zero streams returned"):
        await funders.harvest_openaire_funder_streams(cast(Any, session))
    assert not any("delete from" in s.lower() for s in executed)


def test_dbip_url_host():
    assert URL_TEMPLATE.startswith("https://download.db-ip.com/free/dbip-country-lite-")
