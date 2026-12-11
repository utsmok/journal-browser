# Implementation plan for December 2026: cited addendum and web sources

Status: written on 2026-12-09 against `main` at `22b1b26`, and updated the same day with the owner's answers (section 9). As of 2026-12-11 the work has shipped on `main`: the web stages, the cited slices, and the bibliofabric backlog, with bibliofabric released to 0.17 (the commits from `61e4352` on; LTWA stayed on the HTML walk as decided). What remains is the wave 4 docs pass. It schedules three bodies of work in one agent session:

- `docs/plans/cited-works-v2.md`, the addendum of 2026-12-09 "complete citing years, open access per publisher, age mix and explainers". Its sections are cited below as "cited §N". Its section 8 defines slices 0 to 8.
- `docs/plans/web-sources-apis.md`, cited as "web §N". Its section 9 defines stages 0 to 7.
- The bibliofabric backlog of web §7, in the repository `/home/dockeruser/bibliofabric`, with its PyPI releases and the journal-browser changes that use them. The owner put it in scope on 2026-12-09.

The two plans stay the specification. This document decides who does what, in which order, how each delivery is checked, and when the live site changes. When this document and a plan disagree on a file, a symbol or a behaviour, the plan wins and the orchestrator fixes this document.

## 1. Roles

**Orchestrator.** The main agent of the session. It reads both plans in full before wave 0. It writes no feature code. It does:

- write each brief from the templates in section 7 and spawn the agents of a wave in one `task` call;
- check every delivery against section 6;
- run the full gates once per wave;
- commit with `commit.draft()`, one conventional commit per slice or stage;
- run `./deploy.sh` and the live checks;
- ask the owner before anything in section 3 that needs approval;
- keep the persistent notebook current: wave, slice states, commits, open issues.

The orchestrator may fix a small defect in a delivery itself (a missing test case, a lint error, a wrong message key) when that is faster than a second round. A defect that needs a design change goes back to the plan first, then to an agent.

**Implementers.** `code-implementer` agents, effort `lo` or `med` as listed per job. Each gets one slice or stage, a list of files it owns, and the acceptance checks. An implementer:

- edits only the files it owns, and lists any other file it had to touch in its report, with the reason;
- never commits, never runs `./deploy.sh`, never writes to the live database, and never runs a harvest against live;
- runs the narrow tests for its own files once at the end, and reports the command and the result;
- does not run `npm run build`, the full backend suite or the formatters on the whole tree, because parallel agents share the tree. The orchestrator runs those once per wave;
- reports the changed files, the tests added, what it could not do, and every place where the plan was wrong or silent.

**Scouts.** A `scout` agent may answer a read-only question during a wave, for example "which files still render a native `title=` explainer". Scouts have no shell, so they cannot run git or tests.

All agents work in the shared tree at `/home/dockeruser/journal-browser`. Parallel agents in one wave own disjoint files, which the tables in section 4 guarantee. The backend tests are safe in parallel, because `tests/conftest.py` creates one throwaway database per process on `jb-test-pg` (port 5433).

## 2. Deadlines and deploy points

| When | What has to be live | Why |
|---|---|---|
| Before the source wave on Sunday 2026-12-13 | Web stages 0 and 1 | The UT OpenAIRE stage fails from that wave on (web §1). Without stage 1 the next `pure-entities` rebuild deletes the org edges again |
| Before 2027-01-01 | The ECB part of web stage 0 | The bundled exchange-rate table ends on 2026-10-30 (web §1) |
| None | Everything else | Deploy at the end of each wave once the gates pass |

There are four deploy points: after waves 1, 2, 3 and 4. A deploy runs from the working tree, so the tree must hold only committed, gated work at that moment. No agent of the next wave starts before the deploy of the previous wave has finished. The bibliofabric jobs run in their own repository and do not block a deploy; a journal-browser deploy only picks up a bibliofabric release after the orchestrator bumped the pin.

Cited slice 1 changes the default of the API (the incomplete citing year leaves the default range), and only slice 3 gives the page a way to include it again. Slices 1 and 3 therefore ship in the same wave, wave 2.

## 3. Owner approvals the session needs

The session asks for these with the `ask` tool when it reaches them and does not do the step without a yes. Section 9 lists what the owner already decided.

| Step | Wave | Effect |
|---|---|---|
| A manual run of `harvest_openaire_funders` after the deploy, instead of waiting for the nightly wave | 1 | Live harvest |
| A manual run of `jobs/fetch_ecb_rates.py` after the deploy, instead of waiting for Sunday | 1 | Live landing write, then APC prices recomputed in the next wave |
| `--allow-drop` on any live run that the drop guard stops | 2 to 4 | Lets a smaller table replace a larger one |
| A stored value that changes after a move to a bibliofabric client (OpenAPC, JCT, DOAJ, Jisc, Pure OAI) | 2 and 3 | Changes the data on the live site |

Pre-approved on 2026-12-09, no question needed: a manual run of the cited projection (`jobs/harvest_cited_works.py --project-only`) after a change to the org tree, and tagging and pushing bibliofabric releases to PyPI.

## 4. Waves

### Wave 0: preflight (orchestrator only)

1. Commit both plan files and this document: `docs(plans): ...`. Cited step 0 requires a clean tree, and `web-sources-apis.md` is still untracked.
2. `docker start jb-test-pg`, then run the full baseline of cited §2 item 3. Record failures that already exist, so no agent is blamed for them.
3. Check the symbols of cited §11 and the line references of web §1 and §6 with `grep` or `lsp`. Correct the plan where a number moved. `main` moved past `22b1b26` while the plans were written: on 2026-12-09 another session committed `182a2dd` (cap on the references exports, touching `routers/cited.py`, `services/cited/references.py`, `schemas/cited.py`, `marco-page.tsx`, `lib/api.ts`, the schema files and `cited.json`), `973d682` (Excel download button, `citing-tab.tsx`, `lib/api.ts`), and `2f94bd4` and `ad1e794` (`services/cache.py`, `DEPLOYMENT.md`), and deployed each. Read those diffs before writing the briefs; cited slices 1, 3 and the Marco downloads touch the same files.
4. Check with `list_sessions` and `git log` that no other session is still committing or deploying in this repository. A deploy by another session recreates the scheduler container and kills any manual job running inside it, which happened twice to the cited projection on 2026-12-09.

   Manual live jobs run in a one-off container that no deploy recreates: `docker compose run -d --no-deps --name jb-<job> scheduler /app/.venv/bin/python jobs/<job>.py ...`, then `docker wait jb-<job>` and `docker logs jb-<job>`, then `docker rm jb-<job>`. Plain `python` in the container lacks the project packages, so use `/app/.venv/bin/python`. The cited projection takes more than 15 minutes on live.
5. Read the embedding model sha from the running image (`docker exec journal-browser-backend-1 find / -path '*bge-small*' -name snapshots -type d 2>/dev/null`, then list the folder). Web stage 7 needs it.
6. Confirm that `.audit/2026-12-09-websources/` exists. Web stages 2 to 4 take their parity input and fixtures from it.
7. Confirm the answers to section 9.

Exit: a clean tree, a recorded baseline, and corrected plans.

### Wave 1: urgent web fixes, and the hint component

Agents start together.

| Job | Agent, effort | Scope | Owns |
|---|---|---|---|
| W1-A | code-implementer, lo | Web stage 0, the OpenAIRE filter names and the DB-IP host | `harvest/funders.py` (line 265 only), `harvest/openaire.py`, `jobs/enrich_usage_geo.py`, their tests |
| W1-B | code-implementer, med | Web stage 0, ECB rates (web §6.7). New job, landing source `ecb`, stage `ecb-rates` first in the global part of the wave, freshness entry, bootstrap step, fallback in `currency.py` | `jobs/fetch_ecb_rates.py`, `currency.py`, `backend/scripts/source_wave.sh`, `services/freshness.py`, `jobs/bootstrap.py`, `DEPLOYMENT.md`, tests and a zip fixture |
| W1-C | code-implementer, med | Web stage 1, org edges as a tracked file and a wave stage, parent pinned by UUID, the portal walk removed (web §6.4) | `backend/data/org_edges/`, the new job, `harvest/pure_portal.py`, `jobs/harvest_pure_portal.py`, their tests |
| W1-D | code-implementer, med | Cited slice 2, the hint component (cited §6 "Mechanism", "Components", "Tests" and the sort-icon row of §7) | The slice 2 row of cited §8 |

W1-B and W1-C both need a line in `source_wave.sh`, `freshness.py`, `bootstrap.py` and `DEPLOYMENT.md`. W1-B owns those four files. W1-C puts the exact lines it needs at the end of its report, and the orchestrator applies them after W1-B is accepted. This keeps one writer per file.

Acceptance:

- W1-A: one test per filter name that pins the dict sent to bibliofabric, and one that pins the DB-IP URL template.
- W1-B: tests for the landed-zip path and the fallback path, with a small zip fixture. The wave lists `ecb-rates` before the first `openapc` or `doaj` stage. `freshness.py` names the stage.
- W1-C: a test that rebuilds the orgs of a test institution and shows that the stage puts both edges back, under the faculty UUID `9bf432ae-...`, also when a second org with the faculty's name exists. A load-time check rejects an edge file whose UUID is unknown.
- W1-D: the tests named in cited §6. `npm run test` passes for the two new test files.

Orchestrator after the wave: gates, four commits (`fix(backend)` for W1-A and W1-B, `feat(backend)` for W1-C, `feat(frontend)` for W1-D), `./deploy.sh`, `docker compose ps`. With approval, run the funders harvest. The org edges were restored by hand on 2026-12-09, and the new `org-edges` stage keeps them after each rebuild. After the Sunday source wave of 2026-12-13, check that both units still have a parent row, then run the cited projection (pre-approved):

```sql
select org_uuid, parent_uuid from pure_org_parents
where org_uuid in ('feb87d2b-bd3d-4343-bc74-999d4bf8a41f', 'f747ad65-4c82-42ab-80a3-11334208dd7f');
```

The next nightly scheduler log must show `harvest_openaire_funders` passing and `derive_funder_aliases` running.

Bibliofabric in the same wave:

| Job | Agent, effort | Scope | Owns |
|---|---|---|---|
| B1 | code-implementer, med | Web §7 row 1. The current OpenAIRE filter names in `ProjectsFilters` and `ResearchProductsFilters`, with the old names removed or mapped as the library's deprecation rules say. A check script that compares the filter models with `<endpoint>?filter=help`. The OpenAIRE spec of `bibliofabric-monitor` (`specs/openaire.py`) updated, so the monitor reports the next rename. Changelog entry under `Unreleased` | `packages/bibliofabric/src/bibliofabric/openaire/filters.py`, its tests, the regenerated `_sync/` twins, the check script, `packages/bibliofabric-monitor/src/.../specs/openaire.py`, `packages/bibliofabric/CHANGELOG.md`, `docs/openaire/` |

B1 follows `/home/dockeruser/bibliofabric/AGENTS.md`. Its acceptance is the bibliofabric gate set (section 6) and a run of the check script against the live API that lists no unknown name. The orchestrator then releases 0.14.0 with the release flow of bibliofabric's AGENTS.md (section 6, "Releasing bibliofabric").

### Wave 2: cited requests 1 to 3, app-wide explainers, websources core, library clients

Before the agents start, the orchestrator bumps the pin in `backend/pyproject.toml` to `bibliofabric>=0.14,<0.15`, runs `uv lock`, and commits it as `build(backend): ...`. W2-C owns `pyproject.toml` during the wave, so the bump has to land first.

| Job | Agent, effort | Scope | Owns |
|---|---|---|---|
| W2-A | code-implementer, med | Cited slice 1, then slices 3, 4 and 5 in this order, in one agent. Slice 1 ends with the schema refresh, slice 4 removes `access_by_year` and refreshes the schema again | The rows of slices 1, 3, 4 and 5 in cited §8. The `DEPLOYMENT.md` row for `JB_CITED_COMPLETE_THROUGH_YEAR` goes into the report |
| W2-B | code-implementer, med | Cited slice 7, the app-wide migration to the hint component | The slice 7 row of cited §8 |
| W2-C | code-implementer, med | Web stage 2: the `websources` package, the contract, the openaccess.nl move, the drop guard (web §4.3) and `scripts/verify_websources.py`, stub subpackages | `backend/src/websources/`, `harvest/openaccess_nl.py`, `harvest/common.py` (`run_harvest`), `backend/pyproject.toml`, `backend/scripts/verify_websources.py`, `backend/tests/websources/`, `backend/tests/fixtures/websources/`, `DEPLOYMENT.md` |
| W2-D | code-implementer, lo | Web stage 5, funding streams through `projects.facets` (web §6.6). Then the two plain filter dicts of W1-A replaced with the 0.14 filter models | `harvest/funders.py`, `harvest/openaire.py`, their tests |
| W2-E | code-implementer, lo | Web stage 7, the model pin (web §6.7) with the sha from wave 0 | `backend/Dockerfile`, `services/embeddings.py`, `jobs/embed_journals.py` |
| W2-F | code-implementer, lo | Web §7 rows 4 and 5. The DOAJ CSV through `DoajClient.journals.download_csv()`, still written to the landing area with the same source and entity names, so `_recent_landed_csv` keeps working. The Jisc Open Policy Finder calls through `bibliofabric.openpolicyfinder` instead of raw `httpx` | `harvest/doaj.py`, `harvest/jisc_opf.py`, their tests |

Bibliofabric in the same wave. Both are new clients and follow `.agents/skills/bibliofabric-new-client/` in that repository:

| Job | Agent, effort | Scope | Owns |
|---|---|---|---|
| B2 | code-implementer, med | Web §7 row 2. An OpenAPC client that reads a versioned release from Zenodo (record 24979400 held v5.17.1 on 2026-12-08) and yields the rows of the five CSVs that `harvest/openapc.py` reads today | `packages/bibliofabric/src/bibliofabric/openapc/`, its tests, docs and example |
| B3 | code-implementer, med | Web §7 row 3. A JCT client for the CC0 index and the per-agreement sheets, using the documented JSON routes where they exist | `packages/bibliofabric/src/bibliofabric/jct/`, its tests, docs and example |

B2 and B3 both add a line to `CHANGELOG.md`, the client roster and the public-exports test. Each puts those lines in its report, and the orchestrator applies them. The orchestrator releases 0.15.0 at the end of the wave.

Slice 6 (cited tables and texts) follows in wave 3, because it shares `cited.json` with W2-A. W2-A owns `cited.json` in this wave.

Acceptance:

- W2-A: the backend tests of cited §3 and §4 and the frontend tests of §3, §4 and §5. Both schema refreshes leave `openapi.json` and `lib/api-types.ts` consistent. After slice 1 the default summary reports `complete_max: 2025`.
- W2-B: no file in appendix A outside `components/cited/**` still renders a native `title=` explainer. A scout confirms this independently. Tables render in sentence case.
- W2-C: the four test kinds of web §4.2 for openaccess.nl. Parity over the 406 landed files: the old parser runs in a worktree at the commit before the move (`git worktree add /tmp/jb-parity <sha>`), and both outputs are equal. `lint-imports` passes with the three new contracts. The drop guard has tests for a pass, a fail, a first run and a `--limit` run.
- W2-D: the top ten streams per funder equal the stored ones, ties at the tenth count allowed (web §6.6). The comparison script reads live data with SELECT only and runs from the orchestrator, not from the agent.
- W2-E: the image builds, the warm-up log is unchanged, and one fixed query embeds to the same vector as before (compare with the running container before the deploy).
- W2-F: a DOAJ run on the stored landed CSV and a Jisc run on recorded responses give the same stored rows as before. Run against a test database only.
- B2 and B3: the bibliofabric gate set, and the example script of each client run once against the live source.

Orchestrator after the wave: gates, one commit per cited slice (1, 3, 4, 5, 7), per web stage (2, 5, 7) and per W2-F swap, the UI checks of cited §9 that cover slices 1 to 5 and 7 on the test stack, `./deploy.sh`, then the live values of cited §10 for requests 1 and 2. After the deploy, run `verify_websources.py` against live (read-only fetches). In bibliofabric: one commit per job, then release 0.15.0.

### Wave 3: remaining web modules, the cited tables, and the harvests on the new clients

Before the agents start, the orchestrator bumps the pin to `bibliofabric>=0.15,<0.16`, runs `uv lock`, and commits it.

| Job | Agent, effort | Scope | Owns |
|---|---|---|---|
| W3-A | code-implementer, med | Web stage 3, OA Forward on the REST route, HTML parser kept as fallback | `websources/oaforward/`, `harvest/oaforward.py`, tests and fixtures |
| W3-B | code-implementer, med | Web stage 4, people.utwente.nl. The fixture tests are written first and pass on the old code | `websources/peopleutwente/`, `harvest/people_utwente.py`, tests and fixtures |
| W3-C | code-implementer, lo | Web stage 6, Scimago loader, year check, procedure | `websources/scimago/`, `harvest/scimagojr.py`, `DEPLOYMENT.md`, tests |
| W3-E | code-implementer, med | Web §7 row 2 in journal-browser. `harvest/openapc.py` reads the pinned Zenodo release through the B2 client instead of the `master` branch | `harvest/openapc.py`, its tests |
| W3-F | code-implementer, med | Web §7 row 3 in journal-browser. `harvest/jct.py` reads through the B3 client | `harvest/jct.py`, its tests |
| W3-G | code-implementer, med | Web §7 row 6. `harvest/pure/transport.py` re-based on bibliofabric's OAI-PMH support (`bibliofabric.oai`), with the same retry and pacing behaviour | `harvest/pure/transport.py`, its tests |
| W3-D | code-implementer, med | Cited slice 6, the cited tables and explainer texts | The slice 6 row of cited §8 |

Acceptance follows the check column of web §9 for each stage and the slice 6 tests of cited §6. W3-A: parity over the 57 landed files and REST equal to HTML on three pages. W3-B: the fixtures from `.audit/2026-12-09-websources/` pass before and after the move. W3-E, W3-F and W3-G: a run on a test database before and after the change gives the same stored rows. A Zenodo release can differ from the `master` branch it replaces; the orchestrator lists the differences and asks the owner before the deploy (section 3). W3-G also compares one full OAI-PMH page of persons and works, parsed by both transports.

LTWA stays on the HTML walk (web decision 5), so web §7 row 7 is not scheduled.

Orchestrator after the wave: gates, one commit per job, the remaining UI checks of cited §9, `./deploy.sh`.

### Wave 4: finish (orchestrator, with one agent for docs)

1. Add the ESLint guard of cited slice 8 to `eslint.config.mjs` and run `npm run lint`. Every hit is a header cell that a slice missed. Fix them or send them back.
2. One `code-implementer` (lo) updates the user and operator docs: `docs/data-pipeline/cited-works.md` for the complete-year rule and the new columns, `DEPLOYMENT.md` for the `websources` package, the drop guard and `--allow-drop`, and the `AGENTS.md` layout section for `backend/src/websources` and `backend/data/org_edges/`.
3. Full gates, the whole UI list of cited §9 on the test stack, `./deploy.sh`, `docker compose ps`, the public site, and the live values of cited §10.
4. The final report to the owner: what shipped per commit, what each live check showed, and every place where the work left a plan.

## 5. Shared files

These files have several writers across the plans. One agent owns each per wave. In bibliofabric, `CHANGELOG.md`, the client roster and the public-exports test belong to the orchestrator; agents report the lines they need.

| File | Wave 1 | Wave 2 | Wave 3 | Wave 4 |
|---|---|---|---|---|
| `DEPLOYMENT.md` | W1-B | W2-C | W3-C | docs agent |
| `backend/scripts/source_wave.sh` | W1-B | none | none | none |
| `services/freshness.py` | W1-B | none | none | none |
| `harvest/funders.py`, `harvest/openaire.py` | W1-A | W2-D | none | none |
| `backend/pyproject.toml`, `backend/uv.lock` | none | orchestrator (pin), then W2-C | orchestrator (pin) | none |
| `openapi.json`, `lib/api-types.ts` | none | W2-A | none | none |
| `frontend/messages/en/cited.json` | none | W2-A | W3-D | none |
| `components/ui/table.tsx` | W1-D | none | none | none |

Rows that other agents need in an owned file go into their report. The orchestrator applies them after the owner of the file is accepted.

## 6. Checking a delivery

The orchestrator runs this list for every job before it commits it:

1. `git status --short` and `git diff --stat`. Every changed file is owned by the job or explained in its report.
2. Read the diff in full. Compare it with the plan section the brief named: behaviour, names, defaults, the files listed under "Owns".
3. Run the tests the agent named, once. A test that the agent reports as passing and that fails here goes back with the output.
4. Check the tests against the repo rule: each new test must catch a plausible bug a user would see. Tests that pin wording or wiring are deleted.
5. For an API change: `uv run python scripts/dump_openapi.py` and `npm run generate` leave no diff.
6. Mark the job accepted in the notebook, with the commit sha after the commit.

Once per wave, after all jobs are accepted, the orchestrator runs the full gates:

```
cd backend && uv run pytest -q && uv run ruff check src tests jobs scripts \
  && uv run ruff format --check src tests jobs scripts \
  && uv run ty check src jobs tests scripts --exit-zero-on-warning && uv run lint-imports
cd frontend && npm run test && npm run lint && npm run format:check \
  && npm run lint:cycles && npm run build
```

A red gate stops the wave. The orchestrator finds the job that caused it from the failing file and sends it back to that agent, or fixes it when the fix is a few lines.

For the UI checks of cited §9, the orchestrator starts the test stack (`docker compose -f compose.test.yml up -d --build`, frontend 3201, backend 8201, db 5533) and checks each item in a browser tab. It stops the stack afterwards.

The bibliofabric gate set, run from `/home/dockeruser/bibliofabric` for every bibliofabric job:

```
uv run python scripts/unasync.py --check && uv run pytest && uv run ruff check \
  && uv run ruff format --check && uv run mkdocs build --strict \
  && uv run ty check packages/bibliofabric/src packages/bibliofabric/tests \
     packages/bibliofabric/examples tests scripts/unasync.py conftest.py
```

Releasing bibliofabric (approved by the owner on 2026-12-09) follows "Release flow" in bibliofabric's `AGENTS.md`:

1. The tree is clean apart from the accepted jobs, which are committed. Move the `Unreleased` changelog entries under the new version, bump `version` in `packages/bibliofabric/pyproject.toml`, run `uv lock`, commit `chore(release): bump bibliofabric to <version>`, and push `main`.
2. Tag `v<version>` and push the tag. Watch the CI run of the tag until the publish and release jobs pass.
3. Check that the version is on PyPI and that each file has provenance at `https://pypi.org/integrity/bibliofabric/<version>/<filename>/provenance`. Only then bump the pin in journal-browser (`uv cache clean bibliofabric` if `uv lock` does not see the new version yet).

## 7. Brief templates

Each brief is self-contained. Implementers have no access to this conversation.

```
# Target
<job id>: <slice or stage name>. Plan: docs/plans/<file>, section <N>. Read that
section in full, and section <code map or inventory> for file locations.

# You own
<file list from section 4>. Do not edit other files. If you must, stop and report.

# Change
<the steps from the plan, quoted by section; add any correction made in wave 0>

# Acceptance
<the acceptance line from section 4>
Run once at the end: <narrow test command>. Report the command and the result.

# Rules
Never commit, push, tag, deploy, write to the live database or run a harvest against live.
Do not run npm run build, the full backend suite or repo-wide formatters.
Run `uv run ruff format <your files>` or `npx biome format --write <your files>`
on your own files only. Follow AGENTS.md.

# Report
Changed files; tests added and what each catches; lines another owner must add
(file, exact text); where the plan was wrong or silent and what you did.
```

A job that comes back with a defect gets a second brief with the failing output and the part of the diff in question, sent to the same agent so that it keeps its context.

## 8. Risks

| Risk | Handling |
|---|---|
| Wave 1 is not deployed before Sunday | Its four jobs are small. If it slips, the orchestrator repeats the org-edge insert of web §1 after Sunday's wave (approved on 2026-12-09), runs the cited projection, and accepts one failed UT OpenAIRE stage |
| A bibliofabric release fails in CI or on PyPI | The journal-browser pin stays where it is, and the jobs that need the release (W2-D's model swap, W3-E, W3-F) move to the next wave. Nothing else waits for it |
| Parity in stage 2 or 3 differs | The move stops. The difference is either a bug in the move or a bug in the old parser. The orchestrator asks the owner before shipping a change in stored values, because web §9 says that stages 2 to 5 keep every stored value |
| The drop guard stops a live run in the first wave after its deploy | The orchestrator reads the counts in the failure message, checks the source page by hand, and asks the owner for `--allow-drop` |
| A cheap agent drifts from the plan | Section 6 step 2 catches it. Send it back with the plan passage, not a new instruction |
| Context of the orchestrator runs out | The notebook holds wave, job states and commit shas, so a new context can resume from section 4 |

## 9. Owner decisions

Decided on 2026-12-09:

1. The two org edges were restored on live the same day with the insert of web §1. The new `org-edges` stage of W1-C keeps them after each rebuild.
2. The cited projection may be re-run on live after a change to the org tree. It ran on 2026-12-09 after the insert.
3. The Marco page downloads follow `partial` from the dashboard URL (cited §1, defaults).
4. The bibliofabric backlog of web §7 is in scope, except the LTWA loader. Agents edit bibliofabric under the orchestrator, and the orchestrator tags and pushes the PyPI releases.

Still open, with the default the session uses when no answer comes:

5. The drop guard threshold of 30 percent and the guarded sources of web §4.3. Default: as written. Blocks W2-C.
6. The embedding model pin to the commit that the running image holds (web §6.7). Default: pin it. Blocks W2-E.
