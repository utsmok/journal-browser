# Open Journal Browser

A public search tool that helps researchers find where to publish. It shows
which journals are covered by open access deals, what publishing there
costs, how their institution publishes in them, and what the journals are
about. It replaces the WUR-hosted [Open Access Journal
Browser](https://library.wur.nl/WebQuery/utbrowser) using only openly
available data.

Any Dutch or international institute can run its own instance. Set the
institution variables in `.env` and run `docker compose up`, and the
one-shot `bootstrap` service fills the database with journals, the NL deal
register, your repository's works, APC evidence, and
statistics. Every UI label follows the configured institution.

## Quick start

For a production server, follow [INSTALL.md](INSTALL.md), a tested,
step-by-step install on an Ubuntu VM that covers HTTPS, alerts, and
backups. For a local instance, follow these steps:

1. Install Docker (Compose v2.24+). For a full-scale instance, allocate at
   least 12 to 16 GB RAM (`db` 6 GB, `scheduler`, `bootstrap` and `backend`
   3 GB, `frontend` 512 MB) and see disk notes in
   [DEPLOYMENT.md](DEPLOYMENT.md).
2. Run `cp .env.example .env` and set the institution variables. At minimum,
   set `JB_DB_PASSWORD`, `JB_INSTITUTION_CODE`, `JB_INSTITUTION_NAME`,
   `JB_INSTITUTION_SHORT`, `JB_INSTITUTION_ROR`, `JB_PURE_OAI_BASE_URL`,
   `JB_OPENAIRE_ORG_ID`, `OPENALEX_API_KEY`, and build-time
   `NEXT_PUBLIC_SITE_URL`. Set `JB_ADMIN_PASSWORD` too, because it unlocks
   `/admin` (empty leaves it disabled).
3. Build the backend image (shared by `backend`, `bootstrap`, `enrich`, and
   `scheduler`), start Postgres, and run the one-shot first-boot pipeline
   with `docker compose build backend && docker compose up -d db bootstrap`.
   Follow the run with `docker compose logs -f bootstrap`. The first boot
   takes 1.5 to 2 hours and finishes when `bootstrap` exits 0.
4. Run `docker compose up -d --build` to start the backend, scheduler, and
   frontend, and to run the one-shot `enrich` service, which fills in
   author, funder, collaboration, and citation data while the site serves.
5. Verify with `curl localhost:8000/api/v1/healthz`, then open
   `http://localhost:3000`. With one institution configured, it redirects
   to its site (`/ut`), and the deal register lists your institution's
   current NL deals with journal counts.

To upgrade an existing deployment after `git pull`, run `./deploy.sh`
instead of raw `docker compose up -d --build`. It rebuilds and restarts
only the application services, skips `db`, and prunes the Docker build
cache afterwards.

## Surfaces

- **Journal search and guided finder (`/{inst}`, `/{inst}/guide`)**:
  hybrid full-text and semantic (`pgvector`) journal search, deal, OA,
  APC, and funder-fit facets, recommendations, and an interactive
  guided journal finder.
- **Shortlist (`/{inst}/shortlist`)**: browser-saved journal shortlists
  with live lookup (`/journals/batch`), share links (`?j=`), print view,
  and CSV export.
- **Entity directories**: Deals (`/{inst}/deals`), Funders
  (`/{inst}/funders`), Publishers (`/{inst}/publisher`), Organisational
  units (`/{inst}/orgunit`), Authors (`/{inst}/author`), and Collaborations
  with partner map (`/{inst}/collaborations`).
- **Cited literature (`/{inst}/cited`)**: shows which works the
  institution's researchers cite, built from reference lists (disabled by
  default via `JB_ENABLE_CITED_WORKS=false`).
- **Docs, public API, and admin**: Markdown guides (`/{inst}/docs`),
  Swagger UI and public OpenAPI schema (`/api/v1/api-docs`,
  `/api/v1/openapi.json`), and operations and curation admin panel
  (`/admin`).

Runtime settings live in `backend/state/settings.yaml`, seeded from
`backend/settings.yaml.example` on first boot; the admin panel edits it
live. The full reference for configuration, harvest internals, the admin
panel, and maintenance is [DEPLOYMENT.md](DEPLOYMENT.md).

One deployment can serve several universities at `/{code}` paths (for
example `/ut` and `/rug`) with a landing chooser at `/`. The shared layers
(journal universe, NL deal register, APC evidence, embeddings)
are stored once. Onboarding a second university is one SQL `UPDATE` plus
one harvest run, described under "Adding a second institution" in
[DEPLOYMENT.md](DEPLOYMENT.md).

## Stack

| Layer | Choice |
|---|---|
| Backend | Python 3.12, FastAPI, SQLAlchemy 2 (async), `uv` |
| Database | PostgreSQL 17 + `pgvector` |
| OpenAlex, OpenAIRE, Crossref | [`bibliofabric`](https://github.com/utsmok/bibliofabric) (`bibliofabric.openalex`, `bibliofabric.openaire`, `bibliofabric.crossref`) |
| Venue facts fusion (DOAJ × OpenAlex) | [`bibliocanon`](https://github.com/utsmok/bibliocanon): `bibliocanon.fusion.fuse()` over the stored records, stamped by `jobs/fuse_venues.py` |
| Frontend | Next.js (App Router), TypeScript |
| Deployment | Docker Compose |

OpenAlex cursor-paged harvests use `OPENALEX_API_KEY`; single-entity lookups
don't need it.

## Layout

```
backend/          FastAPI app, harvest jobs, alembic migrations, scripts
backend/data/     Seeds: SCImago exports (CC BY-NC 4.0), org unit edges, read agreements
backend/landing/  Raw harvest files, wave state/locks, curation reports (gitignored)
backend/state/    Admin settings.yaml overlay (gitignored; seeded on boot)
backups/          Nightly zstd pg_dump archives (gitignored)
db/               PostgreSQL 17 + pgvector image
docs/             Markdown documentation served at /{inst}/docs
frontend/         Next.js app (App Router)
openapi.json      Committed OpenAPI schema (typed into frontend/lib/api-types.ts)
```

## Development

Development requires `uv`, Node 22+, and Docker (for Postgres), or Compose.

```bash
# backend tests: need Postgres on localhost:5433, or set JB_SKIP_DB_TESTS=1
# fresh machine: copy .env.example to .env and set JB_DB_PASSWORD first, then run docker compose up -d db
# live host: docker start jb-test-pg (never run compose up -d db here,
# because that is the production database). See AGENTS.md.
cd backend && uv run pytest

# frontend
cd frontend && npm install && npm run test && npm run build
```

The bootstrap pipeline (`backend/jobs/bootstrap.py`) runs the harvest jobs as
a two-layer dependency DAG. Shared global steps (journals, the deal register,
APC evidence, embeddings, and the DOAJ and OpenAlex venue fusion)
run once, and per-institution steps
(repository harvest, enrichment, OpenAIRE, statistics, participation, author
identities) run for every hosted university. `--from <step>` is the serial repair path;
`--institution <code>` reruns one university's layer. Every job is
idempotent; a failure names the step. See [DEPLOYMENT.md](DEPLOYMENT.md)
for what each job builds and how the deal register is reconciled.

## UI text and i18n

All user-visible text lives in `frontend/messages/en/`, one JSON file per
namespace (`home.json`, `journals.json`, `admin.json`, ...). The frontend
uses next-intl, so server components read strings with
`getTranslations("namespace")` and client components read them with
`useTranslations("namespace")`. Each route layout wraps its subtree in
`<SectionMessages namespaces={[...]}>` so client bundles only receive
`"common"` plus the declared namespaces (nested `<SectionMessages>` replaces
the parent set rather than merging). Dynamic values use ICU placeholders,
such as `"showingOf": "Showing {shown} of {total} journals."` called as
`t("showingOf", { shown, total })`.

To add or change UI copy, edit the message file for the page's namespace
and the component that reads it. English strings are the source of truth;
translations land later as `messages/<locale>/` files.

## Usage tracking

The app records anonymous usage events (page paths, searches with result
counts, dwell time, client-side errors, user agent, timezone, and locale).
There are no accounts and no tracking cookies: the session id lives in
`localStorage` and rotates after 30 idle minutes, and one cookie remembers the
publication years that a visitor selected. Raw client IP collection
(`JB_ENABLE_USAGE_IP_TRACKING`) defaults to `false`, so raw IPs are not
stored unless you explicitly enable it.

When IP tracking is enabled, `backend/jobs/enrich_usage_geo.py` backfills
the country column from IP addresses against a local DB-IP Country Lite
file, and an in-app background job nulls raw IPs after
`JB_USAGE_RETENTION_DAYS` (default 90; `0` disables the nightly prune).
Set `JB_ENABLE_USAGE_TRACKING=false` in `.env` or the admin settings panel
to turn tracking off completely; the ingest endpoint then accepts and drops
batches. Searches with an empty query are stored as browse loads
(`is_browse`), not as queries. Aggregates and the raw event feed are
visible to admins at `/admin/usage` in the admin panel.

## License

The code is Apache-2.0. See [LICENSE](LICENSE).

The SCImago exports in `backend/data/scimagojr/` are CC BY-NC 4.0:
non-commercial use only, with SCImago cited as the source. See
[their README](backend/data/scimagojr/README.md).
