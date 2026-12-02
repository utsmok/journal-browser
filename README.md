# Open Journal Browser

A public search tool that helps researchers find where to publish: which
journals are covered by open access deals, what publishing there costs, how
their institution publishes in them, and what the journals are about. Replaces
the WUR-hosted [Open Access Journal
Browser](https://library.wur.nl/WebQuery/utbrowser) using only openly
available data.

Any Dutch (or international) institute can run its own instance: set the
institution variables in `.env`, `docker compose up`, and the one-shot
`bootstrap` service fills the database — journals, the NL deal register,
your repository's works, APC evidence, quartiles, and statistics. Every UI
label follows the configured institution.

## Quick start

For a production server, follow [INSTALL.md](INSTALL.md): a tested,
step-by-step install on an Ubuntu VM, including HTTPS, alerts and backups.
The short version for a local instance:

1. Install Docker (Compose v2.24+). For a full-scale instance, allocate at least
   12–16 GB RAM (`db` 6 GB, `scheduler`/`bootstrap` 3 GB, `backend` 2 GB,
   `frontend` 512 MB) and see disk notes in [DEPLOYMENT.md](DEPLOYMENT.md).
2. `cp .env.example .env` and set the institution levers — at minimum:
   `JB_DB_PASSWORD`, `JB_INSTITUTION_CODE`, `JB_INSTITUTION_NAME`, `JB_INSTITUTION_SHORT`,
   `JB_INSTITUTION_ROR`, `JB_PURE_OAI_BASE_URL`, `JB_OPENAIRE_ORG_ID`,
   `OPENALEX_API_KEY`, and build-time `NEXT_PUBLIC_SITE_URL`. Set
   `JB_ADMIN_PASSWORD` too; it unlocks `/admin` (empty leaves it disabled).
3. Build the backend image (shared by `backend`, `bootstrap`, `enrich`, and
   `scheduler`), start Postgres, and run the one-shot first-boot pipeline:
   `docker compose build backend && docker compose up -d db bootstrap`. Follow
   it with `docker compose logs -f bootstrap` — the first boot takes 1.5–2
   hours and is done when `bootstrap` exits 0.
4. `docker compose up -d --build` starts the backend, scheduler, and frontend,
   and runs the one-shot `enrich` service, which fills in the author, funder,
   collaboration, and citation data while the site serves.
5. Verify: `curl localhost:8000/api/v1/healthz`, then open
   `http://localhost:3000` — with one institution configured it redirects
   to its site (`/ut`); the deal register lists your institution's current
   NL deals with journal counts.

## Surfaces

- **Journal search & guided finder (`/{inst}`, `/{inst}/guide`)** — hybrid
  full-text and semantic (`pgvector`) journal search, deal/OA/quartile/APC/funder-fit
  facets, recommendations, and an interactive guided journal finder.
- **Shortlist (`/{inst}/shortlist`)** — browser-saved journal shortlists with
  live lookup (`/journals/batch`), share links (`?j=`), print view, and CSV export.
- **Entity directories** — Deals (`/{inst}/deals`), Funders (`/{inst}/funders`),
  Publishers (`/{inst}/publisher`), Organisational units (`/{inst}/orgunit`),
  Authors (`/{inst}/author`), and Collaborations + partner map (`/{inst}/collaborations`).
- **Docs, public API & admin** — Markdown guides (`/{inst}/docs`), Swagger UI &
  public OpenAPI schema (`/api/v1/api-docs`, `/api/v1/openapi.json`), and
  operations/curation admin panel (`/admin`).

Runtime settings live in `backend/state/settings.yaml`, seeded from
`backend/settings.yaml.example` on first boot; the admin panel edits it
live. The full reference — configuration, harvest internals, admin panel,
maintenance — is [DEPLOYMENT.md](DEPLOYMENT.md).

One deployment can serve several universities at `/{code}` paths (for
example `/ut` and `/rug`) with a landing chooser at `/`; the shared layers
(journal universe, NL deal register, APC evidence, quartiles, embeddings)
are stored once. Onboarding a second university is one SQL `UPDATE` plus
one harvest run — see "Adding a second institution" in
[DEPLOYMENT.md](DEPLOYMENT.md).

## Stack

| Layer | Choice |
|---|---|
| Backend | Python 3.12, FastAPI, SQLAlchemy 2 (async), `uv` |
| Database | PostgreSQL 17 + `pgvector` |
| OpenAlex, OpenAIRE, Crossref | [`bibliofabric`](https://github.com/utsmok/bibliofabric) (`bibliofabric.openalex`, `bibliofabric.openaire`, `bibliofabric.crossref`) |
| Frontend | Next.js (App Router), TypeScript |
| Deployment | Docker Compose |

OpenAlex cursor-paged harvests use `OPENALEX_API_KEY`; single-entity lookups
don't need it.

## Layout

```
backend/          FastAPI app, harvest jobs, alembic migrations, scripts
backend/data/     Scimago seed CSVs (backend/data/scimagojr)
backend/landing/  Raw harvest files, wave state/locks, curation reports (gitignored)
backend/state/    Admin settings.yaml overlay (gitignored; seeded on boot)
backups/          Nightly zstd pg_dump archives (gitignored)
db/               PostgreSQL 17 + pgvector image
docs/             Markdown documentation served at /{inst}/docs
frontend/         Next.js app (App Router)
openapi.json      Committed OpenAPI schema (typed into frontend/lib/api-types.ts)
```

## Development

Prerequisites: `uv`, Node 22+, Docker (for Postgres), or just use compose.

```bash
# backend tests: need Postgres on localhost:5433, or set JB_SKIP_DB_TESTS=1
# fresh machine: docker compose up -d db
# live host: docker start jb-test-pg (never compose up -d db here —
# that is the production database). See AGENTS.md.
cd backend && uv run pytest

# frontend
cd frontend && npm install && npm run test && npm run build
```

The bootstrap pipeline (`backend/jobs/bootstrap.py`) runs the harvest jobs as
a two-layer dependency DAG: shared global steps (journals, deal register,
APC evidence, quartiles, embeddings) once, then per-institution steps
(repository harvest, enrichment, OpenAIRE, statistics, participation) for
every hosted university. `--from <step>` is the serial repair path;
`--institution <code>` reruns one university's layer. Every job is
idempotent; a failure names the step. See [DEPLOYMENT.md](DEPLOYMENT.md)
for what each job builds and how the deal register is reconciled.

## UI text and i18n

All user-visible text lives in `frontend/messages/en/`, one JSON file per
namespace (`home.json`, `journals.json`, `admin.json`, ...). The frontend
uses next-intl: server components read strings with
`getTranslations("namespace")`, client components with
`useTranslations("namespace")`. Each route layout wraps its subtree in
`<SectionMessages namespaces={[...]}>` so client bundles only receive
`"common"` plus the declared namespaces (nested `<SectionMessages>` replaces
the parent set rather than merging). Dynamic values use ICU placeholders:
`"showingOf": "Showing {shown} of {total} journals."` called as
`t("showingOf", { shown, total })`.

To add or change UI copy, edit the message file for the page's namespace
and the component that reads it. English strings are the source of truth;
translations land later as `messages/<locale>/` files.

## Usage tracking

The app records anonymous usage events (page paths, searches with result
counts, dwell time, client-side errors, and coarse audience info: IP ->
country, user agent, timezone, locale). There are no cookies and no
accounts — only a localStorage session id that rotates after 30 idle
minutes. `backend/jobs/enrich_usage_geo.py` backfills the country column
from IP addresses against a local DB-IP Country Lite file. Set
`JB_ENABLE_USAGE_TRACKING=false` (env or the admin settings panel) to turn
it off; the ingest endpoint then accepts and drops batches. Raw IPs are
nulled after `JB_USAGE_RETENTION_DAYS` (default 90, `0` disables the
nightly prune) by an in-app background job; countries and the events
themselves stay. Searches with an empty query are stored as browse loads
(`is_browse`), not as queries. Aggregates and the raw event feed are
visible to admins at `/admin/usage` in the admin panel.

## License

Apache-2.0 — see [LICENSE](LICENSE).
