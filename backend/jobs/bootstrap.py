"""Initial-deployment pipeline: every job as a dependency DAG, one command.

Designed for a fresh database. docker compose boots this once via the
`bootstrap` service; in auto mode (default) it exits fast when the plan
has demonstrably completed (journals present AND the plan's harvest_state
marker), and refuses to skip a partial bootstrap. Restarts of a complete
deployment are cheap. Independent steps run concurrently; every step is an
idempotent standalone job; a failure stops new steps from starting and
names the failed ones.

Two layers: global steps build the shared core once (journals universe,
deal register, OpenAPC, Scimago, ISSN-L); per-institution steps run once
for every hosted institution (Pure, enrich, OpenAIRE, stats). `--institution
CODE` runs only that institution's layer (onboarding = one institutions
row + this).

The journals sweep is the long pole (about 75 minutes). Steps derived from
journal rows do not wait for it: they follow it (FOLLOWERS, harvest/
follow.py), rerunning on the journals that landed since their last run
whenever a batch's worth has arrived, and once more after the sweep ends.
Every writer that can overlap another takes the journals write lock; the
rest are ordered by their dependencies.

A step that stops at the OpenAlex daily budget does not fail the plan: it
registers itself as paused (harvest/follow.py), the plan completes with
the data harvested so far, and jobs/resume_paused.py continues the paused
steps after the 00:00 UTC budget reset (first stage of the nightly wave).

Usage: uv run python jobs/bootstrap.py [--always] [--from STEP]
       uv run python jobs/bootstrap.py --institution rug
"""

import asyncio
import contextlib
import json
import os
import sys
import time
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.common import ensure_home_institution
from journal_browser.harvest.follow import (
    PLAN_COMMAND_ENV,
    PLAN_STEP_ENV,
    latest_seq,
    paused_steps,
    watermark,
)
from journal_browser.ingest import IngestSession
from journal_browser.models import HarvestState, Journal
from journal_browser.queries import get_active_institutions

BACKEND_ROOT = Path(__file__).resolve().parent.parent

#: The producer the followers track.
FOLLOWED = "journals"

#: Follower steps (harvest/follow.py) and the number of new journals that
#: triggers another run while the sweep lands pages. Each run's fixed cost
#: (process start, the export/CSV/table/model load) sets the size.
FOLLOWERS: dict[str, int] = {
    "scimagojr": 20_000,
    "flags": 20_000,
    "doaj": 20_000,
    "ltwa-abbrevs": 20_000,
    "embeddings": 10_000,
}
#: Seconds between a follower's checks for new journals.
FOLLOW_POLL_S = 30

# Topological order (also the --from resume order). DEPS gates concurrency.
GLOBAL_STEPS: list[tuple[str, list[str]]] = [
    # ECB exchange rates first: refresh_apcs (the journals sweep, openapc,
    # doaj) converts APC prices through currency.py, which reads the newest
    # landed zip (harvest/ecb_rates.py) and falls back to the bundled wheel
    # table while nothing is landed.
    ("ecb-rates", ["jobs/fetch_ecb_rates.py"]),
    # The full listing sweep: the default credit-free route only seeds deal
    # ISSNs and works-referenced journals, which a fresh database has none of.
    ("journals", ["jobs/harvest_journals.py", "--sweep-all"]),
    ("deals-openaccess-nl", ["jobs/scrape_openaccess_nl.py"]),
    ("deals-jct", ["jobs/ingest_jct.py"]),
    # hosted institutions' own agreements (OA Forward registry)
    ("deals-oaforward", ["jobs/ingest_oaforward.py"]),
    # JISC policy feed raw records; needs JB_JISC_API_KEY, skips cleanly
    # without it. jisc-normalize below does the journal-row writes.
    ("jisc", ["jobs/harvest_jisc.py"]),
    ("openapc", ["jobs/ingest_openapc.py"]),
    # Followers of the journals sweep.
    ("scimagojr", ["jobs/ingest_scimagojr.py", "--follow"]),
    ("flags", ["jobs/backfill_flags.py", "--follow"]),
    # DOAJ canon: OA-model truth; stamps doaj_* on journals
    ("doaj", ["jobs/harvest_doaj.py", "--follow"]),
    # Opindx OJF citation-impact scores per canonical journal (one CSV
    # year per run); feeds the opindx discrepancy pass.
    ("opindx", ["jobs/harvest_opindx.py"]),
    # bibliocanon venue fusion over the stored DOAJ + OpenAlex records
    # (harvest/venue_fusion.py): stamps fused_has_apc / fused_oa_model.
    ("venue-fusion", ["jobs/fuse_venues.py"]),
    # ISO 4 short titles from the LTWA table
    ("ltwa-abbrevs", ["jobs/harvest_ltwa_abbrevs.py", "--follow"]),
    # Title + topics now; the works-stats titles join in embeddings-refresh.
    ("embeddings", ["jobs/embed_journals.py", "--follow"]),
    ("publishers", ["jobs/harvest_publishers.py"]),
    # registry links for publishers without one (external-id match)
    ("publisher-ror", ["jobs/harvest_publisher_ror.py"]),
    # pattern derivation needs publisher names; matching needs both sources
    ("deals-reconcile", ["jobs/reconcile.py"]),
    ("deals-issn-l", ["jobs/backfill_issn_l.py"]),
    # the Portal pass resolves what the issn_map sweep could not
    ("deals-issn-portal", ["jobs/harvest_issn_portal.py"]),
    # needs is_oa/apc_prices (journals) + latest_apc_euro (openapc denorm)
    ("oa-colors", ["jobs/harvest_oa_colors.py"]),
    # jisc_* tables + the journals.jisc_* stamps by ISSN; updates journal
    # rows without the write lock, so it runs after every journals writer
    # above (it is GLOBAL_JOURNALS_TAIL).
    ("jisc-normalize", ["jobs/normalize_jisc.py"]),
]

# The steps from "publishers" on update journal rows without the write
# lock, so they wait for every writer that can run beside the sweep (the
# sweep, its followers and OpenAPC's APC refresh) and run one at a time.
# The deal-register ISSN steps need the whole universe anyway: run earlier,
# they would ask the ISSN Portal for ISSNs the sweep still brings.
# jisc-normalize stamps journal rows too; it runs last of the layer, so
# the per-institution stats only needs to wait for GLOBAL_JOURNALS_TAIL.
GLOBAL_DEPS: dict[str, list[str]] = {
    "ecb-rates": [],
    # The sweep's APC refresh converts prices, so it starts on a loaded
    # rate table; the download costs seconds against the sweep's minutes.
    "journals": ["ecb-rates"],
    "venue-fusion": ["doaj", "journals"],
    # Score rows key on the dataset's reviewed identities; comparing them
    # against journals only makes sense after the sweep loaded the universe.
    "opindx": ["journals"],
    "deals-openaccess-nl": [],
    "deals-jct": [],
    "deals-oaforward": [],
    "openapc": ["ecb-rates"],  # aggregates are ISSN-keyed, no journals needed; converts prices
    **{name: [] for name in FOLLOWERS},  # they start with the sweep
    "publishers": ["journals", "openapc", *FOLLOWERS],
    "publisher-ror": ["publishers"],  # writes publishers only
    "deals-reconcile": ["publishers", "deals-openaccess-nl", "deals-jct"],
    "deals-issn-l": ["deals-reconcile"],
    "deals-issn-portal": ["deals-issn-l"],
    "oa-colors": ["deals-issn-portal"],
    "jisc": [],
    "jisc-normalize": ["jisc", "oa-colors"],
}

#: The last journals writer of the global layer; per-institution steps that
#: update journal rows (stats and everything after it) wait for it.
GLOBAL_JOURNALS_TAIL = "jisc-normalize"

#: Per-institution layer, in order. Every step takes --institution CODE.
INST_STEPS: list[tuple[str, list[str]]] = [
    ("pure", ["jobs/harvest_pure.py", "--full-sweep"]),
    # CERIF enrichment + pure author lists (work_pure_authors) for the
    # standalone author path; orgunits + persons build the org tree and
    # the roster canon. Independent of the works sweep; sequenced after it
    # so the OAI endpoint sees one heavy client at a time.
    ("pure-cerif", ["jobs/harvest_pure.py", "--cerif"]),
    ("pure-entities", ["jobs/harvest_pure_entities.py"]),
    # Owner-approved parent edges for orgs the OAI snapshot lists
    # parentless: tracked file backend/data/org_edges/<code>.yaml; the
    # orgs rebuild deletes pure_org_parents through the FK cascade.
    ("org-edges", ["jobs/apply_org_edges.py"]),
    ("enrich", ["jobs/enrich_works.py"]),
    ("openaire", ["jobs/harvest_openaire.py"]),
    # Derived per-work OpenAIRE facts store (diamond flag, usage, FOS,
    # projects); must precede stats so the denorm diamond flag refresh
    # sees fresh facts.
    ("openaire-facts", ["jobs/derive_openaire_facts.py"]),
    # Per-DOI enrichment for works the identity match missed.
    ("openaire-enrich", ["jobs/harvest_openaire_enrich.py"]),
    ("stats", ["jobs/harvest_stats.py"]),
    # Participation derive + coverage flags: makes onboarding (one row +
    # this layer) self-sufficient without rerunning global deal merging.
    ("reconcile", ["jobs/reconcile.py"]),
    # Normalized store over the harvested OpenAlex works (works_stats
    # payloads): authorship edges, openalex-only merge, journal works tab.
    ("openalex-works", ["jobs/build_openalex_works.py"]),
    # Full-replace of work_pure_authors edges from the latest stored
    # cerif records: covers works whose cerif record landed before its
    # works row or before author extraction existed. Must precede
    # author-ids, which iterates the edges.
    ("pure-authors", ["jobs/backfill_pure_authors.py"]),
    # Author identity resolution (the ported cascade; runs with no DSN).
    ("author-ids", ["jobs/resolve_author_ids.py"]),
    # Author roster + edges from the source adapter (local tables by
    # default; the ut-metadata DSN is an opt-in accelerator).
    ("authors", ["jobs/ingest_authors.py"]),
    # ORCID evidence over the roster authors: orcid-works pairs and
    # employment affiliations. Openaire-persons reads it here; the next
    # nightly wave re-runs identity resolution with it as accelerator.
    ("author-orcid", ["jobs/harvest_author_orcid.py"]),
    # OpenAIRE person records by stored ORCID: author page evidence.
    ("openaire-persons", ["jobs/harvest_openaire_persons.py"]),
    # DataCite rung of the enrichment ladder: DOI registration agencies
    # for the DOIs both OpenAlex and Crossref missed.
    ("enrich-datacite", ["jobs/harvest_enrich_datacite.py"]),
    # arXiv / bioRxiv / medRxiv DOI backfill for DOI-less works.
    ("preprints", ["jobs/harvest_preprints.py"]),
    # Datasets and software by creator ORCID (DataCite + Zenodo); needs
    # the author roster and its ORCIDs.
    ("research-outputs", ["jobs/harvest_research_outputs.py"]),
]

#: Per-institution dependencies: names within an institution are prefixed
#: "step:code"; cross-layer deps name global steps.
INST_DEPS: dict[str, list[str]] = {
    "pure": [],
    "pure-cerif": ["pure"],
    "pure-entities": ["pure"],
    "org-edges": ["pure-entities"],
    "enrich": ["pure"],
    # DOI-to-work matching reads the institution's works
    "openaire": ["pure", "deals-issn-l"],
    "openaire-facts": ["openaire"],
    "openaire-enrich": ["openaire"],
    "stats": ["enrich", "openaire", "openaire-facts", "openapc", GLOBAL_JOURNALS_TAIL],
    "reconcile": ["stats", "deals-reconcile"],
    "openalex-works": ["stats"],
    "pure-authors": ["pure-cerif", "openalex-works"],
    "author-orcid": ["authors"],
    "author-ids": ["openalex-works", "pure-entities", "org-edges", "pure-cerif", "pure-authors"],
    "authors": ["author-ids", "reconcile"],
    "openaire-persons": ["authors", "author-orcid"],
    # The agency split runs after the OpenAlex/Crossref rungs; preprints
    # only needs DOI-less works; the ORCID sweep needs the author roster.
    "enrich-datacite": ["enrich"],
    "preprints": ["pure"],
    "research-outputs": ["authors"],
}

#: Institution-neutral full embeddings pass once every institution's works
#: stats landed: the follower embedded title + topics, and this pass only
#: re-embeds the journals whose most-cited works changed their text.
EMBEDDINGS_REFRESH_STEP = ("embeddings-refresh", ["jobs/embed_journals.py"])

#: Institution-neutral funder chain, run once after the per-institution
#: layer so a fresh deployment fills /funders without a manual wave:
#: work funders read every institution's works by DOI (free singletons);
#: funder awards match the stored award numbers against OpenAlex awards
#: (budget-gated list requests); OpenAlex funders gap-fill from
#: work_funders rows; OpenAIRE funders is an independent curated canon
#: pull.
FUNDER_STEPS: list[tuple[str, list[str]]] = [
    ("work-funders", ["jobs/harvest_work_funders.py"]),
    ("funder-awards", ["jobs/harvest_funder_awards.py"]),
    ("openalex-funders", ["jobs/harvest_openalex_funders.py"]),
    ("openaire-funders", ["jobs/harvest_openaire_funders.py"]),
]

#: Institution-neutral work-signal fills, run once after the funder
#: chain (they read the built openalex_works store and the works
#: table): OpenCitations counts for DOIs OpenAlex misses, Crossref
#: retraction checks for the flagged DOIs, Europe PMC answers for every
#: canonical DOI. Each job self-skips once its per-DOI stores are fresh,
#: so the nightly waves keep them current afterwards.
SIGNAL_STEPS: list[tuple[str, list[str]]] = [
    ("work-citations", ["jobs/harvest_work_citations.py"]),
    ("work-retractions", ["jobs/harvest_work_retractions.py"]),
    ("work-fulltext", ["jobs/harvest_work_fulltext.py"]),
    # The cited-works harvest, last of the chain: it reads the confirmed
    # work identities the institution's enrich step wrote and the deals the
    # global layer reconciled (both gated through stats). $0 singleton
    # GETs; initial bootstrap seeds 2020 to present capped at
    # cited_works_nightly_limit (50k), and only runs when
    # JB_ENABLE_CITED_WORKS=true.
    ("cited-works", ["jobs/harvest_cited_works.py"]),
]

#: Institution-neutral collaboration chain, run once after the signal
#: fills: partner links from the stored OpenAlex and OpenAIRE work
#: payloads, the ROR records of new and stale partners (free, no key,
#: --dump-latest refreshes every partner from the monthly Zenodo dump),
#: then Scholexplorer dataset/software links and OpenAIRE Graph links for
#: institutional work DOIs (paced backlogs the nightly waves keep current
#: afterwards).
COLLAB_STEPS: list[tuple[str, list[str]]] = [
    ("work-partners", ["jobs/derive_work_partners.py"]),
    ("ror", ["jobs/harvest_ror.py", "--dump-latest"]),
    ("scholix", ["jobs/harvest_scholix.py"]),
    ("openaire-links", ["jobs/harvest_openaire_links.py"]),
]

#: Journal gap fills nothing else reads, last and off the critical path:
#: Wikidata homepage/language for what DOAJ and OpenAlex left empty (capped
#: per run; the weekly source wave cycles the rest), and Crossref journal
#: records for the deal + recommended pool. Both take the write lock.
ENRICH_STEPS: list[tuple[str, list[str]]] = [
    ("wikidata-journals", ["jobs/harvest_wikidata_journals.py"]),
    ("crossref-journals", ["jobs/harvest_crossref_journals.py"]),
]


async def _hosted_codes(session: AsyncSession) -> list[str]:
    """Codes of the hosted institutions, seeding the env-configured home
    institution first: on a fresh database no job has created its row yet,
    and without it the plan would have no per-institution layer."""
    await ensure_home_institution(session)
    await session.commit()
    return [inst.code for inst in await get_active_institutions(session) if inst.code]


async def hosted_codes() -> list[str]:
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        codes = await _hosted_codes(session)
    await engine.dispose()
    return codes


#: Plan markers (harvest_state local / bootstrap_plan / <mode>) that count
#: as a completed phase. "full" and "backfill" (seeded for deployments that
#: predate the marker) cover both phases.
PHASE_MARKERS = {
    "core": ("core", "full", "backfill", "repair"),
    "enrich": ("enrich", "full", "backfill"),
    "all": ("full", "backfill"),
}


async def _bootstrap_progress(session: AsyncSession, phase: str = "all") -> tuple[bool, bool]:
    """(journals_present, phase_completed) from persisted rows.

    A completed plan run writes its own marker (harvest_state: local/
    bootstrap_plan, filter_set = its mode), so the signal belongs to the
    plan runner, not to any single step: a standalone embeddings run on a
    partial database cannot mark the plan complete. Journals without the
    marker means a bootstrap started and died partway.
    """
    journals = await session.scalar(select(func.count()).select_from(Journal))
    plan_done = await session.scalar(
        select(func.count())
        .select_from(HarvestState)
        .where(
            HarvestState.source == "local",
            HarvestState.entity_type == "bootstrap_plan",
            HarvestState.status == "completed",
            HarvestState.filter_set.in_(PHASE_MARKERS[phase]),
        )
    )
    return bool(journals), bool(plan_done)


async def bootstrap_progress(phase: str = "all") -> tuple[bool, bool]:
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        progress = await _bootstrap_progress(session, phase)
    await engine.dispose()
    return progress


async def _plan_end() -> list[str]:
    """The paused steps the plan leaves for jobs/resume_paused.py."""
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        paused = [step for step, _stats, _at in await paused_steps(session)]
    await engine.dispose()
    return paused


async def _record_plan_complete(mode: str, step_count: int, paused: list[str]) -> None:
    """Persist the plan-completion marker; the auto-skip keys on it."""
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        ingest = IngestSession(session)
        await ingest.start_run("local", "bootstrap_plan", mode, {"steps": step_count})
        await ingest.finish_run("completed", {"steps": step_count, "paused": paused})
        await session.commit()
    await engine.dispose()


def _step_after(args: list[str]) -> str | None:
    """Parse --from STEP; resume runs this step and everything after it."""
    if "--from" not in args:
        return None
    i = args.index("--from")
    if i + 1 >= len(args):
        print("bootstrap: --from requires a step name", file=sys.stderr)
        raise SystemExit(2)
    return args[i + 1]


async def run_step(name: str, job_args: list[str]) -> bool:
    if name == "cited-works" and not get_settings().enable_cited_works:
        print("bootstrap[cited-works]: skipped (JB_ENABLE_CITED_WORKS=false)", flush=True)
        return True
    started = time.monotonic()
    print(f"bootstrap[{name}]: {' '.join(job_args)}", flush=True)
    # A budget stop inside the job registers the step under this name and
    # command (harvest/follow.py record_plan_pause).
    env = {**os.environ, PLAN_STEP_ENV: name, PLAN_COMMAND_ENV: json.dumps(job_args)}
    proc = await asyncio.create_subprocess_exec(
        sys.executable, *job_args, cwd=BACKEND_ROOT, env=env
    )
    code = await proc.wait()
    elapsed = time.monotonic() - started
    if code != 0:
        print(f"bootstrap[{name}]: FAILED (exit {code})", flush=True)
        return False
    print(f"bootstrap[{name}]: done in {elapsed:.0f}s", flush=True)
    return True


async def run_follower(
    name: str,
    job_args: list[str],
    producer_done: asyncio.Event,
    threshold: int,
    aborted: asyncio.Event | None = None,
) -> bool:
    """Run a follower step while the producer lands journals: once at least
    `threshold` journals were stamped past the step's watermark, and once
    more after the producer ends (harvest/follow.py). If `aborted` is set,
    stop immediately without a catch-up pass."""
    started = time.monotonic()
    runs = 0
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    try:
        while True:
            if aborted is not None and aborted.is_set():
                print(
                    f"bootstrap[{name}]: stopped after {runs} runs (producer aborted)",
                    flush=True,
                )
                return True
            finished = producer_done.is_set()
            async with maker() as session:
                newest = await latest_seq(session)
                behind = newest - await watermark(session, name)
            if behind >= threshold or (finished and behind > 0):
                if not await run_step(name, [*job_args, "--upto", str(newest)]):
                    return False
                runs += 1
                continue
            if finished:
                elapsed = time.monotonic() - started
                print(
                    f"bootstrap[{name}]: caught up after {runs} runs in {elapsed:.0f}s", flush=True
                )
                return True
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(producer_done.wait(), FOLLOW_POLL_S)
    finally:
        await engine.dispose()


#: Per-institution steps the site does not need to open: the author roster
#: and its evidence, and datasets by author ORCID. With the shared tail
#: below they form the enrichment phase, which runs once the site is up.
ENRICH_INST_STEPS = frozenset(
    {
        "pure-authors",
        "author-orcid",
        "author-ids",
        "authors",
        "openaire-persons",
        "research-outputs",
    }
)


def is_enrichment(step: str) -> bool:
    """True for a step of the enrichment phase (runs after the site opens)."""
    name = step.split(":")[0]
    shared_tail = {
        n for chain in (FUNDER_STEPS, SIGNAL_STEPS, COLLAB_STEPS, ENRICH_STEPS) for n, _ in chain
    }
    return name in ENRICH_INST_STEPS or name in shared_tail or name == EMBEDDINGS_REFRESH_STEP[0]


def build_plan(
    codes: list[str], only_institution: str | None, phase: str = "all"
) -> tuple[list, dict]:
    """(steps, deps) for the run: global layer, per-institution layers,
    the funder chain, the work-signal fills, the collaboration chain, the
    embeddings refresh and the journal gap fills. only_institution drops
    the global layer and the shared tail (they are shared and already built). phase "core" keeps
    what the site needs to open, "enrich" the rest (is_enrichment)."""
    steps = list(GLOBAL_STEPS)
    deps = dict(GLOBAL_DEPS)
    stats_names: list[str] = []
    reconcile_names: list[str] = []
    openalex_works_names: list[str] = []
    for code in codes:
        for name, job_args in INST_STEPS:
            full = f"{name}:{code}"
            steps.append((full, [*job_args, "--institution", code]))
            deps[full] = [dep if dep in GLOBAL_DEPS else f"{dep}:{code}" for dep in INST_DEPS[name]]
            if name == "stats":
                stats_names.append(full)
            if name == "reconcile":
                reconcile_names.append(full)
            if name == "openalex-works":
                openalex_works_names.append(full)
    if only_institution is None:
        # The funder chain, the signal fills and the collaboration chain
        # read every institution's works (the stats step is the layer's
        # tail gate); signal steps also read openalex_works and
        # deal_institutions, so they wait on openalex-works and reconcile
        # as well. Each later step of a chain waits on the previous one.
        tail_gate = stats_names or [GLOBAL_JOURNALS_TAIL]
        signal_gate = [*tail_gate, *openalex_works_names, *reconcile_names]
        for chain in (FUNDER_STEPS, SIGNAL_STEPS, COLLAB_STEPS):
            gate = signal_gate if chain is SIGNAL_STEPS else tail_gate
            for i, (name, job_args) in enumerate(chain):
                steps.append((name, job_args))
                deps[name] = list(gate) if i == 0 else [chain[i - 1][0]]
        # After every institution's stats (the works-stats titles) and its
        # reconcile, which updates journal rows without the write lock.
        steps.append(EMBEDDINGS_REFRESH_STEP)
        deps[EMBEDDINGS_REFRESH_STEP[0]] = [*tail_gate, *reconcile_names]
        previous = EMBEDDINGS_REFRESH_STEP[0]
        for name, job_args in ENRICH_STEPS:
            steps.append((name, job_args))
            deps[name] = [previous]
            previous = name
        wanted = {
            name
            for name, _ in steps
            if phase == "all" or (phase == "enrich") == is_enrichment(name)
        }
    else:
        wanted = {f"{name}:{only_institution}" for name, _ in INST_STEPS}
    steps = [s for s in steps if s[0] in wanted]
    # Deps outside this plan (the global layer for one institution, the core
    # for the enrichment phase) already ran; drop them or run_parallel would
    # wait forever and silently skip the step.
    deps = {k: [d for d in v if d in wanted] for k, v in deps.items() if k in wanted}
    return steps, deps


async def run_serial(steps: list, deps: dict, from_step: str | None) -> int:
    started = time.monotonic()
    for name, job_args in steps:
        if from_step is not None and name != from_step:
            continue
        from_step = None
        if not await run_step(name, job_args):
            return 1
    print(f"bootstrap: complete in {(time.monotonic() - started) / 60:.0f}m", flush=True)
    return 0


async def run_parallel(steps: list, deps: dict) -> int:
    started = time.monotonic()
    by_name = dict(steps)
    producer_done = asyncio.Event()
    producer_aborted = asyncio.Event()
    running: dict[asyncio.Task, str] = {}
    done: set[str] = set()
    failed: list[str] = []
    pending = [name for name, _ in steps]
    while pending or running:
        # launch every step whose dependencies succeeded
        for name in list(pending):
            if failed or not all(dep in done for dep in deps[name]):
                continue
            pending.remove(name)
            if name in FOLLOWERS:
                job = run_follower(
                    name, by_name[name], producer_done, FOLLOWERS[name], producer_aborted
                )
            else:
                job = run_step(name, by_name[name])
            running[asyncio.create_task(job)] = name
        if not running:  # only unsatisfiable steps left
            break
        done_tasks, _ = await asyncio.wait(running, return_when=asyncio.FIRST_COMPLETED)
        for task in done_tasks:
            name = running.pop(task)
            try:
                ok = task.result()
            except Exception:
                ok = False
            if name == FOLLOWED:
                # Succeeded or paused: the followers catch up on whatever
                # it stored and finish. On failure, abort immediately
                # without a final catch-up pass.
                if not ok:
                    producer_aborted.set()
                producer_done.set()
            if ok:
                done.add(name)
            else:
                failed.append(name)
    if failed:
        print(f"bootstrap: FAILED steps: {', '.join(failed)}", flush=True)
        return 1
    print(f"bootstrap: complete in {(time.monotonic() - started) / 60:.0f}m", flush=True)
    return 0


def normalize_from(from_step: str, steps: list) -> str:
    """Resolve --from to a plan step name, failing loudly instead of silently
    skipping everything. Institution steps are qualified ("pure-cerif:ut");
    accept the bare step name when it resolves to exactly one plan entry."""
    if any(name == from_step for name, _ in steps):
        return from_step
    matches = [name for name, _ in steps if name.split(":")[0] == from_step]
    if len(matches) == 1:
        print(f"bootstrap: --from {from_step!r} resolved to {matches[0]!r}")
        return matches[0]
    print(
        f"bootstrap: no step named {from_step!r} in this plan "
        f"(institution steps are qualified, e.g. {from_step}:{'ut'})",
        file=sys.stderr,
    )
    raise SystemExit(2)


async def main() -> int:
    settings = get_settings()
    args = sys.argv[1:]
    mode = "always" if "--always" in args else settings.bootstrap
    resume_from = _step_after(args) if "--from" in args else None
    phase = "all"
    if "--phase" in args:
        i = args.index("--phase")
        phase = args[i + 1] if i + 1 < len(args) else ""
        if phase not in PHASE_MARKERS:
            print("bootstrap: --phase takes core, enrich or all", file=sys.stderr)
            return 2
    only_institution = None
    if "--institution" in args:
        i = args.index("--institution")
        if i + 1 >= len(args):
            print("bootstrap: --institution requires a code", file=sys.stderr)
            return 2
        only_institution = args[i + 1]
    if mode == "off" and only_institution is None:
        print("bootstrap: off (JB_BOOTSTRAP=off)")
        return 0
    codes = await hosted_codes()
    if only_institution is not None and only_institution not in codes:
        print(
            f"bootstrap: unknown or inactive institution {only_institution!r} "
            f"(hosted: {', '.join(codes) or 'none'})",
            file=sys.stderr,
        )
        return 2
    if "--from" not in args and "--institution" not in args and mode == "auto":
        if phase == "enrich":
            has_journals, core_done = await bootstrap_progress("core")
            if not (has_journals and core_done):
                print(
                    "bootstrap: the core phase has not completed; run it first "
                    "(jobs/bootstrap.py --phase core).",
                    file=sys.stderr,
                )
                return 1
        has_journals, plan_done = await bootstrap_progress(phase)
        if has_journals and plan_done:
            print(
                f"bootstrap: {phase} phase already complete, nothing to do (use --always to force)"
            )
            return 0
        if has_journals and phase != "enrich":
            print(
                "bootstrap: partial bootstrap detected (journals present, "
                "no plan ever completed); auto-skip refused. "
                "Repair with --from <step>, or force a full rerun with --always.",
                file=sys.stderr,
            )
            return 1
    steps, deps = build_plan(codes, only_institution, phase)
    # --from is repair mode: serial, in listed order
    if resume_from is not None:
        rc = await run_serial(steps, deps, normalize_from(resume_from, steps))
    else:
        rc = await run_parallel(steps, deps)
    if rc == 0:
        paused = await _plan_end()
        if paused:
            print(
                "bootstrap: the OpenAlex daily budget ran out; these steps stored "
                f"what they had and are paused: {', '.join(paused)}. The nightly "
                "wave continues them after the 00:00 UTC reset "
                "(jobs/resume_paused.py); the site serves the data harvested so far.",
                flush=True,
            )
        if resume_from:
            mode_name = "repair"
        elif only_institution:
            mode_name = "institution"
        else:
            mode_name = {"all": "full"}.get(phase, phase)
        await _record_plan_complete(mode_name, len(steps), paused)
    return rc


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
