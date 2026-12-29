"""jobs/wave_dag.py: the wave stage graph and its runner."""

import asyncio
from pathlib import Path

import pytest
from jobs import wave_dag
from jobs.wave_dag import Stage, check_order, refresh_stages, resolve_from, run, source_stages


@pytest.mark.parametrize(
    "stages", [refresh_stages(), source_stages(["ut", "rug"])], ids=["refresh", "source"]
)
def test_real_plans_list_every_dependency_first(stages):
    check_order(stages)


def test_check_order_rejects_a_later_dependency():
    with pytest.raises(ValueError):
        check_order([Stage("a", ("x",), needs=("b",)), Stage("b", ("x",))])


def test_resolve_from_takes_names_and_scripts():
    stages = source_stages(["ut"])
    assert stages[resolve_from(stages, "reconcile")].name == "deals-reconcile"
    assert stages[resolve_from(stages, "enrich:ut")].name == "enrich:ut"


def test_source_wave_runs_the_landing_audit_as_a_report():
    """The audit stage runs without --strict, so a bad row never fails the wave."""
    stages = source_stages(["ut"])
    audit = stages[resolve_from(stages, "landing-audit")]
    assert audit.argv == ("jobs/audit_landing.py",)
    assert set(audit.after) == {st.name for st in stages[: stages.index(audit)]}


def _job(log: Path, name: str, code: int = 0, sleep: float = 0.0) -> tuple[str, ...]:
    """A stage command that logs its start and end, sleeps, and exits code."""
    return (
        "-c",
        "import sys, time\n"
        f"open({str(log)!r}, 'a').write('start {name}\\n')\n"
        f"time.sleep({sleep})\n"
        f"open({str(log)!r}, 'a').write('end {name}\\n')\n"
        f"sys.exit({code})",
    )


@pytest.fixture
def events(monkeypatch):
    seen: list[tuple[str, ...]] = []

    class Capture:
        def __call__(self, *words: str) -> None:
            seen.append(words)

    monkeypatch.setattr(wave_dag, "Events", Capture)
    return seen


def test_a_failure_skips_what_needs_it_and_nothing_else(tmp_path, events):
    log = tmp_path / "log"
    stages = [
        Stage("a", _job(log, "a", code=1)),
        Stage("b", _job(log, "b"), needs=("a",)),
        Stage("c", _job(log, "c"), after=("a",)),
        Stage("d", _job(log, "d"), needs=("b",)),
    ]
    assert asyncio.run(run(stages, 0, 3)) == 1
    ran = {line.split()[1] for line in log.read_text().splitlines()}
    assert ran == {"a", "c"}
    assert ("fail", "a") in events
    assert ("skip", "b", "a") in events
    assert ("skip", "d", "b") in events
    # Nothing past the failed stage counts as done: resume reruns from it.
    assert [e for e in events if e[0] == "resume"][-1] == ("resume", "a")


def test_groups_cap_concurrency(tmp_path, events):
    log = tmp_path / "log"
    stages = [Stage(n, _job(log, n, sleep=0.3), groups=("crossref",)) for n in "abc"]
    stages += [Stage(n, _job(log, n, sleep=0.3), groups=("openalex",)) for n in "xyz"]
    assert asyncio.run(run(stages, 0, 6)) == 0
    live: set[str] = set()
    peak = {"crossref": 0, "openalex": 0}
    for word, name in (line.split() for line in log.read_text().splitlines()):
        if word == "start":
            live.add(name)
        else:
            live.discard(name)
        peak["crossref"] = max(peak["crossref"], len(live & set("abc")))
        peak["openalex"] = max(peak["openalex"], len(live & set("xyz")))
    assert peak == {"crossref": 1, "openalex": 2}
    assert events[-1] == ("resume", "-")


@pytest.mark.usefixtures("events")
def test_from_counts_earlier_stages_as_done(tmp_path):
    log = tmp_path / "log"
    stages = [Stage("a", _job(log, "a", code=1)), Stage("b", _job(log, "b"), needs=("a",))]
    assert asyncio.run(run(stages, 1, 3)) == 0
    assert log.read_text().split() == ["start", "b", "end", "b"]


def test_source_plan_imports_when_run_as_a_script():
    """source_wave.sh runs `python jobs/wave_dag.py`, which puts jobs/ on
    sys.path, not the backend root; the source plan must still import
    jobs.bootstrap. An unreachable database fails later, on connect."""
    import os
    import subprocess
    import sys

    backend = Path(wave_dag.__file__).resolve().parent.parent
    env = {**os.environ, "JB_DATABASE_URL": "postgresql+asyncpg://x:x@127.0.0.1:1/x"}
    r = subprocess.run(
        [sys.executable, "jobs/wave_dag.py", "source_wave", "--plan"],
        cwd=backend,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert "No module named 'jobs'" not in r.stderr
