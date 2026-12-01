"""Initial-deployment pipeline: every job as a dependency DAG, one command.

Designed for a fresh database. docker compose boots this once via the
`bootstrap` service; in auto mode (default) it exits fast when the plan
has demonstrably completed (journals present AND the embeddings step's
harvest_state marker), and refuses to skip a partial bootstrap. Restarts
of a complete deployment are cheap. Independent steps run concurrently
(the journals sweep dominates wall time while Pure/OpenAPC/deal scrapes
run beside it). Every step is an idempotent standalone job; a failure
stops new steps from starting and names the failed ones.

Two layers: global steps build the shared core once (journals universe,
deal register, OpenAPC, Scimago, ISSN-L); per-institution steps run once
for every hosted institution (Pure, enrich, OpenAIRE, stats). Embeddings
are institution-neutral and run last. `--institution CODE` runs only that
institution's layer (onboarding = one institutions row + this).

Usage: uv run python jobs/bootstrap.py [--always] [--from STEP]
       uv run python jobs/bootstrap.py --institution rug
"""

import asyncio
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.common import ensure_home_institution, openalex_credits_remaining
from journal_browser.ingest import IngestSession
from journal_browser.models import HarvestRun, HarvestState, Journal
from journal_browser.queries import get_active_institutions

BACKEND_ROOT = Path(__file__).resolve().parent.parent

# Topological order (also the --from resume order). DEPS gates concurrency.
GLOBAL_STEPS: list[tuple[str, list[str]]] = [
    # The full listing sweep: the default credit-free route only seeds deal
    # ISSNs and works-referenced journals, which a fresh database has none of.
    ("journals", ["jobs/harvest_journals.py", "--sweep-all"]),
    ("publishers", ["jobs/harvest_publishers.py"]),
    ("deals-openaccess-nl", ["jobs/scrape_openaccess_nl.py"]),
    ("deals-jct", ["jobs/ingest_jct.py"]),
    # hosted institutions' own agreements (OA Forward registry)
    ("deals-oaforward", ["jobs/ingest_oaforward.py"]),
    ("openapc", ["jobs/ingest_openapc.py"]),
    # pattern derivation needs publisher names; matching needs both sources
    ("deals-reconcile", ["jobs/reconcile.py"]),
    ("deals-issn-l", ["jobs/backfill_issn_l.py"]),
    # the Portal pass resolves what the issn_map sweep could not
    ("deals-issn-portal", ["jobs/harvest_issn_portal.py"]),
    # registry links for publishers without one (external-id match)
    ("publisher-ror", ["jobs/harvest_publisher_ror.py"]),
    ("scimagojr", ["jobs/ingest_scimagojr.py"]),
    ("flags", ["jobs/backfill_flags.py"]),
    # needs is_oa/apc_prices (journals) + latest_apc_euro (openapc denorm)
    ("oa-colors", ["jobs/harvest_oa_colors.py"]),
    # DOAJ canon sweep: OA-model truth; stamps doaj_* on journals
    ("doaj", ["jobs/harvest_doaj.py"]),
    # Wikidata gap fill: needs the journals universe and the DOAJ sweep
    # done, so it only fills what neither source provided.
    ("wikidata-journals", ["jobs/harvest_wikidata_journals.py"]),
    # Crossref journal records for the deal + recommended pool
    ("crossref-journals", ["jobs/harvest_crossref_journals.py"]),
    # ISO 4 short titles from the LTWA table, over all journals
    ("ltwa-abbrevs", ["jobs/harvest_ltwa_abbrevs.py"]),
]

# Every step after "journals" that writes the journals table runs one at a
# time, in listed order: these jobs update journal rows in long
# transactions, and two at once deadlock (a fresh bootstrap on 2026-12-01
# lost scimagojr to a deadlock against its neighbours). The deal scrapes,
# OpenAPC and the institutions' repository harvests still run beside the
# journals sweep, which dominates the wall time.
GLOBAL_DEPS: dict[str, list[str]] = {
    "journals": [],
    "publishers": ["journals"],  # lineage resolves source_records host orgs
    "deals-openaccess-nl": [],
    "deals-jct": [],
    "deals-oaforward": [],
    "openapc": [],  # aggregates are ISSN-keyed, no journals needed
    "deals-reconcile": ["publishers", "deals-openaccess-nl", "deals-jct"],
    "deals-issn-l": ["deals-reconcile"],
    "deals-issn-portal": ["deals-issn-l"],
    "publisher-ror": ["publishers"],  # writes publishers only
    "scimagojr": ["deals-issn-portal"],  # resolves ISSNs against the universe
    "flags": ["scimagojr"],  # works_2020_plus / last_active_year recompute
    "oa-colors": ["flags", "openapc"],
    # the sweep stamps OA candidates, which journals ingest creates
    "doaj": ["oa-colors"],
    "wikidata-journals": ["doaj"],
    "crossref-journals": ["wikidata-journals"],
    "ltwa-abbrevs": ["crossref-journals"],
}

#: The last journals writer of the global layer; per-institution steps that
#: update journal rows (stats and everything after it) wait for it.
GLOBAL_JOURNALS_TAIL = "ltwa-abbrevs"

#: Per-institution layer, in order. Every step takes --institution CODE.
INST_STEPS: list[tuple[str, list[str]]] = [
    ("pure", ["jobs/harvest_pure.py", "--full-sweep"]),
    # CERIF enrichment + pure author lists (work_pure_authors) for the
    # standalone author path; orgunits + persons build the org tree and
    # the roster canon. Independent of the works sweep; sequenced after it
    # so the OAI endpoint sees one heavy client at a time.
    ("pure-cerif", ["jobs/harvest_pure.py", "--cerif"]),
    ("pure-entities", ["jobs/harvest_pure_entities.py"]),
    ("enrich", ["jobs/enrich_works.py"]),
    ("openaire", ["jobs/harvest_openaire.py"]),
    # Derived per-work OpenAIRE facts store (diamond flag, usage, FOS,
    # projects); must precede stats so the denorm diamond flag refresh
    # sees fresh facts.
    ("openaire-facts", ["jobs/derive_openaire_facts.py"]),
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
    # ORCID evidence for the identity cascade: orcid-works pairs and
    # employment affiliations, before author-ids reads them.
    ("author-orcid", ["jobs/harvest_author_orcid.py"]),
    # Author identity resolution (the ported cascade; runs with no DSN).
    ("author-ids", ["jobs/resolve_author_ids.py"]),
    # Author roster + edges from the source adapter (local tables by
    # default; the ut-metadata DSN is an opt-in accelerator).
    ("authors", ["jobs/ingest_authors.py"]),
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
    "enrich": ["pure"],
    # DOI-to-work matching reads the institution's works
    "openaire": ["pure", "deals-issn-l"],
    "openaire-facts": ["openaire"],
    "stats": ["enrich", "openaire", "openaire-facts", "openapc", GLOBAL_JOURNALS_TAIL],
    "reconcile": ["stats", "deals-reconcile"],
    "openalex-works": ["stats"],
    "pure-authors": ["pure-cerif", "openalex-works"],
    "author-orcid": ["pure-authors"],
    "author-ids": ["openalex-works", "pure-entities", "pure-cerif", "pure-authors", "author-orcid"],
    "authors": ["author-ids", "reconcile"],
    "openaire-persons": ["author-orcid", "reconcile"],
    # The agency split runs after the OpenAlex/Crossref rungs; preprints
    # only needs DOI-less works; the ORCID sweep needs the author roster.
    "enrich-datacite": ["enrich"],
    "preprints": ["pure"],
    "research-outputs": ["authors"],
}

#: Institution-neutral, so it runs once after every stats layer.
EMBEDDINGS_STEP = ("embeddings", ["jobs/embed_journals.py"])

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


async def _bootstrap_progress(session: AsyncSession) -> tuple[bool, bool]:
    """(journals_present, plan_completed) from persisted rows.

    A completed plan run writes its own marker (harvest_state: local/
    bootstrap_plan), so the signal belongs to the plan runner, not to any
    single step: a standalone embeddings run on a partial database cannot
    mark the plan complete. Journals without the marker means a bootstrap
    started and died partway.
    """
    journals = await session.scalar(select(func.count()).select_from(Journal))
    plan_done = await session.scalar(
        select(func.count())
        .select_from(HarvestState)
        .where(
            HarvestState.source == "local",
            HarvestState.entity_type == "bootstrap_plan",
            HarvestState.status == "completed",
        )
    )
    return bool(journals), bool(plan_done)


async def bootstrap_progress() -> tuple[bool, bool]:
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        progress = await _bootstrap_progress(session)
    await engine.dispose()
    return progress


async def _record_plan_complete(mode: str, step_count: int) -> None:
    """Persist the plan-completion marker; the auto-skip keys on it."""
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        ingest = IngestSession(session)
        await ingest.start_run("local", "bootstrap_plan", mode, {"steps": step_count})
        await ingest.finish_run("completed", {"steps": step_count})
        await session.commit()
    await engine.dispose()


async def _budget_stops(session: AsyncSession, since: datetime) -> list[str]:
    """Harvest runs since `since` that stopped at the OpenAlex budget reserve."""
    rows = await session.execute(
        select(HarvestRun.source, HarvestRun.entity_type)
        .where(
            HarvestRun.started_at >= since,
            HarvestRun.stats.has_key("openalex_reserve_stop"),
        )
        .distinct()
    )
    return sorted(f"{source}/{entity}" for source, entity in rows.all())


async def budget_stops(since: datetime) -> list[str]:
    """Steps a spent OpenAlex budget cut short during this plan. Credit-priced
    stages stop "cleanly" at the reserve, which suits a nightly wave but
    leaves a first boot partial. Not every gate records the stop in its run
    stats, so a remaining budget below the reserve counts too: it stays
    there until the 00:00 UTC reset."""
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        stopped = await _budget_stops(session, since)
    await engine.dispose()
    remaining = await openalex_credits_remaining()
    if remaining is not None and remaining < get_settings().openalex_reserve_usd:
        stopped.append(f"budget below reserve at the end (${remaining:.4f} left)")
    return stopped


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
    started = time.monotonic()
    print(f"bootstrap[{name}]: {' '.join(job_args)}", flush=True)
    proc = await asyncio.create_subprocess_exec(sys.executable, *job_args, cwd=BACKEND_ROOT)
    code = await proc.wait()
    elapsed = time.monotonic() - started
    if code != 0:
        print(f"bootstrap[{name}]: FAILED (exit {code})", flush=True)
        return False
    print(f"bootstrap[{name}]: done in {elapsed:.0f}s", flush=True)
    return True


def build_plan(codes: list[str], only_institution: str | None) -> tuple[list, dict]:
    """(steps, deps) for the run: global layer, per-institution layers,
    the funder chain, the work-signal fills, embeddings last.
    only_institution drops the global layer, the shared chains, and
    embeddings (they are shared and already built)."""
    steps = list(GLOBAL_STEPS)
    deps = dict(GLOBAL_DEPS)
    stats_names: list[str] = []
    for code in codes:
        for name, job_args in INST_STEPS:
            full = f"{name}:{code}"
            steps.append((full, [*job_args, "--institution", code]))
            deps[full] = [dep if dep in GLOBAL_DEPS else f"{dep}:{code}" for dep in INST_DEPS[name]]
            if name == "stats":
                stats_names.append(full)
    if only_institution is None:
        funder_dep_names = [name for name, _ in FUNDER_STEPS]
        for i, (name, job_args) in enumerate(FUNDER_STEPS):
            steps.append((name, job_args))
            # work-funders waits for every institution's works (the stats
            # step is the layer's tail gate, same as embeddings); each
            # later funder step waits on the previous one.
            deps[name] = list(stats_names) if i == 0 else [funder_dep_names[i - 1]]
        signal_dep_names = [name for name, _ in SIGNAL_STEPS]
        for i, (name, job_args) in enumerate(SIGNAL_STEPS):
            steps.append((name, job_args))
            # The signal fills read every institution's works and store
            # rows (the stats gate, same as the funder chain); each
            # later signal step waits on the previous one.
            deps[name] = list(stats_names) if i == 0 else [signal_dep_names[i - 1]]
        steps.append(EMBEDDINGS_STEP)
        deps[EMBEDDINGS_STEP[0]] = stats_names
    else:
        wanted = {f"{name}:{only_institution}" for name, _ in INST_STEPS}
        steps = [s for s in steps if s[0] in wanted]
        # Global-layer deps (deals-issn-l, openapc, ...) are not part of this
        # plan; their outputs already exist in this database, so drop them or
        # run_parallel would wait forever and silently skip the step.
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
            task = asyncio.create_task(run_step(name, dict(steps)[name]))
            running[task] = name
        if not running:  # only unsatisfiable steps left
            break
        done_tasks, _ = await asyncio.wait(running, return_when=asyncio.FIRST_COMPLETED)
        for task in done_tasks:
            name = running.pop(task)
            try:
                ok = task.result()
            except Exception:
                ok = False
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
        has_journals, plan_done = await bootstrap_progress()
        if has_journals and plan_done:
            print("bootstrap: journals present, nothing to do (use --always to force)")
            return 0
        if has_journals:
            print(
                "bootstrap: partial bootstrap detected (journals present, "
                "no plan ever completed); auto-skip refused. "
                "Repair with --from <step>, or force a full rerun with --always.",
                file=sys.stderr,
            )
            return 1
    steps, deps = build_plan(codes, only_institution)
    plan_started = datetime.now(UTC)
    # --from is repair mode: serial, in listed order
    if resume_from is not None:
        rc = await run_serial(steps, deps, normalize_from(resume_from, steps))
    else:
        rc = await run_parallel(steps, deps)
    if rc == 0:
        stopped = await budget_stops(plan_started)
        if stopped:
            print(
                "bootstrap: the OpenAlex daily budget ran out during the plan, so "
                f"these steps stored partial data: {', '.join(stopped)}. Rerun after "
                "the 00:00 UTC reset with --always (or a key with more budget).",
                flush=True,
            )
            rc = 1
    if rc == 0:
        mode_name = "repair" if resume_from else ("institution" if only_institution else "full")
        await _record_plan_complete(mode_name, len(steps))
    return rc


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
