"""Harvest machinery outcomes: paced singletons, source health, issn_map
pruning, journal-flag refresh, journal-citations gating, and bootstrap
auto-mode progress. Replaces test_paced_gets.py, test_source_health.py,
test_issn_map_prune.py, test_flags_prune.py, test_scaffolds.py and
test_bootstrap_auto.py."""

import asyncio
import importlib.util
import sys
import types
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
from bibliofabric.exceptions import APIError, NotFoundError
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker

from conftest import journal_factory, requires_db
from journal_browser.config import get_settings, reset_settings_cache
from journal_browser.harvest.common import paced_single_gets
from journal_browser.harvest.denorm import refresh_deal_flags, refresh_institution_stats
from journal_browser.harvest.follow import set_watermark
from journal_browser.harvest.journal_citations import cited_by_institution
from journal_browser.harvest.openalex_journals import prune_orphan_issn_map
from journal_browser.models import HarvestState, Institution, IssnMap, Journal
from journal_browser.models.journals import JOURNALS_INGEST_SEQ
from journal_browser.services import source_health


def _api_error(status: int) -> APIError:
    cls = NotFoundError if status == 404 else APIError
    return cls(
        f"status {status}",
        response=httpx.Response(status_code=status, request=httpx.Request("GET", "https://x.test")),
    )


async def test_paced_gets_isolation_and_all_failed():
    async def get(iid: str):
        if iid == "gone":
            raise _api_error(404)  # 404 is an isolated miss, not a failure
        if iid == "bad":
            raise _api_error(500)
        return {"id": iid}

    out, failed = await paced_single_gets(get, ["gone", "bad", "here"])
    assert out == {"gone": None, "bad": None, "here": {"id": "here"}}
    assert set(failed) == {"bad"} and isinstance(failed["bad"], APIError)

    async def all_bad(iid: str):
        raise _api_error(500)

    with pytest.raises(RuntimeError, match="all 2 lookups failed"):
        await paced_single_gets(all_bad, ["a", "b"])


# ── Degraded-source registry ──────────────────────────────────────────────


def test_source_health_registry_and_freshness_endpoint(client):
    source_health.clear_all()
    source_health.record_degraded("src-a", "first")
    source_health.record_degraded("src-b", "down")
    source_health.record_degraded("src-a", "second")  # same source: detail replaced
    entries = source_health.snapshot()
    assert [(e["source"], e["detail"]) for e in entries] == [
        ("src-a", "second"),
        ("src-b", "down"),
    ]
    assert isinstance(entries[0]["since"], float)
    source_health.clear("src-a")
    assert [e["source"] for e in source_health.snapshot()] == ["src-b"]
    source_health.clear_all()


@requires_db
async def test_freshness_endpoint_carries_degraded_entry(client, db_engine):
    maker = async_sessionmaker(db_engine, expire_on_commit=False)
    async with maker() as session:
        session.add(Institution(name="University of Twente", code="ut", active=True))
        await session.commit()
    source_health.clear_all()
    source_health.record_degraded("ut-metadata", "works query failed; serving stats-only")
    try:
        r = await client.get("/api/v1/ut/meta/freshness")
        assert r.status_code == 200
        degraded = r.json()["degraded"]
        assert [(d["source"], d["detail"]) for d in degraded] == [
            ("ut-metadata", "works query failed; serving stats-only")
        ]
        assert degraded[0]["since"].endswith("Z")
    finally:
        source_health.clear("ut-metadata")
    r = await client.get("/api/v1/ut/meta/freshness")
    assert r.json()["degraded"] == []


# ── issn_map pruning ──────────────────────────────────────────────────────


@requires_db
async def test_prune_orphan_issn_map_is_idempotent(db):
    db.add(journal_factory("1234-5678"))
    db.add_all(
        [
            IssnMap(issn="1111-1111", issn_l="1234-5678", source="openalex"),  # target exists
            IssnMap(issn="2222-2222", issn_l="9999-9999", source="openalex"),  # orphan
        ]
    )
    await db.commit()
    assert await prune_orphan_issn_map(db) == 1
    await db.commit()
    remaining = {m.issn for m in (await db.execute(select(IssnMap))).scalars()}
    assert remaining == {"1111-1111"}
    assert await prune_orphan_issn_map(db) == 0  # rerun prunes nothing


# ── Journal flags refresh ─────────────────────────────────────────────────


@requires_db
async def test_denorm_refresh_yields_one_row_per_journal(db, institution_factory):
    active = await institution_factory(code="ut")
    await institution_factory()  # no code: inactive, never materialized
    for issn in ("0000-0001", "0000-0002", "0000-0003"):
        db.add(Journal(issn_l=issn, title=f"J {issn}"))
    await db.commit()
    await refresh_institution_stats(db, active)
    await refresh_deal_flags(db, active.id)
    counts = (
        await db.execute(text("SELECT institution_id, count(*) FROM journal_flags GROUP BY 1"))
    ).all()
    assert counts == [(active.id, 3)]


# ── Journal-citations gate ────────────────────────────────────────────────


async def test_journal_citations_refuses_when_disabled(monkeypatch):
    monkeypatch.setenv("JB_ENABLE_JOURNAL_CITATIONS", "false")
    reset_settings_cache()
    try:
        with pytest.raises(RuntimeError, match="disabled"):
            await cited_by_institution(None, "S123", "I94624287")
    finally:
        reset_settings_cache()


# ── Bootstrap auto-mode progress ──────────────────────────────────────────


_spec = importlib.util.spec_from_file_location(
    "bootstrap_ops_mod", Path(__file__).resolve().parents[1] / "jobs" / "bootstrap.py"
)
assert _spec is not None and _spec.loader is not None
bootstrap_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bootstrap_mod)


@requires_db
async def test_bootstrap_progress_states(db):
    assert await bootstrap_mod._bootstrap_progress(db) == (False, False)  # fresh database
    db.add(journal_factory("1234-5678"))
    await db.commit()
    assert await bootstrap_mod._bootstrap_progress(db) == (True, False)  # journals only
    db.add(
        HarvestState(
            source="local", entity_type="bootstrap_plan", filter_set="backfill", status="completed"
        )
    )
    await db.commit()
    assert await bootstrap_mod._bootstrap_progress(db) == (True, True)  # plan marker written


@requires_db
async def test_hosted_codes_seeds_home_institution_on_fresh_db(db):
    # A fresh database has no institutions row until some job creates it;
    # the plan must still get the env-configured home institution's layer.
    code = get_settings().institution_code
    assert await bootstrap_mod._hosted_codes(db) == [code]
    assert await bootstrap_mod._hosted_codes(db) == [code]  # idempotent


def _ancestors(deps: dict[str, list[str]], step: str) -> set[str]:
    seen: set[str] = set()
    stack = list(deps[step])
    while stack:
        dep = stack.pop()
        if dep not in seen:
            seen.add(dep)
            stack.extend(deps[dep])
    return seen


def test_bootstrap_plan_orders_every_journals_writer_without_the_lock():
    # Steps that update journal rows deadlock when they overlap. The sweep,
    # its followers, OpenAPC (APC refresh) and the late gap fills take the
    # journals write lock and may overlap one another; every other writer
    # must be ordered against all writers.
    _steps, deps = bootstrap_mod.build_plan(["ut"], None)
    locked = [
        "journals", "openapc", *bootstrap_mod.FOLLOWERS, "embeddings-refresh",
        "jisc-normalize", "wikidata-journals", "crossref-journals",
    ]  # fmt: skip
    unlocked = [
        "publishers", "deals-reconcile", "deals-issn-l", "deals-issn-portal", "oa-colors",
        "stats:ut", "reconcile:ut",
    ]  # fmt: skip
    for a in unlocked:
        for b in [*locked, *unlocked]:
            if a != b:
                ordered = a in _ancestors(deps, b) or b in _ancestors(deps, a)
                assert ordered, f"{a} and {b} may overlap"


def test_bootstrap_followers_start_with_the_sweep():
    _steps, deps = bootstrap_mod.build_plan(["ut"], None)
    for name in bootstrap_mod.FOLLOWERS:
        assert deps[name] == []
        assert name in _ancestors(deps, "publishers")
    # The institution layer's stats waits for the whole journal layer.
    assert set(bootstrap_mod.FOLLOWERS) <= _ancestors(deps, "stats:ut")


def test_institution_plan_has_no_followers():
    steps, deps = bootstrap_mod.build_plan(["ut"], "ut")
    assert not set(bootstrap_mod.FOLLOWERS) & {name for name, _ in steps}
    assert all(not set(bootstrap_mod.FOLLOWERS) & set(v) for v in deps.values())


@requires_db
async def test_follower_runs_in_batches_while_the_producer_lands_journals(
    db, db_engine, monkeypatch
):
    # Stamps land while the follower polls: it runs once a threshold's worth
    # arrived, then once more after the producer ends, each time up to the
    # newest stamp it saw.
    calls: list[list[str]] = []

    async def fake_run_step(name, job_args):
        calls.append(job_args)
        async with async_sessionmaker(db_engine, expire_on_commit=False)() as session:
            await set_watermark(session, name, int(job_args[-1]))
            await session.commit()
        return True

    monkeypatch.setattr(bootstrap_mod, "run_step", fake_run_step)
    monkeypatch.setattr(bootstrap_mod, "FOLLOW_POLL_S", 0.05)
    done = asyncio.Event()
    follower = asyncio.create_task(bootstrap_mod.run_follower("flags", ["x.py"], done, 3))
    for n in range(4):
        db.add(journal_factory(f"0000-000{n}", ingest_seq=JOURNALS_INGEST_SEQ.next_value()))
        await db.commit()
        await asyncio.sleep(0.15)
    done.set()
    assert await follower
    assert len(calls) == 2  # one at the threshold, one catch-up for the fourth
    assert int(calls[0][-1]) < int(calls[1][-1])


def _patch_auto_mode(monkeypatch, progress):
    async def fake_progress(_phase="all"):
        return progress

    async def fake_codes():
        return ["ut"]

    monkeypatch.setattr(bootstrap_mod, "bootstrap_progress", fake_progress)
    monkeypatch.setattr(bootstrap_mod, "hosted_codes", fake_codes)
    monkeypatch.setattr(
        bootstrap_mod, "get_settings", lambda: types.SimpleNamespace(bootstrap="auto")
    )
    monkeypatch.setattr(sys, "argv", ["bootstrap.py"])


async def test_auto_mode_refuses_partial(monkeypatch, capsys):
    _patch_auto_mode(monkeypatch, (True, False))
    assert await bootstrap_mod.main() == 1
    assert "partial bootstrap" in capsys.readouterr().err


async def test_auto_mode_skips_complete(monkeypatch, capsys):
    _patch_auto_mode(monkeypatch, (True, True))
    assert await bootstrap_mod.main() == 0
    assert "nothing to do" in capsys.readouterr().out


async def test_enrich_phase_waits_for_the_core_phase(monkeypatch, capsys):
    _patch_auto_mode(monkeypatch, (True, False))
    monkeypatch.setattr(sys, "argv", ["bootstrap.py", "--phase", "enrich"])
    assert await bootstrap_mod.main() == 1
    assert "core phase has not completed" in capsys.readouterr().err


def test_core_and_enrich_phases_split_the_plan():
    # The site opens after the core phase; the enrichment phase holds the
    # author, funder, signal and gap-fill steps, and each phase's
    # dependencies stay inside it.
    full, _ = bootstrap_mod.build_plan(["ut"], None)
    core, core_deps = bootstrap_mod.build_plan(["ut"], None, "core")
    enrich, enrich_deps = bootstrap_mod.build_plan(["ut"], None, "enrich")
    core_names = {name for name, _ in core}
    enrich_names = {name for name, _ in enrich}
    assert core_names | enrich_names == {name for name, _ in full}
    assert not core_names & enrich_names
    assert {"journals", "stats:ut", "reconcile:ut", "openalex-works:ut"} <= core_names
    assert {"author-ids:ut", "work-funders", "embeddings-refresh", "wikidata-journals"} <= (
        enrich_names
    )
    for names, deps in ((core_names, core_deps), (enrich_names, enrich_deps)):
        assert all(set(v) <= names for v in deps.values())


@pytest.mark.parametrize("code", ["ut", "rug"])
def test_bootstrap_plan_moves_jisc_to_core_and_collabs_to_enrichment(code):
    steps, deps = bootstrap_mod.build_plan([code], None)
    names = [name for name, _ in steps]
    core_steps, _core_deps = bootstrap_mod.build_plan([code], None, "core")
    enrich_steps, _enrich_deps = bootstrap_mod.build_plan([code], None, "enrich")
    core_names = {name for name, _ in core_steps}
    enrich_names = {name for name, _ in enrich_steps}
    # JISC lands raw records in the core phase; the journal-row writes are
    # jisc-normalize, and stats waits on them via GLOBAL_JOURNALS_TAIL.
    assert {"jisc", "jisc-normalize"} <= core_names
    assert deps["stats:" + code][-1] == "jisc-normalize"
    # The collaboration chain belongs to the enrichment phase.
    assert {"work-partners", "ror", "scholix"} <= enrich_names
    assert "work-partners" not in core_names
    # The cited-works harvest joins the signal chain in the enrichment
    # phase: it waits for the signal fills, which wait on stats (enrich
    # confirmed the work identities; the global layer reconciled the deals
    # the projection reads).
    assert "cited-works" in enrich_names
    assert "cited-works" not in core_names
    assert deps["cited-works"] == ["work-fulltext"]
    assert f"stats:{code}" in _ancestors(deps, "cited-works")
    assert f"enrich:{code}" in _ancestors(deps, "cited-works")
    # The serial --from repair order follows the list: roster before its
    # ORCID evidence, evidence before the OpenAIRE person match.
    assert (
        names.index("author-ids:" + code)
        < names.index("authors:" + code)
        < names.index("author-orcid:" + code)
        < names.index("openaire-persons:" + code)
    )
    assert deps["author-orcid:" + code] == ["authors:" + code]
    assert deps["openaire-persons:" + code] == ["authors:" + code, "author-orcid:" + code]
    assert "author-orcid:" + code not in deps["author-ids:" + code]
    # Each phase's dependencies resolve inside it after build_plan drops
    # the deps that point at the other phase.
    for phase_names, phase_deps in (
        (core_names, bootstrap_mod.build_plan([code], None, "core")[1]),
        (enrich_names, bootstrap_mod.build_plan([code], None, "enrich")[1]),
    ):
        assert all(set(v) <= phase_names for v in phase_deps.values())


_spec = importlib.util.spec_from_file_location(
    "resolve_author_ids_mod",
    Path(__file__).resolve().parents[1] / "jobs" / "resolve_author_ids.py",
)
assert _spec is not None and _spec.loader is not None
resolve_author_ids_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(resolve_author_ids_mod)


async def test_resolve_author_ids_job_passes_sweep_budget(monkeypatch):
    seen: dict[str, object] = {}

    async def fake_resolve(_session, institution, **kwargs):
        seen.update(kwargs, code=institution.code)
        return {}

    class FakeSession:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, *_exc):
            return False

    class FakeEngine:
        async def dispose(self):
            return None

    monkeypatch.setattr(resolve_author_ids_mod, "resolve_author_ids", fake_resolve)
    monkeypatch.setattr(resolve_author_ids_mod, "create_async_engine", lambda _url: FakeEngine())
    monkeypatch.setattr(
        resolve_author_ids_mod,
        "async_sessionmaker",
        lambda _engine, expire_on_commit=False: FakeSession,
    )
    monkeypatch.setattr(
        resolve_author_ids_mod,
        "get_active_institutions",
        _fake_active_institutions,
    )

    await resolve_author_ids_mod.main(sweep_budget=14000)
    assert seen == {
        "code": "ut",
        "run_sweeps": True,
        "listing_limit": None,
        "sweep_budget": 14000,
    }

    seen.clear()
    await resolve_author_ids_mod.main(no_sweeps=True)
    assert seen["sweep_budget"] is None  # absent --sweep-budget stays None
    assert seen["run_sweeps"] is False


async def _fake_active_institutions(_session):
    return [types.SimpleNamespace(code="ut")]


async def test_sweep_author_works_budget_prefers_the_argument_over_the_setting(monkeypatch):
    from journal_browser.harvest import author_ids as author_ids_mod

    monkeypatch.setattr(
        author_ids_mod,
        "get_settings",
        lambda: types.SimpleNamespace(
            openalex_author_sweep_max_authors=2000, openalex_api_key="test-key"
        ),
    )

    async def budget_ok(_label, _stats):
        return True

    def slice_of(_a_ids, budget, **_kwargs):
        captured.append(budget)
        return []

    class FakeSession:
        async def commit(self):
            return None

    captured: list[int] = []

    async def never_swept(_session, _institution_id):
        return {}

    monkeypatch.setattr(author_ids_mod, "openalex_budget_ok", budget_ok)
    monkeypatch.setattr(author_ids_mod, "_last_swept", never_swept)
    monkeypatch.setattr(author_ids_mod, "_select_author_sweep_slice", slice_of)
    monkeypatch.setattr(author_ids_mod, "IngestSession", lambda _session: None)
    institution = types.SimpleNamespace(data_window_start="2020", data_window_end=None, id=1)

    session = cast(Any, FakeSession())
    await author_ids_mod.sweep_author_works(
        None, session, institution, ["a", "b"], sweep_budget=14000
    )
    await author_ids_mod.sweep_author_works(None, session, institution, ["a", "b"])
    assert captured == [14000, 2000]
