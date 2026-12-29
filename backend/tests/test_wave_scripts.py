"""The wave and backup scripts in backend/scripts: a failed stage does not
stop the wave, the stages that read its output are skipped, and the alert
carries the command that resumes it.

The scripts run unchanged, with a stub uv on PATH that records every job it
is asked to run and fails the jobs a test names. A local HTTP server
receives the alert posts and the heartbeat pings."""

import fcntl
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import ClassVar

import pytest

pytestmark = pytest.mark.skipif(
    shutil.which("flock") is None or shutil.which("curl") is None,
    reason="the scripts need flock (util-linux) and curl",
)

BACKEND = Path(__file__).resolve().parent.parent
HOST = os.environ.get("JB_ALERT_HOST") or socket.gethostname()

# The waves call `uv run --no-dev python <script> <args...>`: everything
# after `python` is the command, logged as one line. jobs/wave_dag.py runs
# for real under WAVE_SHIM, which lists CODES as the hosted institutions and
# starts every stage through STUB_JOB; the commands named in FAIL_JOBS exit
# 1; REAPED is what the orphan reaper reports.
STUB_UV = """\
#!/bin/sh
shift 3
case "$1" in
    jobs/wave_dag.py) exec "$REAL_PYTHON" "$WAVE_SHIM" "$@" ;;
esac
echo "$*" >> "$UV_LOG"
case "$1" in
    jobs/reap_orphaned_runs.py) [ -z "${REAPED:-}" ] || echo "$REAPED" ;;
esac
case " $FAIL_JOBS " in *" ${*:-none} "*) exit 1 ;; esac
"""

# A wave stage: the runner calls `<python> jobs/<script> <args...>`.
STUB_JOB = """\
#!/bin/sh
echo "$*" >> "$UV_LOG"
case " $FAIL_JOBS " in *" $* "*) exit 1 ;; esac
"""

WAVE_SHIM = """\
import os, runpy, sys, types

sys.path.insert(0, os.getcwd())
boot = types.ModuleType("jobs.bootstrap")

async def hosted_codes():
    return os.environ["CODES"].split()

boot.hosted_codes = hosted_codes
sys.modules["jobs.bootstrap"] = boot
sys.executable = os.environ["STUB_JOB"]
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""

# pg_dump for backup.sh: writes the archive that --file names, or fails.
STUB_PG_DUMP = """\
#!/bin/sh
echo "$*" >> "$BACKUP_LOG"
[ -z "${FAIL_DUMP:-}" ] || exit 1
for arg in "$@"; do
    case "$arg" in --file=*) printf 'PGDMPstub' > "${arg#--file=}" ;; esac
done
"""

# pg_restore for backup.sh: --list reads any archive unless FAIL_RESTORE is set.
STUB_PG_RESTORE = """\
#!/bin/sh
echo "$*" >> "$BACKUP_LOG"
[ -z "${FAIL_RESTORE:-}" ] || exit 1
"""


class _Receiver(BaseHTTPRequestHandler):
    """Alert posts and heartbeat pings land in the class lists."""

    posts: ClassVar[list[str]] = []
    gets: ClassVar[list[str]] = []

    def do_POST(self) -> None:
        self.posts.append(self.rfile.read(int(self.headers["Content-Length"])).decode())
        self.send_response(200)
        self.end_headers()

    def do_GET(self) -> None:
        self.gets.append(self.path)
        self.send_response(200)
        self.end_headers()

    def log_message(self, format: str, *args: object) -> None:
        pass


@dataclass
class Sandbox:
    root: Path
    env: dict[str, str]
    posts: list[str]
    gets: list[str]

    def fail(self, *jobs: str) -> None:
        self.env["FAIL_JOBS"] = " ".join(jobs)

    @property
    def jobs(self) -> list[str]:
        """Every job the wave ran, as `<script> <args>`, the reaper left out."""
        log = self.root / "uv.log"
        lines = log.read_text().splitlines() if log.exists() else []
        return [
            line.strip()
            for line in lines
            if line.startswith("jobs/") and not line.startswith("jobs/reap_")
        ]

    def alerts(self) -> list[str]:
        return [json.loads(post)["text"] for post in self.posts]

    def leave_state(self, wave: str, stage: str, failed: str = "") -> None:
        """What a wave killed mid-run leaves in landing/waves."""
        waves = self.root / "landing" / "waves"
        waves.mkdir(parents=True, exist_ok=True)
        (waves / f"{wave}.state").write_text(
            f"stage={stage}\nsince=2026-11-22T23:34:49Z\nfailed={failed}\n"
        )

    def run(self, script: str, *args: str) -> subprocess.CompletedProcess[str]:
        shell = "sh" if script == "backup.sh" else "bash"
        return subprocess.run(
            [shell, str(BACKEND / "scripts" / script), *args],
            env=self.env,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )


@pytest.fixture
def sandbox(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stubs = {
        "uv": STUB_UV,
        "job": STUB_JOB,
        "pg_dump": STUB_PG_DUMP,
        "pg_restore": STUB_PG_RESTORE,
    }
    for name, body in stubs.items():
        (bin_dir / name).write_text(body)
        (bin_dir / name).chmod(0o755)
    (tmp_path / "wave_shim.py").write_text(WAVE_SHIM)
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Receiver)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "UV_LOG": str(tmp_path / "uv.log"),
        "REAL_PYTHON": sys.executable,
        "WAVE_SHIM": str(tmp_path / "wave_shim.py"),
        "STUB_JOB": str(bin_dir / "job"),
        "BACKUP_LOG": str(tmp_path / "backup.log"),
        "FAIL_JOBS": "",
        "CODES": "ut",
        "JB_LANDING_DIR": str(tmp_path / "landing"),
        "JB_ALERT_WEBHOOK_URL": f"{base}/alert",
        "JB_HEARTBEAT_URL": f"{base}/ping",
        "JB_DATABASE_URL": "postgresql+asyncpg://u:p@db:5432/x",
        "JB_BACKUP_DIR": str(tmp_path / "backups"),
    }
    for key in (
        "JB_ALERT_HOST",
        "JB_HEARTBEAT_REFRESH_URL",
        "JB_HEARTBEAT_SOURCE_URL",
        "JB_HEARTBEAT_BACKUP_URL",
        "REAPED",
        "FAIL_DUMP",
        "FAIL_RESTORE",
    ):
        env.pop(key, None)
    _Receiver.posts, _Receiver.gets = [], []
    yield Sandbox(tmp_path, env, _Receiver.posts, _Receiver.gets)
    server.shutdown()
    server.server_close()


def test_failed_stage_keeps_the_wave_going_and_names_the_resume_command(sandbox):
    sandbox.fail("jobs/ingest_jct.py", "jobs/harvest_doaj.py")
    sandbox.env["CODES"] = "ut"

    r = sandbox.run("source_wave.sh")

    assert r.returncode == 1
    # Independent stages still ran. The deal chain that reads JCT, the
    # OpenAIRE match that needs its ISSN-Ls and the stats that read the
    # match were skipped, the last two because a skipped stage counts as
    # missing for the stages that read it.
    assert "jobs/harvest_pure.py --full-sweep --institution ut" in sandbox.jobs
    assert "jobs/harvest_openaire.py --institution ut" not in sandbox.jobs
    assert "jobs/harvest_stats.py --institution ut" not in sandbox.jobs
    assert "failed stages: deals-jct doaj" in r.stdout
    assert "resume with: bash scripts/source_wave.sh --from deals-jct" in r.stdout
    # One alert, sent at the first failure. Its --from stage is the first
    # listed stage not yet done then, so it reruns every stage still open.
    [alert] = sandbox.alerts()
    assert alert.startswith(
        f"[{HOST}] source_wave failed at stage deals-jct. The wave keeps running; "
        "stages that need its output are skipped. Resume when it ends: "
        "bash scripts/source_wave.sh --from "
    )
    assert alert.rsplit(" ", 1)[1] in ("ecb-rates", "deals-openaccess-nl", "deals-jct")
    assert sandbox.gets == []
    assert not (sandbox.root / "landing" / "waves" / "source_wave.state").exists()


def test_failed_institution_stage_skips_only_its_own_dependents(sandbox):
    sandbox.fail("jobs/harvest_pure.py --full-sweep --institution rug")
    sandbox.env["CODES"] = "ut\nrug"

    r = sandbox.run("source_wave.sh")

    assert r.returncode == 1
    assert "jobs/enrich_works.py --institution rug" not in sandbox.jobs
    assert "jobs/harvest_stats.py --institution rug" not in sandbox.jobs
    assert "jobs/enrich_works.py --institution ut" in sandbox.jobs
    assert "jobs/harvest_stats.py --institution ut" in sandbox.jobs


def test_refresh_wave_skips_only_the_stages_that_read_the_failed_one(sandbox):
    sandbox.fail("jobs/build_openalex_works.py")

    r = sandbox.run("refresh_wave.sh")

    assert r.returncode == 1
    for skipped in ("backfill_parts", "resolve_author_ids", "ingest_authors", "harvest_oa_colors"):
        assert f"jobs/{skipped}.py" not in sandbox.jobs
    assert "jobs/harvest_work_funders.py" in sandbox.jobs
    assert "jobs/embed_journals.py" in sandbox.jobs
    assert "resume with: bash scripts/refresh_wave.sh --from build_openalex_works" in r.stdout


def test_from_runs_the_named_stage_and_every_later_one(sandbox):
    r = sandbox.run("source_wave.sh", "--from", "enrich:ut")

    assert r.returncode == 0, r.stderr
    assert "jobs/enrich_works.py --institution ut" in sandbox.jobs
    assert not any("harvest_pure" in job for job in sandbox.jobs)
    assert "jobs/harvest_stats.py --institution ut" in sandbox.jobs
    assert sandbox.posts == []
    assert sandbox.gets == ["/ping"]


def test_unknown_from_stage_exits_2_without_running_or_alerting(sandbox):
    r = sandbox.run("source_wave.sh", "--from", "nope")

    assert r.returncode == 2
    assert "unknown --from stage 'nope'" in r.stderr
    assert sandbox.jobs == []
    assert sandbox.posts == []


@pytest.mark.parametrize(("failed", "resume_from"), [("", "enrich:ut"), ("doaj enrich:ut", "doaj")])
def test_killed_wave_is_reported_once_at_the_next_wave_start(sandbox, failed, resume_from):
    sandbox.leave_state("source_wave", "enrich:ut", failed)

    r = sandbox.run("refresh_wave.sh")

    assert r.returncode == 0, r.stderr
    stage = f"Failed stages: {failed}. " if failed else ""
    assert sandbox.alerts() == [
        f"[{HOST}] source_wave was stopped before it finished and is not running. "
        f"{stage}Last stage: enrich:ut (since 2026-11-22T23:34:49Z). "
        f"Resume: bash scripts/source_wave.sh --from {resume_from}"
    ]
    # Reported once: the leftover went with the delivered alert.
    assert not (sandbox.root / "landing" / "waves" / "source_wave.state").exists()


def test_wave_that_still_runs_is_neither_restarted_nor_reported(sandbox):
    sandbox.leave_state("source_wave", "enrich:ut")
    lock = sandbox.root / "landing" / "waves" / "source_wave.lock"
    lock.write_text("")
    with lock.open() as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        r = sandbox.run("source_wave.sh")

    assert r.returncode == 1
    assert "another copy is still running (stage enrich:ut)" in r.stderr
    assert sandbox.jobs == []
    assert sandbox.alerts() == [
        f"[{HOST}] source_wave did not start: another copy is still running at stage enrich:ut"
    ]
    assert lock.with_suffix(".state").exists()


def test_orphaned_harvest_runs_are_alerted(sandbox):
    sandbox.env["REAPED"] = "run 408 openalex/work institution=1 started 2026-11-22T23:34:49Z"

    r = subprocess.run(
        ["sh", "-c", ". scripts/lib.sh; reap_orphans"],
        cwd=BACKEND,
        env=sandbox.env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert r.returncode == 0, r.stderr
    assert sandbox.alerts() == [
        f"[{HOST}] harvest runs left 'running' by a killed process are now marked failed: "
        "run 408 openalex/work institution=1 started 2026-11-22T23:34:49Z;"
    ]


def test_wave_runs_on_after_reporting_orphaned_runs(sandbox):
    # The waves run under `set -euo pipefail`; reporting an orphan must not
    # end the wave (2026-11-25: it did, right after a database crash).
    sandbox.env["REAPED"] = (
        "run 423 openalex/works_stats institution=1 started 2026-11-25T13:09:42Z"
    )

    r = sandbox.run("refresh_wave.sh")

    assert r.returncode == 0, r.stdout + r.stderr
    assert "jobs/embed_journals.py" in sandbox.jobs
    assert sandbox.alerts() == [
        f"[{HOST}] harvest runs left 'running' by a killed process are now marked failed: "
        "run 423 openalex/works_stats institution=1 started 2026-11-25T13:09:42Z;"
    ]


def test_backup_dumps_with_zstd_checks_the_archive_and_pings(sandbox):
    r = sandbox.run("backup.sh")

    assert r.returncode == 0, r.stderr
    log = (sandbox.root / "backup.log").read_text().splitlines()
    assert "--format=custom" in log[0] and "--compress=zstd:level=15,long" in log[0]
    assert "--exclude-table-data=public.cache_store" in log[0]
    assert "--list" in log[1]
    archives = list((sandbox.root / "backups").glob("journalbrowser-*.dump"))
    assert [archive.read_bytes() for archive in archives] == [b"PGDMPstub"]
    assert sandbox.posts == []
    assert sandbox.gets == ["/ping"]


@pytest.mark.parametrize(
    ("failure", "reason"),
    [("FAIL_DUMP", "pg_dump exited 1"), ("FAIL_RESTORE", "pg_restore --list cannot read")],
)
def test_backup_failure_alerts_with_the_resume_command_and_keeps_no_archive(
    sandbox, failure, reason
):
    sandbox.env[failure] = "1"

    r = sandbox.run("backup.sh")

    assert r.returncode == 1
    alert = sandbox.alerts()[0]
    assert f"backup failed: {reason}" in alert
    assert alert.endswith("Resume: sh scripts/backup.sh")
    assert list((sandbox.root / "backups").iterdir()) == []
    assert sandbox.gets == []


def test_per_job_heartbeat_overrides_generic_url(sandbox):
    base = sandbox.env["JB_HEARTBEAT_URL"].removesuffix("/ping")
    sandbox.env["JB_HEARTBEAT_REFRESH_URL"] = f"{base}/refresh-ping"
    sandbox.env["JB_HEARTBEAT_SOURCE_URL"] = f"{base}/source-ping"
    sandbox.env["JB_HEARTBEAT_BACKUP_URL"] = f"{base}/backup-ping"

    assert sandbox.run("backup.sh").returncode == 0
    assert sandbox.run("refresh_wave.sh").returncode == 0
    assert sandbox.run("source_wave.sh").returncode == 0
    assert sandbox.gets == ["/backup-ping", "/refresh-ping", "/source-ping"]


def test_backup_waits_for_refresh_wave_lock(sandbox):
    wave_dir = sandbox.root / "landing" / "waves"
    wave_dir.mkdir(parents=True, exist_ok=True)
    sandbox.env["JB_WAVE_POLL_SECONDS"] = "1"
    holder = _hold_wave_lock(wave_dir, "refresh_wave", 0.5)
    try:
        r = sandbox.run("backup.sh")
    finally:
        holder.wait(timeout=5)
    assert r.returncode == 0, r.stderr
    assert "backup: waiting for refresh_wave (stage none)" in r.stdout
    assert sandbox.alerts() == []
    assert len(list((sandbox.root / "backups").glob("journalbrowser-*.dump"))) == 1


def _hold_wave_lock(wave_dir: Path, wave: str, seconds: float) -> subprocess.Popen:
    """Hold the wave's lock in a background shell for `seconds`; the shell
    exits (releasing the lock) on its own."""
    holder = subprocess.Popen(
        [
            "sh",
            "-c",
            f'exec 9>"{wave_dir}/{wave}.lock"; flock -x 9; sleep {seconds}',
        ]
    )
    # The wave must not start before the lock is held, or it would never
    # see the other wave as alive.
    for _ in range(200):
        if wave_dir.joinpath(f"{wave}.lock").exists():
            return holder
        time.sleep(0.02)
    holder.kill()
    raise AssertionError("holder never acquired the lock")


@pytest.mark.parametrize("wave", ["source_wave", "enrich"])
def test_backup_waits_for_the_source_wave_and_the_enrich_phase(sandbox, wave):
    # Both hold a lock of their own, which the nightly wave's lock does
    # not cover. The Monday 04:00 backup used to dump on top of a source
    # wave that was still writing.
    wave_dir = sandbox.root / "landing" / "waves"
    wave_dir.mkdir(parents=True, exist_ok=True)
    sandbox.env["JB_WAVE_POLL_SECONDS"] = "1"
    holder = _hold_wave_lock(wave_dir, wave, 0.5)
    try:
        r = sandbox.run("backup.sh")
    finally:
        holder.wait(timeout=5)
    assert r.returncode == 0, r.stderr
    assert f"backup: waiting for {wave} (stage none)" in r.stdout
    assert sandbox.alerts() == []
    # The dump ran once the wave was over.
    assert len(list((sandbox.root / "backups").glob("journalbrowser-*.dump"))) == 1


def test_backup_alerts_and_dumps_anyway_after_its_wait_budget_expires(sandbox):
    wave_dir = sandbox.root / "landing" / "waves"
    wave_dir.mkdir(parents=True, exist_ok=True)
    sandbox.env["JB_WAVE_POLL_SECONDS"] = "1"
    sandbox.env["JB_BACKUP_LOCK_WAIT"] = "1"
    # The holder outlives the wait budget, so the backup must decide to go.
    holder = _hold_wave_lock(wave_dir, "source_wave", 4)
    try:
        r = sandbox.run("backup.sh")
    finally:
        holder.wait(timeout=10)
    assert r.returncode == 0, r.stderr
    assert "backup: waited 1s for source_wave (stage none); starting anyway" in r.stdout
    assert sandbox.alerts() == [
        f"[{HOST}] backup waited 1s for source_wave (stage none); starting anyway"
    ]
    assert len(list((sandbox.root / "backups").glob("journalbrowser-*.dump"))) == 1


def test_refresh_wave_waits_for_an_active_backup_lock(sandbox):
    """backup.sh holds its own backup.lock instead of a shared lock on
    refresh_wave.lock, so refresh_wave waits cleanly instead of failing
    flock -n on its own lock."""
    wave_dir = sandbox.root / "landing" / "waves"
    wave_dir.mkdir(parents=True, exist_ok=True)
    sandbox.env["JB_WAVE_POLL_SECONDS"] = "1"
    holder = _hold_wave_lock(wave_dir, "backup", 0.5)
    try:
        r = sandbox.run("refresh_wave.sh")
    finally:
        holder.wait(timeout=5)
    assert r.returncode == 0, r.stderr
    assert "refresh_wave: waiting for backup (stage none)" in r.stdout
    assert "jobs/embed_journals.py" in sandbox.jobs
    assert sandbox.alerts() == []
    assert sandbox.gets == ["/ping"]


def test_source_wave_waits_for_an_active_backup_lock(sandbox):
    wave_dir = sandbox.root / "landing" / "waves"
    wave_dir.mkdir(parents=True, exist_ok=True)
    sandbox.env["JB_WAVE_POLL_SECONDS"] = "1"
    holder = _hold_wave_lock(wave_dir, "backup", 0.5)
    try:
        r = sandbox.run("source_wave.sh")
    finally:
        holder.wait(timeout=5)
    assert r.returncode == 0, r.stderr
    assert "source_wave: waiting for backup (stage none)" in r.stdout
    assert sandbox.alerts() == []


def test_refresh_wave_waits_for_a_running_source_wave(sandbox):
    wave_dir = sandbox.root / "landing" / "waves"
    wave_dir.mkdir(parents=True, exist_ok=True)
    sandbox.env["JB_WAVE_POLL_SECONDS"] = "1"
    sandbox.leave_state("source_wave", "enrich:ut")
    holder = _hold_wave_lock(wave_dir, "source_wave", 0.5)
    try:
        r = sandbox.run("refresh_wave.sh")
    finally:
        holder.wait(timeout=5)
    assert r.returncode == 0, r.stderr
    assert "refresh_wave: waiting for source_wave (stage enrich:ut)" in r.stdout
    # The leftover state of the (now dead) wave is still reported once.
    assert len(sandbox.alerts()) == 1
    assert "source_wave was stopped before it finished" in sandbox.alerts()[0]


def test_source_wave_waits_for_a_running_refresh_wave(sandbox):
    wave_dir = sandbox.root / "landing" / "waves"
    wave_dir.mkdir(parents=True, exist_ok=True)
    sandbox.env["JB_WAVE_POLL_SECONDS"] = "1"
    holder = _hold_wave_lock(wave_dir, "refresh_wave", 0.5)
    try:
        r = sandbox.run("source_wave.sh")
    finally:
        holder.wait(timeout=5)
    assert r.returncode == 0, r.stderr
    assert "source_wave: waiting for refresh_wave (stage none)" in r.stdout
    assert sandbox.alerts() == []


def test_wave_alerts_and_starts_anyway_after_its_wait_budget_expires(sandbox):
    wave_dir = sandbox.root / "landing" / "waves"
    wave_dir.mkdir(parents=True, exist_ok=True)
    sandbox.env["JB_WAVE_POLL_SECONDS"] = "1"
    sandbox.env["JB_WAVE_WAIT_SECONDS"] = "1"
    # The holder outlives the wait budget, so the wave must decide to go.
    holder = _hold_wave_lock(wave_dir, "source_wave", 4)
    try:
        r = sandbox.run("refresh_wave.sh")
    finally:
        holder.wait(timeout=10)
    assert r.returncode == 0, r.stderr
    assert "refresh_wave: waited 1s for source_wave (stage none); starting anyway" in r.stdout
    assert sandbox.alerts() == [
        f"[{HOST}] refresh_wave waited 1s for source_wave (stage none); starting anyway"
    ]
    # The wave still ran end to end.
    assert "jobs/embed_journals.py" in sandbox.jobs
    assert sandbox.gets == ["/ping"]


def test_refresh_wave_passes_stage_arguments_and_keeps_old_entries(sandbox):
    """The three-segment harvest_ror entry runs its job with --dump-latest,
    and the two-segment entries keep running their plain stage script."""
    r = sandbox.run("refresh_wave.sh")

    assert r.returncode == 0, r.stderr
    assert "jobs/harvest_ror.py --dump-latest" in sandbox.jobs
    assert "jobs/derive_funder_aliases.py" in sandbox.jobs
    assert "jobs/harvest_scholix.py" in sandbox.jobs
    assert "jobs/harvest_publisher_ror.py" in sandbox.jobs
    assert "jobs/embed_journals.py" in sandbox.jobs
    # The nightly resolution no longer sweeps author works: --no-sweeps,
    # and no second resolve_author_ids stage.
    assert "jobs/resolve_author_ids.py --no-sweeps" in sandbox.jobs
    assert not any(
        job.startswith("jobs/resolve_author_ids.py")
        and job != "jobs/resolve_author_ids.py --no-sweeps"
        for job in sandbox.jobs
    )


def test_source_wave_runs_the_new_weekly_stages(sandbox):
    """The growing journal universe (credit-free default route), its
    Scopus export, the JISC normalize and the weekly author sweep."""
    r = sandbox.run("source_wave.sh")

    assert r.returncode == 0, r.stderr
    jobs = sandbox.jobs
    for job in (
        "jobs/harvest_journals.py --refresh-stale",
        "jobs/ingest_scimagojr.py",
        "jobs/normalize_jisc.py",
        "jobs/resolve_author_ids.py --institution ut --sweep-budget 14000",
        "jobs/audit_landing.py",
    ):
        assert job in jobs
    # Stage order: journals after the deal seeds it reads and before the
    # reconcile; the sweep after the OpenAIRE works it reads and after the
    # stats, which takes the day's OpenAlex credits first; normalize after
    # the JISC landing.
    journals = "jobs/harvest_journals.py --refresh-stale"
    sweep = "jobs/resolve_author_ids.py --institution ut --sweep-budget 14000"
    assert jobs.index(journals) > jobs.index("jobs/ingest_oaforward.py")
    assert jobs.index(journals) < jobs.index("jobs/reconcile.py")
    assert jobs.index("jobs/normalize_jisc.py") > jobs.index("jobs/harvest_jisc.py")
    assert jobs.index("jobs/harvest_openaire.py --institution ut") < jobs.index(sweep)
    assert jobs.index("jobs/harvest_stats.py --institution ut") < jobs.index(sweep)


def test_refresh_wave_no_longer_runs_the_cited_works_stage(sandbox):
    """The cited-works harvest left the wave: a full backfill takes days,
    so it runs by hand (the job's advisory lock keeps one run at a time)."""
    r = sandbox.run("refresh_wave.sh")

    assert r.returncode == 0, r.stderr
    assert "jobs/harvest_cited_works.py" not in sandbox.jobs


def test_refresh_wave_args_entry_enforces_its_requires(sandbox):
    """A failed dependency skips the args stage like any other stage."""
    sandbox.fail("jobs/derive_work_partners.py")

    r = sandbox.run("refresh_wave.sh")

    assert r.returncode == 1
    assert "jobs/derive_work_partners.py" in sandbox.jobs
    assert "jobs/harvest_ror.py --dump-latest" not in sandbox.jobs
    assert "skipping harvest_ror (needs derive_work_partners)" in r.stdout
