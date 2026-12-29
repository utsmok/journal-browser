"""Run a wave's stages as a dependency graph instead of one by one.

Usage (from backend/, normally through scripts/source_wave.sh or
scripts/refresh_wave.sh, which own the wave lock, alerts and heartbeat):

    uv run python jobs/wave_dag.py source_wave|refresh_wave [--from STAGE] [--plan]

Each stage declares the stages whose output it reads:

- needs: a failed or skipped need skips this stage (and its dependents);
- after: ordering only, the stage still runs when that one failed (it then
  reads last run's data, as a serial wave did when a stage failed).

Groups cap how many stages share a resource at once: "openalex" (one API
key, 30 requests/s; each process paces itself at 10), "heavy" (the stages
that load the corpus into memory; the scheduler container has 3 GiB), and
one OAI client per Pure endpoint ("pure-oai:<code>"). Any other group
allows one stage at a time. JB_WAVE_CONCURRENCY caps the total (default 3).

Ready stages start longest-remaining-path first, by the minutes hints
(14-day averages from harvest_runs, 2026-12-13). The list order is the
--from resume order: --from STAGE runs that stage and every stage listed
after it; earlier stages count as done.

Stage events go to fd 3 when it is open ("start NAME", "ok NAME",
"fail NAME", "skip NAME NEEDS"), one per line, for lib.sh to record and
alert on. Job output is prefixed with the stage name. Exit status: 0 when
every stage succeeded, 1 when any failed or was skipped, 2 for a bad
command line.
"""

from __future__ import annotations

import asyncio
import os
import sys
from dataclasses import dataclass
from functools import cache
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parent.parent
# Run as `python jobs/wave_dag.py`, so `jobs.bootstrap` needs the backend root.
sys.path.insert(0, str(BACKEND_ROOT))

GROUP_LIMITS = {"openalex": 2, "heavy": 1}


@dataclass(frozen=True)
class Stage:
    name: str
    argv: tuple[str, ...]
    needs: tuple[str, ...] = ()
    after: tuple[str, ...] = ()
    groups: tuple[str, ...] = ()
    minutes: float = 5


def _s(name: str, cmd: str, needs: str = "", after: str = "", groups: str = "", minutes: float = 5):
    """Compact stage row: cmd is "script.py args"; lists are comma-separated."""

    def split(v: str) -> tuple[str, ...]:
        return tuple(x for x in v.split(",") if x)

    script, *args = cmd.split()
    return Stage(
        name, ("jobs/" + script, *args), split(needs), split(after), split(groups), minutes
    )


def source_stages(codes: list[str]) -> list[Stage]:
    """The weekly source wave (Sunday 22:00 UTC): primary and reference
    sources, then every hosted institution's works chain."""
    stages = [
        # refresh_apcs (journals, openapc, doaj) converts prices through the
        # newest landed ECB zip; a failed download falls back to the bundled
        # table, so the APC writers only wait for it.
        _s("ecb-rates", "fetch_ecb_rates.py", minutes=1),
        _s("deals-openaccess-nl", "scrape_openaccess_nl.py", minutes=1),
        _s("deals-jct", "ingest_jct.py", minutes=24),
        _s("deals-oaforward", "ingest_oaforward.py", minutes=1),
        _s(
            "journals",
            "harvest_journals.py --refresh-stale",
            needs="deals-openaccess-nl,deals-jct,deals-oaforward",
            after="ecb-rates",
            groups="openalex",
            minutes=100,
        ),
        _s("scimagojr", "ingest_scimagojr.py", needs="journals", minutes=1),
        # Reconcile and both ISSN stages read the journals universe and
        # issn_map the journals stage writes.
        _s(
            "deals-reconcile",
            "reconcile.py",
            needs="deals-openaccess-nl,deals-jct",
            after="journals",
            minutes=2,
        ),
        _s("deals-issn-l", "backfill_issn_l.py", needs="deals-reconcile", after="journals"),
        _s(
            "deals-issn-portal",
            "harvest_issn_portal.py",
            needs="deals-issn-l",
            after="journals",
            groups="issn_portal",
            minutes=6,
        ),
        _s("openapc", "ingest_openapc.py", after="ecb-rates", minutes=1),
        _s("channel-levels", "harvest_channel_levels.py", after="journals", minutes=6),
        # DOAJ matches onto the journal rows, so new journals from this
        # week's sweep get their DOAJ record this week.
        _s("doaj", "harvest_doaj.py", after="ecb-rates,journals", minutes=4),
        _s("opindx", "harvest_opindx.py", after="journals", minutes=6),
        _s("hijacked-journals", "load_hijacked_journals.py", minutes=1),
        _s("doaj-withdrawals", "load_doaj_withdrawals.py", minutes=1),
        _s("ai-policies", "probe_ai_policies.py", needs="journals,doaj", minutes=180),
        _s("preservation", "harvest_preservation.py", needs="doaj", groups="crossref"),
        # Gap fills & extra venue sources run in parallel resource groups
        # outside openalex/heavy; venue-fusion runs after all of them (JB-12).
        _s(
            "wikidata-journals",
            "harvest_wikidata_journals.py",
            after="journals,doaj",
            groups="wikidata",
            minutes=48,
        ),
        _s(
            "crossref-journals",
            "harvest_crossref_journals.py",
            after="journals,doaj,scimagojr,deals-reconcile",
            groups="crossref",
            minutes=7,
        ),
        # Reads last fusion's homepage disagreements; a changed link state
        # queues the journal for this wave's fusion pass.
        _s("homepage-checks", "check_homepages.py", after="journals", minutes=40),
        _s(
            "venue-fusion",
            "fuse_venues.py",
            needs="doaj",
            after=(
                "journals,crossref-journals,wikidata-journals,deals-issn-portal,"
                "channel-levels,deals-issn-l,homepage-checks"
            ),
            groups="heavy",
        ),
        # The public discrepancy page lists only the rows this re-check
        # confirms, so it follows every fusion pass.
        _s(
            "verify-discrepancies",
            "verify_discrepancies.py",
            needs="venue-fusion",
            groups="heavy",
            minutes=10,
        ),
        _s("ltwa-abbrevs", "harvest_ltwa_abbrevs.py", after="journals", minutes=10),
        _s("jisc", "harvest_jisc.py", minutes=2),
        _s("jisc-normalize", "normalize_jisc.py", needs="jisc", after="journals", minutes=15),
        _s(
            "oai-repositories",
            "harvest_oai_repositories.py",
            needs="jisc-normalize",
            groups="oai_pmh",
            minutes=10,
        ),
        # re3data facts read the re3data ids the OAI pass mined from
        # Identify descriptions; matching itself only needs the canon rows.
        _s(
            "re3data-repositories",
            "harvest_re3data_repositories.py",
            needs="jisc-normalize",
            after="oai-repositories",
            minutes=10,
        ),
        _s(
            "flags",
            "backfill_flags.py",
            after="journals,scimagojr,doaj,channel-levels,jisc-normalize,venue-fusion",
            minutes=2,
        ),
        _s(
            "compute-compliance",
            "compute_compliance.py",
            needs="jisc-normalize,flags",
            after="venue-fusion",
            minutes=2,
        ),
    ]
    stats_all = ",".join(f"stats:{other}" for other in codes)
    for c in codes:
        oai = f"pure-oai:{c}"
        stages += [
            # The whole data window each week; retirement of records Pure
            # dropped runs only after a complete sweep (guarded in pipeline).
            _s(
                f"pure:{c}",
                "harvest_pure.py --full-sweep --institution " + c,
                groups=oai,
                minutes=26,
            ),
            _s(
                f"pure-cerif:{c}",
                "harvest_pure.py --cerif --institution " + c,
                needs=f"pure:{c}",
                groups=oai,
                minutes=49,
            ),
            _s(
                f"pure-entities:{c}",
                "harvest_pure_entities.py --institution " + c,
                needs=f"pure:{c}",
                groups=oai,
                minutes=80,
            ),
            _s(
                f"org-edges:{c}",
                "apply_org_edges.py --institution " + c,
                needs=f"pure-entities:{c}",
            ),
            # enrich reads the CERIF ISSNs pure-cerif lands.
            _s(
                f"enrich:{c}",
                "enrich_works.py --institution " + c,
                needs=f"pure:{c}",
                after=f"pure-cerif:{c}",
                groups="openalex",
                minutes=7,
            ),
            _s(
                f"enrich-datacite:{c}",
                "harvest_enrich_datacite.py --institution " + c,
                needs=f"enrich:{c}",
                minutes=2,
            ),
            _s(
                f"preprints:{c}",
                f"harvest_preprints.py --institution {c} --limit 1000",
                needs=f"pure:{c}",
                groups="arxiv",
                minutes=4,
            ),
            _s(
                f"research-outputs:{c}",
                "harvest_research_outputs.py --institution " + c,
                needs=f"pure:{c}",
                minutes=2,
            ),
            _s(
                f"openaire:{c}",
                "harvest_openaire.py --institution " + c,
                needs=f"pure:{c},deals-issn-l",
                groups="openaire",
                minutes=20,
            ),
            _s(
                f"openaire-facts:{c}",
                "derive_openaire_facts.py --institution " + c,
                needs=f"openaire:{c}",
                groups="openaire",
                minutes=2,
            ),
            _s(
                f"openaire-enrich:{c}",
                "harvest_openaire_enrich.py --institution " + c,
                needs=f"openaire:{c}",
                groups="openaire",
                minutes=5,
            ),
            # Stats reads the fresh flags. It runs before the institution's
            # author sweep: both draw the same daily OpenAlex credits, the
            # sweep spends them down to the reserve, and a stopped sweep
            # resumes next week where a skipped stats listing would leave
            # citation counts unchanged.
            _s(
                f"stats:{c}",
                "harvest_stats.py --institution " + c,
                needs=f"enrich:{c},openaire:{c},openaire-facts:{c},flags",
                groups="openalex,heavy",
                minutes=15,
            ),
            _s(
                f"openaire-persons:{c}",
                "harvest_openaire_persons.py --institution " + c,
                groups="openaire",
                minutes=1,
            ),
        ]
    # Emit author-sweep stages after all stats:* stages so cross-institution
    # after=stats_all ordering satisfies check_order(stages).
    for c in codes:
        stages.append(
            _s(
                f"author-sweep:{c}",
                f"resolve_author_ids.py --institution {c} --sweep-budget 14000",
                needs=f"enrich:{c}",
                after=f"pure-cerif:{c},org-edges:{c},openaire:{c},{stats_all}",
                groups="openalex,heavy",
                minutes=480,
            )
        )
    # Per-DOI Europe PMC full-text sweep over every institution's DOIs.
    stages.append(
        _s(
            "work-fulltext",
            "harvest_work_fulltext.py --limit 10000",
            after=",".join(f"pure:{c}" for c in codes),
            minutes=40,
        )
    )
    # Report-only check of every landed file against its raw_files row (a
    # Git LFS pointer stub, a damaged or a missing file shows in the wave
    # log under [landing-audit]); repair by hand with audit_landing.py --repair.
    stages.append(
        _s(
            "landing-audit",
            "audit_landing.py",
            after=",".join(s.name for s in stages),
            minutes=2,
        )
    )
    # Last: drop the payload versions this wave superseded.
    stages.append(
        _s(
            "prune-source-records",
            "prune_source_records.py --apply",
            after=",".join(s.name for s in stages),
            groups="heavy",
            minutes=10,
        )
    )
    return stages


def refresh_stages() -> list[Stage]:
    """The nightly refresh wave (01:30 UTC): derivations from stored data
    plus the free per-DOI routes. Priced stages wait only for resume_paused,
    so they start while the daily budget is fresh."""
    first = "resume_paused"
    return [
        # Bootstrap steps a spent OpenAlex budget paused; a no-op when
        # nothing is paused.
        _s(first, "resume_paused.py", minutes=1),
        # Citation counts refresh weekly in the source wave's stats:<code>;
        # the projection reads the works_stats payloads that stage lands.
        _s(
            "build_openalex_works",
            "build_openalex_works.py",
            after=first,
            groups="heavy,works",
            minutes=5,
        ),
        _s(
            "backfill_parts",
            "backfill_parts.py --limit 36000",
            needs="build_openalex_works",
            groups="openalex",
            minutes=2,
        ),
        _s("backfill_pure_authors", "backfill_pure_authors.py", after=first, minutes=2),
        _s("harvest_author_orcid", "harvest_author_orcid.py", after=first, minutes=22),
        # Identity resolution against stored data only (the priced works
        # sweep is the weekly author-sweep:<code>); reads the projection,
        # the Pure author lists and the ORCID evidence.
        _s(
            "resolve_author_ids",
            "resolve_author_ids.py --no-sweeps",
            needs="build_openalex_works,backfill_pure_authors,harvest_author_orcid",
            groups="heavy",
            minutes=5,
        ),
        _s("ingest_authors", "ingest_authors.py", needs="resolve_author_ids", minutes=2),
        # The cited-works harvest is out of the wave: a full backfill takes
        # days, so it runs by hand (its advisory lock keeps one run at a
        # time). Move its freshness.py entry back to NIGHTLY when it returns.
        _s("harvest_oa_colors", "harvest_oa_colors.py", needs="build_openalex_works", minutes=1),
        # Reuses the payloads the weekly stats:<code> stored before calling out.
        _s(
            "harvest_work_funders",
            "harvest_work_funders.py",
            after=first,
            groups="openalex,works",
            minutes=5,
        ),
        _s(
            "harvest_funder_awards",
            "harvest_funder_awards.py",
            needs="harvest_work_funders",
            groups="openalex",
            minutes=1,
        ),
        _s(
            "harvest_openalex_funders",
            "harvest_openalex_funders.py",
            needs="harvest_work_funders",
            groups="openalex",
            minutes=2,
        ),
        _s("harvest_openaire_funders", "harvest_openaire_funders.py", after=first, minutes=2),
        _s(
            "derive_work_partners",
            "derive_work_partners.py",
            after="harvest_work_funders",
            minutes=2,
        ),
        _s(
            "derive_funder_aliases",
            "derive_funder_aliases.py",
            needs="harvest_work_funders,harvest_openaire_funders,harvest_openalex_funders",
            minutes=1,
        ),
        _s("harvest_ror", "harvest_ror.py --dump-latest", needs="derive_work_partners", minutes=1),
        _s(
            "funder-ror-map",
            "harvest_funder_ror_map.py",
            needs="harvest_ror",
            after="harvest_openalex_funders,harvest_openaire_funders",
            minutes=1,
        ),
        # Scholexplorer links: a paced backlog (about one request per
        # second); each checked work is stamped, so the run is resumable.
        _s("harvest_scholix", "harvest_scholix.py", after=first, groups="works", minutes=42),
        # OpenAIRE Graph links: a paced backlog (one request per work, about
        # 2,000 works in 19 minutes); each fetched work is stamped, so the
        # run is resumable. After the funder pull, so the two never share
        # the OpenAIRE rate limit.
        _s(
            "harvest_openaire_links",
            "harvest_openaire_links.py",
            after="resume_paused,harvest_openaire_funders",
            minutes=20,
        ),
        _s(
            "harvest_work_citations",
            "harvest_work_citations.py",
            after="build_openalex_works",
            minutes=13,
        ),
        _s(
            "harvest_work_retractions",
            "harvest_work_retractions.py",
            after="build_openalex_works",
            minutes=2,
        ),
        _s(
            "build-journal-integrity",
            "build_journal_integrity.py",
            needs="harvest_work_retractions",
            groups="heavy",
            minutes=2,
        ),
        _s("harvest_publishers", "harvest_publishers.py", after=first, groups="openalex"),
        _s(
            "harvest_publisher_ror",
            "harvest_publisher_ror.py",
            needs="harvest_publishers",
            groups="openalex",
            minutes=1,
        ),
        # Host typing for journals with no publisher row: after
        # publisher_ror, because a newly linked publisher removes its
        # journals from the pool.
        _s(
            "harvest_journal_host_types",
            "harvest_journal_host_types.py",
            needs="harvest_publisher_ror",
            groups="openalex",
            minutes=2,
        ),
        _s(
            "embed_journals",
            "embed_journals.py",
            after="build_openalex_works",
            groups="heavy",
            minutes=24,
        ),
    ]


def check_order(stages: list[Stage]) -> None:
    """Every needs/after names an earlier stage, so the list is a valid
    topological order and --from never strands a dependency."""
    seen: set[str] = set()
    for st in stages:
        unknown = [d for d in (*st.needs, *st.after) if d not in seen]
        if unknown:
            raise ValueError(f"{st.name}: depends on unknown or later stages {unknown}")
        if st.name in seen:
            raise ValueError(f"duplicate stage {st.name}")
        seen.add(st.name)


def resolve_from(stages: list[Stage], from_stage: str) -> int:
    """Index of --from: a stage name, a job script or its stem."""
    for i, st in enumerate(stages):
        script = Path(st.argv[0]).name
        if from_stage in (st.name, script, script.removesuffix(".py")):
            return i
    raise KeyError(from_stage)


def critical_path(stages: list[Stage]) -> dict[str, float]:
    """Minutes from each stage's start to the end of its longest chain of
    dependents: the launch priority."""
    dependents: dict[str, list[Stage]] = {st.name: [] for st in stages}
    for st in stages:
        for d in (*st.needs, *st.after):
            dependents[d].append(st)

    @cache
    def tail(name: str, minutes: float) -> float:
        return minutes + max((tail(s.name, s.minutes) for s in dependents[name]), default=0)

    return {st.name: tail(st.name, st.minutes) for st in stages}


class Events:
    """Stage events for lib.sh on fd 3; a no-op when fd 3 is closed."""

    def __init__(self) -> None:
        try:
            self.out = os.fdopen(3, "w", buffering=1)
        except OSError:
            self.out = None

    def __call__(self, *words: str) -> None:
        if self.out is not None:
            self.out.write(" ".join(words) + "\n")


async def run_stage(st: Stage) -> bool:
    print(f"== {st.name}: {' '.join(st.argv)}", flush=True)
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        *st.argv,
        cwd=BACKEND_ROOT,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        limit=1 << 22,
    )
    assert proc.stdout is not None
    try:
        async for raw in proc.stdout:
            print(f"[{st.name}] {raw.decode(errors='replace').rstrip()}", flush=True)
        return await proc.wait() == 0
    except BaseException:
        if proc.returncode is None:
            proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), 5)
            except TimeoutError:
                proc.kill()
                await proc.wait()
        raise


async def run(stages: list[Stage], start: int, limit: int) -> int:
    events = Events()
    priority = critical_path(stages)
    done: set[str] = {st.name for st in stages[:start]}
    bad: set[str] = set()  # failed or skipped
    pending = sorted(stages[start:], key=lambda st: -priority[st.name])
    running: dict[asyncio.Task[bool], Stage] = {}
    in_use: dict[str, int] = {}
    # The --from that reruns everything not yet done: the first stage, in
    # list order, that has not succeeded.
    last_resume = stages[start].name
    events("resume", last_resume)

    def group_free(st: Stage) -> bool:
        return all(in_use.get(g, 0) < GROUP_LIMITS.get(g.split(":")[0], 1) for g in st.groups)

    while pending or running:
        # Launch to a fixed point: a skip can unblock or skip later stages.
        changed = True
        while changed:
            changed = False
            for st in list(pending):
                missing = [d for d in st.needs if d in bad]
                if missing:
                    pending.remove(st)
                    bad.add(st.name)
                    print(f"== {st.name}: skipped (needs {','.join(missing)})", flush=True)
                    events("skip", st.name, ",".join(missing))
                    changed = True
                    continue
                if len(running) >= limit or not group_free(st):
                    continue
                if not all(d in done or d in bad for d in (*st.needs, *st.after)):
                    continue
                pending.remove(st)
                for g in st.groups:
                    in_use[g] = in_use.get(g, 0) + 1
                events("start", st.name)
                running[asyncio.create_task(run_stage(st))] = st
                changed = True
        if not running:
            break
        finished, _ = await asyncio.wait(running, return_when=asyncio.FIRST_COMPLETED)
        for task in finished:
            st = running.pop(task)
            for g in st.groups:
                in_use[g] -= 1
            try:
                ok = task.result()
            except Exception as exc:
                print(f"== {st.name}: runner error {exc!r}", flush=True)
                ok = False
            if ok:
                done.add(st.name)
                events("ok", st.name)
            else:
                bad.add(st.name)
                print(f"== {st.name}: FAILED", flush=True)
                events("fail", st.name)
        resume = next((s.name for s in stages[start:] if s.name in bad or s.name not in done), "-")
        if resume != last_resume:
            events("resume", resume)
            last_resume = resume
    return 1 if bad else 0


async def plan(wave: str) -> list[Stage]:
    if wave == "refresh_wave":
        return refresh_stages()
    from jobs.bootstrap import hosted_codes

    codes = await hosted_codes()
    if not codes:
        raise SystemExit("source_wave: no active institutions")
    return source_stages(codes)


def main(argv: list[str]) -> int:
    if not argv or argv[0] not in ("source_wave", "refresh_wave"):
        print(
            "usage: wave_dag.py source_wave|refresh_wave [--from STAGE] [--plan]", file=sys.stderr
        )
        return 2
    wave, rest = argv[0], argv[1:]
    from_stage = None
    if "--from" in rest:
        i = rest.index("--from")
        if i + 1 >= len(rest):
            print(f"{wave}: --from needs a stage name", file=sys.stderr)
            return 2
        from_stage = rest[i + 1]
    stages = asyncio.run(plan(wave))
    check_order(stages)
    if "--plan" in rest:
        prio = critical_path(stages)
        for st in stages:
            print(
                f"{st.name}  needs={','.join(st.needs) or '-'}  after={','.join(st.after) or '-'}"
                f"  groups={','.join(st.groups) or '-'}  path={prio[st.name]:.0f}m"
            )
        return 0
    start = 0
    if from_stage is not None:
        try:
            start = resolve_from(stages, from_stage)
        except KeyError:
            names = " ".join(st.name for st in stages)
            print(f"{wave}: unknown --from stage '{from_stage}' (stages: {names})", file=sys.stderr)
            return 2
    limit = int(os.environ.get("JB_WAVE_CONCURRENCY", "3"))
    return asyncio.run(run(stages, start, max(1, limit)))


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
