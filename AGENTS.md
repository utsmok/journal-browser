# AGENTS.md: Open Journal Browser

Agent-facing guide. Human-facing docs: README.md (quick start),
INSTALL.md (tested step-by-step install on an Ubuntu VM; rerun it after
changing the first-boot path) and DEPLOYMENT.md (configuration reference,
harvest internals, operations).

## Layout

- `backend/`: FastAPI + SQLAlchemy 2 (async), Python 3.12, managed with
  `uv`. Source: `src/journal_browser`; harvest jobs: `jobs/`; tests:
  `tests/`; offline schema dump: `scripts/dump_openapi.py`.
  `backend/src/websources/` holds the fetch and parse modules for the
  sites and files parsed outside bibliofabric (`aipolicy`,
  `doaj_changelog`, `hijacked`, `oaforward`, `openaccessnl`,
  `peopleutwente`, `portico`, `scimago`). Only harvest code imports it; `services`
  and `routers` never do, and `websources` never imports
  `journal_browser`. The contracts live in `[tool.importlinter]` in
  `backend/pyproject.toml` and are checked by `uv run lint-imports`.
  `backend/data/` holds tracked seeds that ship with the repo:
  `org_edges/` (owner-approved parent edges for orgunits the Pure OAI
  snapshot lists without a parent, applied by `apply_org_edges` after
  each `pure-entities` rebuild), `read_deals/` (the curated local read
  agreement register per institution, loaded by `seed_read_deals`), and
  `scimagojr/` (gzipped SCImago export CSVs that first boot materializes
  into the landing store; updates follow the procedure in DEPLOYMENT.md).
- `frontend/`: Next.js (App Router) + TypeScript, managed with npm.
  `lib/api-types.ts` is generated from `openapi.json`; never hand-edit.
- Literature mapper (`JB_ENABLE_MAPPER`): backend in
  `services/mapper/` and `routers/mapper/` (tables `mapper_*`), frontend
  in `app/(mapper)/mapper/`, `components/mapper/` and `lib/mapper/`. Design,
  contract and decision journal live in gitignored `docs/dev/lit-wizard/`
  (`DESIGN.md`, `IMPLEMENTATION.md`, `JOURNAL.md`); configuration is in
  DEPLOYMENT.md ("Literature mapper").
- `openapi.json`: committed API schema (repo root); CI verifies it has not
  drifted from the routes.
- `docs/`: Markdown documentation. The docs page at `/{inst}/docs` serves
  the six curated user-facing guides under `docs/data-pipeline/` (read-only
  mount at `/app/docs` in compose; database edits persist independently):
  `docs/data-pipeline/OVERVIEW.md` (introduction and source overview),
  `docs/data-pipeline/how-data-is-processed.md` (works, matching, search, exclusions),
  `docs/data-pipeline/deals.md` (publishing deals, matching, caps, curation),
  `docs/data-pipeline/open-access-and-policies.md` (OA classification, APCs, Scimago, Jisc green policies),
  `docs/data-pipeline/collaborations.md` (partners, ROR, funders, map), and
  `docs/data-pipeline/cited-works.md` (cited literature and deal coverage).
  Also tracked in git (not served): `docs/multi-institute.md` (multi-institution design),
  and the design plans in `docs/plans/` (`compare-journals`, the cited-works
  series, `harvest-clean-slate`, `implementation-2026-12`, `web-sources-apis`). Internal developer notes live in
  gitignored `docs/dev/`. The harvest architecture is documented in
  DEPLOYMENT.md ("What the harvests build").
- `db/`: the pgvector Postgres image (`db/Dockerfile`) that compose and
  the `jb-test-pg` test container both build from.
- `dev/`: pre-commit hook scripts (`dev/hooks/`).
- `deploy.sh` is the deploy wrapper for the live host: rebuilds and restarts
  only the app services (bootstrap first, for migrations), leaves the db
  container alone unless `--with-db` is passed, then a Docker build-cache
  prune (the image build repopulates it every time).

## Commands

All commands run from the repo root unless noted.

| Purpose | Command |
|---|---|
| Backend deps | `cd backend && uv sync` |
| Backend tests | `cd backend && uv run pytest -q` |
| Skip DB tests | `cd backend && JB_SKIP_DB_TESTS=1 uv run pytest -q` |
| Backend lint | `cd backend && uv run ruff check src tests jobs scripts` |
| Backend format | `cd backend && uv run ruff format src tests jobs scripts` |
| Backend types | `cd backend && uv run ty check src jobs tests scripts --exit-zero-on-warning` |
| Backend import layers | `cd backend && uv run lint-imports` (contracts in `[tool.importlinter]`: harvest and services never import each other; shared helpers live in `identifiers.py`, `publisher_types.py`, `queries.py`, `topics.py`; sibling modules import in one direction only) |
| Frontend deps | `cd frontend && npm install` |
| Frontend lint (ESLint) | `cd frontend && npm run lint` |
| Frontend format (Biome) | `cd frontend && npm run format` |
| Frontend format check (CI) | `cd frontend && npm run format:check` |
| Frontend import cycles | `cd frontend && npm run lint:cycles` (madge) |
| Frontend tests | `cd frontend && npm run test` (Vitest) |
| Frontend build | `cd frontend && npm run build` |
| Refresh API types | `cd backend && uv run python scripts/dump_openapi.py && cd ../frontend && npm run generate` |
| Setup git hooks | `pre-commit install` plus `pre-commit install --hook-type commit-msg` (ruff + format + eslint/biome + import layers/cycles + file-length gate on staged files; commit-msg gate on conventional subjects) |

## Test setup

- Tests need Postgres at `localhost:5433` (user `journal`, password
  `journal`). On the live host that is the standalone `jb-test-pg`
  container (`docker start jb-test-pg`); elsewhere run
  `docker run -d --name jb-test-pg -p 127.0.0.1:5433:5432 -e POSTGRES_USER=journal
  -e POSTGRES_PASSWORD=journal journal-browser-db` (the pgvector image from
  `db/Dockerfile`). Do not use `docker compose up -d db` for tests: on the
  live host it is the production database on 5434. `tests/conftest.py`
  creates a unique throwaway database per process; `JB_SKIP_DB_TESTS=1`
  skips DB tests explicitly.
- `pytest -m "not live"` is the CI default; `-m live` hits real network
  APIs and must be run deliberately.
- CI (`.github/workflows/ci.yml`) runs: ruff check + format, ty,
  lint-imports, alembic upgrade, pytest, the openapi drift check, eslint,
  madge (`lint:cycles`), biome format:check, the vitest suite
  (`npm run test`), and `next build`. The `docker-build` job builds the
  backend, frontend and db images without pushing them. The `deps-hygiene`
  job (deptry + depcheck) reports unused or unlisted dependencies and is
  advisory: it never blocks a merge.
- Logging: `logging_setup.configure_logging()` runs at app start; every
  request gets an `X-Request-ID` (honored inbound, echoed out) that lands
  on every log line, and credential-looking substrings are redacted.
  `JB_LOG_FORMAT=json` switches to one-JSON-per-line output.

## API type pipeline

After ANY backend API change: run the dump script to refresh
`openapi.json`, run `npm run generate` to refresh `lib/api-types.ts`, and
commit both together with the backend change. CI regenerates the schema and
fails if the committed file drifted.

## Conventions

- Commits: conventional commits with scope, as in `fix(backend): ...`,
  `feat(frontend): ...`, `test(backend): ...`, `chore(deploy): ...`.
- Backend lint: ruff, line length 100, rules E,W,F,I,UP,B,SIM,C4,RET,RUF.
  En dashes/arrows are intentional typography (allowed-confusables).
  `alembic/versions/` is never reformatted, because migrations are historical
  record.
- Backend types: ty (alpha). Framework-idiom false positives are demoted to
  warnings in `[tool.ty.rules]` (backend/pyproject.toml); structural rules
  (unresolved-import, call-non-callable, invalid-raise, ...) stay at error.
  Fix real findings in code rather than widening the demotions, and promote
  rules as ty matures.
- Frontend: Biome formats (2-space, double quotes, semicolons), ESLint
  lints (`next/core-web-vitals`). One formatter, one linter, nothing more.
- Explainers use `<Hint>`, `<InfoTip>` or the `hint` prop of `TableHead`
  and `SortHead`. A native `title` names an icon-only control, a chart
  element or a truncated value.
- SQLAlchemy: `CheckConstraint` + plain Text columns, not pg enums.
  Migrations must be reversible on a test DB (`alembic downgrade`).
- Feature flags: `JB_ENABLE_*` env vars flow through `settings_schema.py`
  and the admin's `settings.yaml` overlay; scaffolds stay OFF until the
  integration ships.
- Harvest jobs are idempotent and fail by naming their step. Shared query/
  facet/cache logic lives in `backend/src/journal_browser/services/`; do
  not copy it between routers.
- External APIs for academic metadata (OpenAlex, OpenAIRE, Zenodo, Crossref,
  DataCITE, Europe PMC, Semantic Scholar, and more; the full client list is in
  `bibliofabric`) are only ever called through `bibliofabric` (the
  `OpenAlexClient` in `backend/src/journal_browser/` wraps it). Use the
  client's purpose-built method for the job: `batch_get` for many ids at
  once, `search` with a cursor for sweeps, `get` for one id. Never hand-roll
  a request loop, a filter string or a batch with `httpx` when the library
  has the route, and check its source for the method before writing one.
  When the library lacks something the harvest needs, open an issue or PR
  in the bibliofabric GitHub repository instead of working around it, so
  every harvest keeps the library's latest and verified request methods.
- Deliberately rejected ideas (do not re-audit): zod at the API boundary,
  Redis caching, pg enums, JSONB→relational migration, feature-first
  directory reorganization.

## Working rules

- `uv` in `backend/`, `npm` in `frontend/`; never bare `python`/`pip`.
- Read before edit; keep the suite green; run the verify commands before
  reporting done.
- Audit reports live in the gitignored `.audit/` folder
  (the newest is `.audit/2026-12-09-websources/`).
- The live deployment runs on this host, the media VM `192.168.2.153`
  (Proxmox LXC 101 "media", hostname `media`), since 2026-11-06. Since
  2026-11-09 the agent also runs on that same host, so reach the stack
  directly with local `docker`/`docker compose`, never via SSH or
  tailscale (the old `ssh dockeruser@100.120.223.117` route from the
  workstation is obsolete). Ports: frontend published on **3001**, backend
  on `127.0.0.1:8001`, db on `127.0.0.1:5434` (see `compose.override.yml`;
  3000/8000 are taken by linkwarden/portainer on this host). Query the
  live db as `docker exec journal-browser-db-1 psql -U journal -d
  journalbrowser`. Agents may redeploy the live stack after committing:
  `./deploy.sh` from the repo root (rebuilds and restarts only `backend`,
  `scheduler` and `frontend`; the one-shot `bootstrap` service applies
  pending migrations first, then exits in seconds on a populated DB; the
  db container is never recreated unless you pass `--with-db`; afterwards
  the wrapper prunes the Docker build cache and prints status), then
  check `docker compose ps` health
  and the public site. Do not `down -v`, delete volumes, or run harvests against live
  without asking. Data writes to the live `journalbrowser` database need
  explicit user approval; SELECT is always fine, schema changes only via
  migrations shipped by a redeploy. Public ingress is Caddy on the Proxmox host `192.168.2.122`
  (`/home/root/Caddyfile`), reverse-proxying `journalbrowser.samuelmok.cc`
  to `192.168.2.153:3001`. The local containers here are the live
  deployment; there is no separate workstation copy.
- Protect the live stack, which shares 12 GB of memory with about 30 other
  containers. Never load-test the live site, and never bulk-copy the live
  database or its volumes on this host. Start or update live services only
  through `./deploy.sh`, never with a manual `docker compose up`. Run
  `free -h` and `df -h` before a job that needs more than 1 GB.
- Run the full test suites, load tests, and separate image builds on the
  workstation `whitetop`: push a branch, then `ssh sam@100.90.147.124` and
  use a git worktree of `~/dev/journal-browser`. Single test files are fine
  here. If whitetop doesn't answer, ask before you run the job on this host.
- Tests use their own throwaway databases; test stacks go on free ports
  (`compose.test.yml`: db 5533, backend 8201, frontend 3201; QA: 3100/8100).
- `JB_SKIP_EMBEDDING_WARMUP=1` skips the ~130 MB ONNX model preload on app
  import (offline schema dumps, CI). Leave unset in deployments.
