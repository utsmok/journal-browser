"""JB-15 part 2: the JCT /calculate second opinion.

Mapping of JCT verdicts to our three states, the jct_calculations cache,
the compliance endpoint's `jct` field (stored rows and cache-on-miss:
one live call at a time, none queued, no connection held during the
call, no retry within an hour of a failure), and the prefill sweep's due
selection, limiting and fail-fast."""

import asyncio

import pytest
from bibliofabric.jct import JctCalculation, JctRouteResult
from sqlalchemy import select

from journal_browser.models import JctCalculation as JctCalculationRow
from journal_browser.models import JiscFunder, Journal, JournalFlags
from journal_browser.services import jct_calculate
from journal_browser.services.compliance import load_compliance_inputs
from journal_browser.services.jct_calculate import (
    PREFILL_FUNDER_IDS,
    deep_link,
    get_second_opinion,
    overall_verdict,
    prefill_calculations,
    ror_id,
    route_status,
)

NWO = "netherlandsorganisationforscientificresearchnwo"

IMMEDIATE_CC_BY_POLICY = {
    "archiving_policy": {
        "requirement": "requires",
        "when": {"when": "on_publication"},
        "license": [{"license": "cc_by", "applies": "to_all"}],
    }
}


def jct_answer(compliant: bool | None = True) -> JctCalculation:
    """A canned /calculate body: fully_oa yes, the other routes no."""
    # Five routes: JCT's /calculate adds `hybrid` (no local counterpart)
    # on top of the four we mirror.
    return JctCalculation(
        compliant=compliant,
        results=[
            JctRouteResult(route="fully_oa", compliant="yes" if compliant else "no"),
            JctRouteResult(route="ta", compliant="no"),
            JctRouteResult(route="hybrid", compliant="yes" if compliant else "no"),
            JctRouteResult(route="self_archiving", compliant="no"),
            JctRouteResult(route="tj", compliant="no"),
        ],
    )


class FakeClient:
    """Duck-typed JctClient: records calls, returns one canned answer."""

    def __init__(self, fail: bool = False) -> None:
        self.calls: list[tuple[str, str, str | None]] = []
        self.fail = fail

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def calculate(self, *, issn: str, funder: str, ror: str | None = None):
        self.calls.append((issn, funder, ror))
        if self.fail:
            raise RuntimeError("jct down")
        return jct_answer()


@pytest.fixture(autouse=True)
def _no_remembered_failures():
    jct_calculate._failed.clear()
    yield
    jct_calculate._failed.clear()


def test_verdict_mapping():
    assert route_status("yes") == "compliant"
    assert route_status("no") == "non-compliant"
    assert route_status(None) == "cannot tell"
    assert route_status("unknown") == "cannot tell"
    assert overall_verdict(True) == "compliant"
    assert overall_verdict(False) == "non-compliant"
    assert overall_verdict(None) == "cannot tell"


def test_ror_and_deep_link():
    assert ror_id("https://ror.org/006hf6230") == "006hf6230"
    assert ror_id("006hf6230") == "006hf6230"
    assert ror_id(None) == ""
    assert deep_link("1234-5678", NWO, "006hf6230") == (
        "https://journalcheckertool.org/?issn=1234-5678&funder=" + NWO + "&ror=006hf6230"
    )
    assert "ror" not in deep_link("1234-5678", NWO, "")


async def test_store_and_read_roundtrip(db, institution_factory):
    inst = await institution_factory(code="ut")
    db.add(Journal(issn_l="1111-1111", title="J", search_text="J"))
    await db.flush()
    db.add(
        JctCalculationRow(
            issn_l="1111-1111",
            jct_funder=NWO,
            ror="test0001",
            raw={
                "results": [
                    {"route": "fully_oa", "compliant": "yes"},
                    {"route": "hybrid", "compliant": "no"},
                ]
            },
            compliant=True,
            verdict="compliant",
        )
    )
    await db.commit()
    out = await get_second_opinion(db, inst, "1111-1111", 459)
    assert out is not None
    assert out.verdict == "compliant"
    assert [route.route for route in out.routes] == ["fully_oa", "hybrid"]
    assert [route.status for route in out.routes] == ["compliant", "non-compliant"]
    assert "ror=test0001" in out.url
    # An unmapped funder never asks JCT.
    assert await get_second_opinion(db, inst, "1111-1111", 1397) is None


async def test_endpoint_jct_field(client, db, institution_factory):
    inst = await institution_factory(code="ut")
    db.add(Journal(issn_l="1111-1111", title="J", search_text="J"))
    db.add(
        JiscFunder(
            id=459,
            name="NWO",
            publications_policy=IMMEDIATE_CC_BY_POLICY,
        )
    )
    await db.flush()
    db.add(
        JctCalculationRow(
            issn_l="1111-1111",
            jct_funder=NWO,
            ror="test0001",
            raw={"results": [{"route": "fully_oa", "compliant": "yes"}]},
            compliant=True,
            verdict="compliant",
        )
    )
    await db.commit()
    res = await client.get(f"/api/v1/{inst.code}/journals/1111-1111/compliance?funder_id=459")
    assert res.status_code == 200
    body = res.json()
    assert body["jct"] is not None
    assert body["jct"]["verdict"] == "compliant"
    assert body["jct"]["routes"][0]["status"] == "compliant"
    assert NWO in body["jct"]["url"]


async def _journal_and_funder(db, inst) -> str:
    """One journal and one mapped funder; the compliance endpoint's url
    for that pair."""
    db.add(Journal(issn_l="1111-1111", title="J", search_text="J"))
    db.add(JiscFunder(id=459, name="NWO", publications_policy=IMMEDIATE_CC_BY_POLICY))
    await db.commit()
    return f"/api/v1/{inst.code}/journals/1111-1111/compliance?funder_id=459"


async def test_endpoint_concurrent_miss_answers_null_without_a_second_call(
    client, db, monkeypatch, institution_factory
):
    """While one request's live call runs, a second request for the same
    pair answers null at once: waiting would hold its connection."""
    url = await _journal_and_funder(db, await institution_factory(code="ut"))
    entered = asyncio.Event()
    release = asyncio.Event()

    class BlockingClient(FakeClient):
        async def calculate(self, **query):
            answer = await super().calculate(**query)
            entered.set()
            await release.wait()
            return answer

    fake = BlockingClient()
    monkeypatch.setattr(jct_calculate, "JctClient", lambda **kw: fake)
    first = asyncio.create_task(client.get(url))
    try:
        await entered.wait()
        second = await client.get(url)
        assert second.status_code == 200
        assert second.json()["jct"] is None
        assert len(fake.calls) == 1
    finally:
        release.set()
    done = await first
    assert done.json()["jct"]["verdict"] == "compliant"


async def test_endpoint_live_fetch_holds_no_connection_and_keeps_loaded_rows(
    client, db, db_engine, monkeypatch, institution_factory
):
    """The live call runs with no connection checked out: the request's
    session commits first, and the rows it loaded before stay usable."""
    url = await _journal_and_funder(db, await institution_factory(code="ut"))

    class PoolSpyClient(FakeClient):
        def __init__(self) -> None:
            super().__init__()
            self.checked_out: list[int] = []

        async def calculate(self, **query):
            self.checked_out.append(db_engine.pool.checkedout())
            return await super().calculate(**query)

    fake = PoolSpyClient()
    monkeypatch.setattr(jct_calculate, "JctClient", lambda **kw: fake)
    res = await client.get(url)
    assert res.status_code == 200
    body = res.json()
    assert body["jct"]["verdict"] == "compliant"
    # The funder was loaded before the commit that released the connection.
    assert body["funder_name"] == "NWO"
    assert fake.checked_out == [0]
    stored = (await db.execute(select(JctCalculationRow))).scalars().all()
    assert [row.verdict for row in stored] == ["compliant"]


async def test_endpoint_failed_fetch_answers_null_and_waits_an_hour(
    client, db, monkeypatch, institution_factory
):
    """A live call that times out answers null, frees the lock, and is not
    repeated for the same pair within the hour."""
    url = await _journal_and_funder(db, await institution_factory(code="ut"))
    monkeypatch.setattr(jct_calculate, "FETCH_TIMEOUT_S", 0.05)

    class HangingClient(FakeClient):
        async def calculate(self, **query):
            await super().calculate(**query)
            await asyncio.sleep(60)

    fake = HangingClient()
    monkeypatch.setattr(jct_calculate, "JctClient", lambda **kw: fake)
    for _ in range(2):
        res = await client.get(url)
        assert res.status_code == 200
        assert res.json()["jct"] is None
    assert len(fake.calls) == 1
    # An hour later the pair is tried again.
    (pair,) = jct_calculate._failed
    jct_calculate._failed[pair] -= jct_calculate.FAILED_RETRY_AFTER_S
    res = await client.get(url)
    assert res.json()["jct"] is None
    assert len(fake.calls) == 2


async def _seed_universe(db, institution, issns: list[str]) -> None:
    for issn in issns:
        db.add(Journal(issn_l=issn, title=f"J {issn}", search_text=f"J {issn}"))
    await db.flush()
    for issn in issns:
        db.add(JournalFlags(institution_id=institution.id, issn_l=issn, works_count=3))
    await db.commit()


async def test_prefill_fetches_due_pairs(db, institution_factory):
    inst = await institution_factory(code="ut")
    await _seed_universe(db, inst, ["1111-1111", "2222-2222"])
    db.add(
        JctCalculationRow(
            issn_l="1111-1111",
            jct_funder=NWO,
            ror="test0001",
            raw={},
            compliant=True,
            verdict="compliant",
        )
    )
    await db.commit()
    fake = FakeClient()
    stats = await prefill_calculations(db, inst, fake)
    # 2 journals x 2 funders = 4 pairs; the fresh NWO row is not due, so 3.
    assert stats["journals_universe"] == 2
    assert stats["fetches_due"] == 3
    assert stats["fetches_stored"] == 3
    assert len(fake.calls) == 3
    assert {funder for _, funder, _ in fake.calls} == {
        NWO,
        "europeancommissionhorizoneuropeframeworkprogramme",
    }
    assert all(ror == "test0001" for _, _, ror in fake.calls)


async def test_prefill_limit(db, institution_factory):
    inst = await institution_factory(code="ut")
    await _seed_universe(db, inst, ["1111-1111", "2222-2222"])
    fake = FakeClient()
    stats = await prefill_calculations(db, inst, fake, limit=1)
    assert stats["fetches_due"] == 1
    assert stats["fetches_stored"] == 1
    assert len(fake.calls) == 1


async def test_prefill_fail_fast(db, institution_factory):
    inst = await institution_factory(code="ut")
    await _seed_universe(db, inst, ["1111-1111"])
    fake = FakeClient(fail=True)
    with pytest.raises(RuntimeError, match="fetches errored"):
        await prefill_calculations(db, inst, fake)


async def test_crosscheck_reports_disagreement(db, institution_factory):
    from journal_browser.models import JiscFunder

    inst = await institution_factory(code="ut")
    db.add(Journal(issn_l="1111-1111", title="J", search_text="J"))
    await db.flush()
    db.add(JournalFlags(institution_id=inst.id, issn_l="1111-1111", works_count=3))
    db.add(
        JiscFunder(
            id=459,
            name="NWO",
            publications_policy=IMMEDIATE_CC_BY_POLICY,
        )
    )
    db.add(
        JctCalculationRow(
            issn_l="1111-1111",
            jct_funder=NWO,
            ror="test0001",
            raw={
                "results": [
                    {"route": "fully_oa", "compliant": "yes"},
                    {"route": "ta", "compliant": "no"},
                    {"route": "hybrid", "compliant": "no"},
                    {"route": "self_archiving", "compliant": "no"},
                    {"route": "tj", "compliant": "no"},
                ]
            },
            compliant=True,
            verdict="compliant",
        )
    )
    await db.commit()
    inputs = await load_compliance_inputs(db, inst.id, only_inst_works=True)
    report = await jct_calculate.compare_with_local(db, inst, (459,), inputs)
    assert report["pairs_compared"] == 1
    # The local engine cannot tell (text facts missing); JCT says compliant.
    assert report["overall_agree"] == 0
    assert report["agreement_rate"] == 0.0
    assert report["disagreements"][0]["issn_l"] == "1111-1111"
    assert report["verdict_counts"]["jct"]["compliant"] == 1


def test_prefill_funders_are_mapped():
    for funder_id in PREFILL_FUNDER_IDS:
        assert funder_id in jct_calculate.JCT_FUNDER_IDS
