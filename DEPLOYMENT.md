# Deploying the Open Journal Browser

The deployment guide covers what the README quick start leaves out. It
details the configuration reference, what the first boot does, how the
deal register is built, the admin panel, second-institution deployment,
the daily refresh wave, and maintenance.

It is written for the operator of an instance. All commands run from the
repository root unless noted.

## Contents

- [Prerequisites](#prerequisites)
- [Configuration](#configuration)
- [First boot](#first-boot)
- [What the harvests build](#what-the-harvests-build)
- [Admin panel](#admin-panel)
- [Public API](#public-api)
- [Adding a second institution](#adding-a-second-institution)
- [Daily refresh wave](#daily-refresh-wave)
- [Weekly source wave](#weekly-source-wave)
- [Nightly scheduler](#nightly-scheduler)
- [Backups and restore](#backups-and-restore)
- [Query statistics](#query-statistics)
- [Maintenance](#maintenance)
- [Migrations](#migrations)
- [Backbone export](#backbone-export)

## Prerequisites

- Docker with Compose v2.24+ (the test and per-institution overrides use the
  `!override` merging feature).
- Memory: 12 to 16 GB RAM (`db` 6g with `shared_buffers=1GB` and
  `effective_cache_size=4GB`, `scheduler` 3g, `bootstrap` 3g, `backend` 3g,
  `frontend` 512m). The `db` cap came from two out-of-memory kills on the
  live instance in November 2026; do not lower it.
- Disk, measured on 2026-12-24. The live instance (Twente from 2010 plus
  Groningen for 2025) has a 68 GB database, of which `source_records` is
  39 GB (about 11 GB of it free for reuse) and `openalex_works` 3.5 GB. Its `pg_dump -Fc`
  zstd archive of 2026-12-23, before that space was freed, is 5.7 GB (the default retention keeps 7). A fresh Twente-only instance with the data
  window 2025 to 2025 has a 5.1 GB database after its first boot, nearly
  all of it the shared journal layer (`source_records` 2.9 GB, `journals`
  1.8 GB); a wider window adds the institution's works on top. Allow
  250 GB on the data disk for a window that starts in 2010, including dumps,
  images (about 4 GB) and growth; 150 GB is enough for a window of one or two
  years.
- A free [OpenAlex API key](https://openalex.org) for the journals sweep.

## Configuration

Copy `.env.example` to `.env` and set the institution variables and
`JB_DB_PASSWORD`. Compose builds the database DSN from that password and
refuses to start without it. The institution values configure the default
institution, the one the first boot harvests and serves at its `/{code}`
path. Additional universities are configured as
`institutions` rows in the database (see "Adding a second institution");
their display values, sources, and data windows come from their row, not
from `.env`. The admin panel's settings overlay
`backend/state/settings.yaml` overrides any of these keys and reloads
live (see "Admin panel").

### Institution identity and display

| Variable | What it is | Default | How to find / set it |
|---|---|---|---|
| `JB_INSTITUTION_CODE` | URL path segment (`[a-z0-9-]+`) for the default institution | `ut` | short code (e.g. `ut`, `rug`) |
| `JB_INSTITUTION_NAME` | English name as openaccess.nl deal pages write it; drives deal matching and all long UI labels | `University of Twente` | openaccess.nl deal pages |
| `JB_INSTITUTION_SHORT` | Short name for compact labels ("Twente works", "Groningen works") | `Twente` | your choice |
| `JB_INSTITUTION_ROR` | ROR id; resolves the OpenAlex institution filter | `https://ror.org/006hf6230` | <https://ror.org> search |
| `JB_INSTITUTION_OPENALEX_ID` | OpenAlex institution id (`I...`). Leave it empty to resolve it from the ROR on the first harvest; the result is stored in the `institutions` row | empty | resolved from the ROR |
| `JB_LIBRARY_URL` | Library homepage shown in footer and About | UT library | your library site |
| `JB_OA_GUIDE_URL` | Open access publishing guide link | UT service-portal page | your library's OA page |
| `JB_SUPPORT_EMAIL` | Support email shown in footer and About | `open-access@utwente.nl` | your OA support address |
| `JB_ADMIN_CONTACT` | Personal admin contact in footer/About; empty hides the row | empty | your choice |
| `JB_RESEARCH_PORTAL_URL` | Research portal (Pure) link in data-source attributions | `https://research.utwente.nl` | your portal |

The backend serves these from `GET /api/v1/meta/freshness`, and the frontend
server seeds its first render from the same variables, so a change needs
`docker compose up -d` (recreating the containers), not an image rebuild.

One display value is built into the frontend image instead.
`NEXT_PUBLIC_SITE_URL` is the public address of the site, used in the sitemap,
canonical links, share images, and the citation text on journal pages. It has
no default: compose stops with an error when `.env` does not set it. After a
change, rebuild the frontend with `./deploy.sh`.

### Harvesting sources

| Variable | What it is | Default |
|---|---|---|
| `JB_PURE_OAI_BASE_URL` | Your repository's anonymous OAI-PMH endpoint (works data) | `https://ris.utwente.nl/ws/oai` |
| `JB_PURE_OAI_MIN_SPACING` | Seconds between two requests to the repository OAI-PMH endpoint | `1.0` |
| `JB_OPENAIRE_ORG_ID` | OpenAIRE organization id (`openorgs____::...`). **Required**; unset = the OpenAIRE harvest is off. Not derivable from the ROR; look it up at `https://api.openaire.eu/graph/v3/organizations?pid=<ROR URL>` and take the `openorgs____::` id (a `legalName` search also returns `pending_org_::` duplicates) | unset |
| `OPENALEX_API_KEY` | Free OpenAlex key. Listing/cursor sweeps (institution stats, the author sweep, `--sweep-all`) refuse to start without it; keyless requests serve only the first cursor page | unset |
| `JB_OPENALEX_RESERVE_USD` | Daily-budget floor in USD: credit-priced list/search OpenAlex stages stop cleanly, with a stats note, once the remaining budget falls below it (see `harvest.common.openalex_budget_ok`; `$0` singleton GET stages run ungated unless upstream pricing drift is detected) | `0.25` |
| `JB_JISC_API_KEY` | Jisc Open Policy Finder API key; without it the JISC sweep skips cleanly | unset |
| `JB_CONTACT_EMAIL` | Polite-pool identification sent to OpenAlex, and the contact in the ROR harvest's User-Agent. Set it in `.env`; an empty value sends anonymous requests | empty (the live deployment sets `s.f.abma@utwente.nl`) |
| `JB_DATA_WINDOW_START` / `JB_DATA_WINDOW_END` | Inclusive publication-year window for the default institution's harvests. `END=0` = open (to now). A smaller window makes a deployment lighter (Groningen runs 2025/2025; additional institutions carry their window on their row) | `2020` / `0` |
| `JB_CITED_WORKS_FROM_YEAR` | Publication year from which the cited-works harvest (`harvest_cited_works`) seeds the institution's citing works. Raising it later only adds citing works | `2020` |
| `JB_CITED_WORKS_REFS_TTL_DAYS` | Days before the harvest fetches a stored reference list again | `180` |
| `JB_CITED_WORKS_TTL_DAYS` / `JB_CITED_WORKS_CLOSED_TTL_DAYS` | Days before a fetched cited work is fetched again; closed works use the shorter window, because a green copy can appear in a repository after the work was cited | `180` / `90` |
| `JB_CITED_WORKS_RPS` | Requests per second of the cited-works client. The OpenAlex key's ceiling is 30 requests per second, so the default leaves room for the other jobs on the key | `20` |
| `JB_CITED_WORKS_NIGHTLY_LIMIT` | Cited works one run fetches at most when no `--limit` is passed; `--limit 0` or `--no-limit` lifts the cap | `50000` |
| `JB_CITED_COMPLETE_THROUGH_YEAR` | Last citing year the cited-literature page treats as complete. The default is the previous calendar year; set a lower year to pin it while a reference harvest catches up. A higher value is ignored. The page's "Include … (incomplete)" checkbox shows the later years anyway | unset |

### Operations

| Variable | What it is | Default |
|---|---|---|
| `JB_DATABASE_URL` | Postgres DSN | local default |
| `JB_DB_POOL_SIZE` / `JB_DB_MAX_OVERFLOW` | API engine pool: connections kept open, and extra connections allowed under load (30 at most with the defaults). A second pool of 10 (`db.INNER_POOL_SIZE`) serves parallel queries and the persistent cache. Postgres allows 97 ordinary connections by default (`max_connections` 100) and the scheduler's job engines draw from the same number, so raise `max_connections` before raising these. A connection running a sort may use `work_mem` (64 MB) | `10` / `20` |
| `JB_DB_POOL_TIMEOUT` | Seconds a request waits for a pool connection before it fails | `30` |
| `JB_ADMIN_PASSWORD` | Admin panel password (`/admin`); empty disables the panel | empty |
| `JB_BOOTSTRAP` | `auto` (skips only a completed pipeline; refuses a partial one), `always`, or `off` | `auto` |
| `JB_LANDING_DIR` | Raw landing zone for downloaded files. Compose pins the bind mount to `./backend/landing`; the variable applies to non-compose runs | `landing` |
| `JB_UT_METADATA_DSN` | Twente-only: read-only ut-metadata Postgres for canonical works + the author roster (`authors` bootstrap step; skips cleanly when empty). Leave empty elsewhere; the works endpoints degrade to stats-only and `/authors` reports `enabled: false`. Currently off on the live demo; the works-merge features run on stats data only | empty |
| `JB_AUTHOR_SOURCE` | Author identity source. `local` uses the browser's own harvests; `utmd` reads the ut-metadata store as an accelerator and needs `JB_UT_METADATA_DSN` | `local` |
| `JB_ENABLE_USAGE_TRACKING` | Anonymous usage events (page paths, searches, dwell time, client errors; no cookies). `false` accepts and drops event batches instead of storing | `true` |
| `JB_ENABLE_USAGE_IP_TRACKING` | Record raw client IP addresses on stored `usage_events` rows (for country enrichment). `false` keeps visits, searches, and errors with `ip=NULL` | `false` |
| `JB_ENABLE_JOURNAL_CITATIONS` | Scaffold for per-journal "cited by your staff" counts; `false` keeps the harvest off | `false` |
| `JB_ENABLE_CITED_WORKS` | Cited-literature page: the reference lists of the institution's works. `false` returns 404 for the whole surface | `false` |
| `JB_USAGE_RETENTION_DAYS` | Days before the nightly job nulls a usage event's raw IP; the row and its country stay. `0` disables the job | `90` |
| `JB_TRUST_CF_HEADER` | Trust `CF-Connecting-IP` from a private or loopback proxy (only when behind Cloudflare; leave `false` behind institutional proxies) | `false` |
| `JB_RATE_LIMIT_PER_MINUTE` | Requests per minute each client IP may make to `/api`; `0` turns the limit off. See [Public API](#public-api) | `600` |
| `JB_RATE_LIMIT_HEAVY_PER_MINUTE` | Separate per-IP limit for CSV exports and the semantic search, recommendation, similar-journal, batch and collaboration-map routes | `60` |
| `JB_RATE_LIMIT_FEEDBACK_PER_MINUTE` | Separate per-IP limit for feedback submissions | `10` |
| `JB_CORS_ORIGINS` | JSON list of the origins the API accepts cross-origin requests from (CORS) | `["http://localhost:3000"]` |
| `JB_STATEMENT_TIMEOUT_MS` | Longest API statement, in ms, before it fails instead of holding a pool connection | `60000` |
| `JB_CACHE_MAX_MB` | RAM the three in-process caches (search facets, list snapshots, stale detail bundles) may hold together, estimated from the cached objects. Above it the least recently used entry goes, whichever cache holds it. An entry that the `cache_store` table holds goes before one that exists only in memory, because a miss on the second rebuilds it. One orgunit snapshot holds about 100 MB, so leave room for it inside the backend's 3 GB container limit, of which a literature-map build takes about 1.3 GB. A warm pass builds about 600 MB for two institutions, so the 640 MB default holds the full warm set without evicting early entries mid-pass. Any evicted entry can still be read back from `cache_store`, which takes 10 to 45 ms for most entries and about a second for the largest (28 MB) | `640` |
| `JB_CACHE_STORE_RESET` | `1` empties the response cache table (`cache_store`) when the backend starts. Set it for one deployment that must change answers at once; leave it empty otherwise. See [Response caches](#response-caches) | empty |
| `JB_WORK_FUNDERS_TTL_DAYS` | Days before `harvest_work_funders` re-fetches a work's funder records. The job reads it from the environment; it is not part of the admin settings schema | `30` |
| `JB_WORK_CITATIONS_TTL_DAYS` | Days before `harvest_work_citations` asks a DOI's citation count again | `30` |
| `JB_WORK_RETRACTIONS_TTL_DAYS` | Days before `harvest_work_retractions` re-checks a flagged DOI against Crossref | `30` |
| `JB_WORK_FULLTEXT_TTL_DAYS` | Days before `harvest_work_fulltext` asks Europe PMC about a DOI again; an empty answer also counts | `90` |
| `JB_FUNDER_AWARDS_TTL_DAYS` | Days before `harvest_funder_awards` matches a funder-and-award pair again | `90` |
| `JB_ORCID_API_TOKEN` | Optional ORCID public API token for the author ORCID harvest. Without it the harvest shares the keyless public quota (25k requests a day); with it, requests go to the member pool. Get a public token at orcid.org (sign in, then developer tools) | empty |
| `JB_ORCID_REFRESH_DAYS` | Days before the ORCID harvest re-reads an author's record | `30` |
| `JB_ORCID_MAX_AUTHORS_PER_RUN` | Authors with an ORCID that one run of the ORCID harvest reads per institution (two reads each). The first fill reads every author, and the nightly job covers every hosted institution, so with two institutions the cap holds a night near 17,000 reads, inside the keyless 25,000 a day; an author whose read failed is retried after a day, not after the refresh window | `4000` |
| `JB_ORCID_DISCOVERY_MAX_AUTHORS` | Authors without an ORCID that one nightly pass may run the name search for; `0` disables the search | `300` |
| `JB_ORCID_MAX_CANDIDATES_PER_AUTHOR` | Expanded-search hits stored per searched author; the review queue shows them as candidates | `5` |
| `JB_OPENALEX_AUTHOR_SWEEP_MAX_AUTHORS` | Authors per run of the per-author OpenAlex works sweep, 50 batched ids per keyed call; `0` disables the sweep | `2000` |
| `JB_CURATION_REPORT_PATH` | Where `reconcile` writes the curation report, relative to the working directory | `landing/reports/curation_report.html` |
| `JB_LOG_FORMAT` | `text` (human-readable with `[request-id]`) or `json` (one JSON object per line) | `text` |
| `JB_SETTINGS_YAML` | Path to admin-editable runtime settings overlay (mounted at `./backend/state/settings.yaml` in compose) | `settings.yaml` |
| `JB_DOCS_DIR` | Directory of Markdown documentation served via `/api/v1/docs` (compose mounts `./docs` read-only at `/app/docs`) | `docs` |
| `TZ` | Container timezone for scheduler cron logs | `UTC` |
| `JB_IGNORED_ISSNS` | JSON list of ISSNs the browser treats as nonexistent on every journal surface | empty |
| `JB_SOURCE_WAVE_CRON` | Cron schedule (UTC) for the weekly source wave, run by the `scheduler` service | `0 22 * * 0` (Sunday 22:00) |
| `JB_REFRESH_WAVE_CRON` | Cron schedule (UTC) for the nightly harvest wave, run by the `scheduler` service | `30 1 * * *` |
| `JB_BACKUP_CRON` | Cron schedule (UTC) for the nightly database backup | `0 4 * * *` |
| `JB_BACKUP_KEEP` | Nightly dump archives kept in `./backups` | `7` |
| `JB_ZENODO_DUMP_CRON` | Cron schedule (UTC) for the monthly CC BY-SA 4.0 dump and its Zenodo upload | `0 6 10 * *` (day 10, 06:00) |
| `JB_ZENODO_CLIENT_ID`, `JB_ZENODO_CLIENT_SECRET` | Zenodo OAuth application (confidential client, scopes `deposit:write` and `deposit:actions`) that publishes the monthly dump | unset (no upload) |
| `JB_WAVE_POLL_SECONDS` | Seconds between lock checks while a wave or `enrich` waits for another running wave | `60` |
| `JB_WAVE_CONCURRENCY` | Wave stages that run at the same time at most. See [How the waves run stages](#how-the-waves-run-stages) | `3` |
| `JB_ALERT_WEBHOOK_URL` | Incoming webhook (Slack or Mattermost) that receives one JSON message when a wave or the backup fails, or when a killed wave is found. See [Nightly scheduler](#nightly-scheduler) | unset |
| `JB_ALERT_HOST` | Name of this deployment in those alerts | container hostname |
| `JB_HEARTBEAT_URL` | Fallback URL that each wave and the backup ping once after ending well (healthchecks.io style) | unset |
| `JB_HEARTBEAT_REFRESH_URL` / `_SOURCE_URL` / `_BACKUP_URL` | Optional per-job heartbeat URLs for `refresh_wave.sh`, `source_wave.sh`, and `backup.sh` (each falls back to `JB_HEARTBEAT_URL`) | unset |

### Response caches

The API answers list, facet and detail requests from three caches in the backend's memory: search facets, list snapshots and stale detail bundles. Their keys carry the data epoch, so a harvest bump invalidates them, and each entry also expires on its own (after an hour or 24 hours). A search facet set lives 24 hours when it is a filter selection and an hour when the request carries a free-text query. Every entry the caches accept is also written to the `cache_store` table, with the query rows and `defaultdict` objects some of them hold, and a backend that starts with empty memory reads its entries back. A restart therefore costs no rebuilds: the first request after a restart is as fast as a warm one.

The backend builds the entries behind the default pages before a visitor asks for them. A warm pass runs two seconds after the backend starts. Another one runs whenever the data epoch has stayed the same for five minutes, which is after the last harvest run of a wave has bumped it, and again six hours after the previous pass. The pass sends the requests of the cited dashboard for both counting units, of the journal, publisher, faculty, funder, collaboration and deal lists, and of the pages one click from those lists to itself, for every institution that has authors. Each pass ends with a `snapshot warm:` log line that gives the number of steps, the failed steps, the slowest step and the megabytes it built. A failed step is logged and the pass goes on with the next.

Requests that arrive while an entry is being built wait for that one build instead of starting their own. Eight visitors who opened the cited dashboard on a cold cache used to start eight builds of its summary, at 31 to 82 seconds each, where one build alone takes 8.

The coverage figures of the cited dashboard (how many citing works the references harvest has matched) change while the backfill of that harvest runs, so they live five minutes instead of a day. A summary with older coverage figures is answered at once, and the figures are rebuilt in the background.

A deployment changes the code but keeps the table. Until an entry is built again, the table holds the previous build's answer for its key, and the backend serves that answer rather than make a visitor wait for a rebuild:

- A detail bundle is served at once and rebuilt in the background, the same way as after a harvest bump.
- A facet or snapshot entry is served at once, and the backend re-runs the same GET in the background with that entry bypassed, so the new code builds it. One of these re-runs runs at a time. A request that finds it busy keeps the stale answer, and the next request to that URL schedules the re-run again. The warm pass rebuilds the default views the same way.
So the first request to each URL after a deployment can return the previous build's answer. That is fine for most deployments. For one that must change answers at once (a response that has to stop showing some data, say), deploy with `JB_CACHE_STORE_RESET=1 ./deploy.sh`: the backend empties the table when it starts, and every first request is a cold build.

New writes delete rows older than two days. The table holds at most 2 GB in 20,000 rows, and an entry above 64 MB stays in memory only. The largest entry of a default page is the publisher snapshot of an institution, at 35 MB. A restored backup brings its `cache_store` rows along; the backend rebuilds the ones the previous build wrote.

CSV exports are kept the same way, as files under `landing/cache/exports/`. The large ones (a publisher's OpenAlex-only list, the cited works) run to 150 MB and take half a minute to render, so the first download of an export after a data change renders the file and every later download sends it, also after a restart and across deployments. A file older than a day is rendered again, files older than two days are deleted, and the folder holds about 4 GB at most (the oldest files go first). The cleanup runs after a new export, at most once every 10 minutes. `JB_CACHE_STORE_RESET=1` empties it too.

The semantic search does not query Postgres. The backend holds the embeddings of every journal in the search's scope in memory (about 95 MB per institution, at most two such sets at a time), builds each set at boot and again when the data epoch moves (the previous set answers meanwhile), and ranks a query against it in a few milliseconds whatever the cache state. The build copies the embeddings out of `journals` through the covering index `journals_semantic_corpus` (`issn_l` with `embedding` included), which takes 2 s (Postgres sending 62,000 vectors is the cost, not the scan) and up to 6 s on a cold cache. A built set is therefore also kept as a file under `landing/cache/corpus/`, named after its scope, the data epoch, the ignore list and the build, and the next start loads that file in 0.1 to 0.4 s instead. The journal recommender takes its candidate pool from the same set: the 240 nearest journals by cosine distance, ranked exactly, where an HNSW search took 2 s on a cold cache and missed some of the nearer journals. The similar-journal lists and the suggestions on author pages rank on the same set. They wait for a rebuild after the data epoch moves, because their filters depend on current deal data. No query uses the HNSW index on `journals.embedding` anymore.

### Literature mapper

The literature mapper at `/mapper` is a search workspace for one research question. You enter a question, papers you already know (seeds), search terms and a scope; **Update results** runs keyword search, OpenAlex meaning search, references and citing works of your papers, OpenAlex related works and Semantic Scholar recommendations, then ranks the combined list with a weighted reciprocal rank fusion and explains each result. Tabs keep screening, the Boolean search string with its exports, and the methods-by-targets gap map. A typical run costs about $0.01 of OpenAlex spend; repeated runs reuse stored data. It is off by default; `JB_ENABLE_MAPPER=false` answers 404 on `/mapper` and `/api/v1/mapper`. The pages and the API need the admin login (`JB_ADMIN_PASSWORD`); only `/api/v1/mapper/status` is open.

| Variable | What it is | Default |
|---|---|---|
| `JB_ENABLE_MAPPER` | Turns the mapper pages and API on | `false` |
| `JB_MAPPER_SERVER_BUDGET_USD` | OpenAlex spend in USD that the server key pays per project per UTC day. Above it, the API answers 402 until the user enters their own OpenAlex key in the mapper's key panel | `0.10` |
| `JB_MAPPER_FRESHNESS_DAYS` | Days a stored work or source answer counts as fresh; older ones are fetched again | `30` |
| `OPENAIRE_CLIENT_ID` / `OPENAIRE_CLIENT_SECRET` | Registered OpenAIRE Graph client; without it OpenAIRE lookups run anonymously at the lower rate limit | unset |

Users' own API keys (OpenAlex, Semantic Scholar, PubMed, OpenCitations, CORE) stay in their browser and travel in the `X-Mapper-Keys` request header. The server never stores them; the logging setup redacts the header, and API clients are pooled under a hash of the key. Every outgoing call is recorded in `mapper_requests` with its source, price class and cost; the budget and the usage figures in the workspace's bottom bar count these rows. Fetched works live in `mapper_works` and are shared by all projects, so a second project or a repeated expansion round reads them from the database instead of the network. The HTTP cache and the bibliocanon store live under `landing/mapper/`.

Two optional models run on the server. Embeddings for result similarity, result clusters and the map reuse the journal search model. SapBERT synonym suggestions download about 120 MB from Hugging Face the first time a project switches them on (its weights come from UMLS, which has license terms, so each project opts in). GLiNER entity extraction is not available on the server.

The gap map's quotes are verbatim sentences from the candidate works' open
full text, read through `bibliofabric.jats`. A document that does not
parse, or that is not a full article because Europe PMC withholds its
body, adds nothing: the work could not be read. A full text that was read
and holds no gap cue sentence adds nothing either. The map shows a quote
only from a work whose full text yielded a sentence. A work whose full
text fails in any other way is logged as a failure of that work, and a
rate limit or an exhausted quota fails the build, so the client's pace
holds.

## First boot

The first boot runs in two phases. The one-shot `bootstrap` service runs
the core phase (`jobs/bootstrap.py --phase core`), which covers the
journal layer, the deal register and every institution's works through
statistics and participation. `backend`, `frontend` and `scheduler` wait for it. The
one-shot `enrich` service then runs the enrichment phase (`--phase
enrich`: author roster, funder chain, work signals, collaboration partners,
the embeddings refresh, Wikidata and Crossref gap fills) while the site is
up; nothing waits for it. It starts only when no harvest wave runs (see
"Alerts and recovery"). A plain `docker compose up -d --build` therefore
blocks for the core phase (about two hours on 4 CPUs). Start the database
and the bootstrap explicitly, follow the bootstrap log, then bring up the
rest:

```bash
cp .env.example .env   # then edit
docker compose build                 # one backend image serves backend, scheduler, bootstrap and enrich
docker compose up -d db bootstrap
docker compose logs -f bootstrap    # Ctrl-C any time; the pipeline keeps running
# once the log shows the bootstrap summary:
docker compose up -d                # site, scheduler and the enrich service
```

Existing deployments that predate the `backend/state/` settings directory
move their overlay once, before the redeploy that introduces it (the file
is gitignored; fresh clones need nothing because the entrypoint seeds the
example):

```bash
mkdir backend/state && mv backend/settings.yaml backend/state/
```

The one-shot `bootstrap` service runs `backend/jobs/bootstrap.py`, which
executes the harvest jobs as a dependency DAG. Independent steps (OpenAlex
journals, the deal harvests, OpenAPC, your repository) run concurrently,
and everything else starts as soon as its inputs are in. A failed step stops
new steps from launching and is named in the summary; the backend service
stays down until the pipeline succeeds, so a half-filled database is never
served.

The steps derived from journal rows do not wait for the journals sweep to
finish. Every OpenAlex journal upsert stamps `journals.ingest_seq`, and the
follower steps (`scimagojr`, `flags`, `doaj`, `ltwa-abbrevs`, `embeddings`;
`FOLLOWERS` in `jobs/bootstrap.py`) keep a watermark in `harvest_state`
(`local` / `journal_follow`). While the sweep lands pages, each follower
reruns with `--follow` as soon as 10,000 or 20,000 new journals are past
its watermark, and once more after the sweep ends. Writers that can overlap
take one Postgres advisory lock per write transaction
(`harvest/follow.py`), so they cannot deadlock. The deal-register ISSN
steps still wait for the whole universe; if they ran earlier, they would ask the
ISSN Portal for ISSNs that the sweep still brings.

A spent OpenAlex budget does not fail the first boot. A credit-priced step
that reaches `JB_OPENALEX_RESERVE_USD` keeps what it stored and registers
itself as paused (`harvest_state` `local` / `paused`; the sweep also stores
its cursor). The plan still completes, prints the paused steps, and the
site starts on the data harvested so far. `jobs/resume_paused.py`, the first
stage of the nightly wave, continues them after the 00:00 UTC reset, and
the admin status card lists them until then.

On the 4-CPU trial of 2026-12-01 (Twente, data window 2025 to 2025) the
core phase took about two hours: 88 minutes of journals sweep with the
followers alongside, then about 35 minutes for the deal-register steps,
OpenAIRE and the statistics. The enrichment phase took about an hour more,
mostly OpenCitations (44 minutes) and the author resolution (32 minutes).
Subsequent restarts are cheap. In `auto` mode each phase skips itself once
a plan run of that phase completed and left its marker in `harvest_state`
(source `local`, entity type `bootstrap_plan`, filter set `core`, `enrich`,
or `full` for an unsplit run; bootstrap writes the marker itself on exit
0, and the value `backfill` also counts for both phases).
When journals exist but no core marker does (a bootstrap died partway),
`auto` exits nonzero and names the repair path instead of silently serving a
half-filled database. The enrichment phase refuses to start before the
core phase completed.

Useful variants (run inside the backend image, for example
`docker compose run --rm bootstrap uv run --no-dev python jobs/bootstrap.py --always`).

- `--phase core|enrich` runs one phase; without it a run covers both.
- `--always` re-runs the whole pipeline (every job is idempotent).
- `--from <step>` re-runs one step and everything after it, serially, in the
  listed order; this is the repair path.
- `--institution <code>` re-runs every per-institution step of the plan for
  that code (the `INST_STEPS` list in `jobs/bootstrap.py`: repository
  harvest, CERIF enrichment and entities, work enrichment, OpenAIRE and its
  per-work facts, stats, participation, the OpenAlex works store, the author
  chain, DataCite enrichment, preprints, research outputs).
  Global steps are skipped; the shared layer is already in place.

## What the harvests build

The table lists the jobs in roughly the bootstrap order (`jobs/bootstrap.py`
GLOBAL_STEPS, then INST_STEPS, then the shared funder, signal and
collaboration chains, and embeddings); the daily wave (see "Daily refresh
wave" below) repeats a subset of these stages.

| Job | Source | Produces |
|---|---|---|
| `fetch_ecb_rates` | ECB euro foreign-exchange reference rates (`eurofxref-hist.zip`, free) | The daily history zip that `journal_browser.currency` reads (through `CurrencyConverter(currency_file=...)`) when it converts APC prices to EUR. Without a landed copy (a fresh install, or a failed download), the module falls back to the table bundled in the `currencyconverter` wheel, which ends at its 2026-10-30 release. Weekly via `source_wave.sh` (stage `ecb-rates`, first); at bootstrap it runs before the journal steps for the same reason |
| `harvest_journals` | OpenAlex | The journal universe (~186k rows), ISSNs, topics, OA status. Default route is credit-free (deal seed + singleton delta for missing journals; singleton GETs bill $0); `--refresh` re-fetches every stored journal via $0 singleton GETs to pick up upstream corrections (counts fields). `--refresh-stale` (used by the weekly source wave) re-fetches stored journals whose latest payload is older than 30 days, capped at 40,000 per run. Journals where OpenAlex is on one side of a listed disagreement go first once their payload is older than 7 days, so the public discrepancy page shows a current OpenAlex value. `--sweep-all` lists every source (credit-priced, $0.0001 per 100-source page, about $0.19 in all; needs an API key). The first boot runs it, every page commits with its cursor, and a rerun after a stop continues from that cursor |
| `harvest_publishers` | OpenAlex | Publisher lineage: `journals.publisher_canonical` groups sub-brands (e.g. IEEE Communications Society) under their root publisher. Ids absent from a response cache as NULL-lineage rows and are retried after a week. Credit-priced only on a fresh install |
| `scrape_openaccess_nl` | openaccess.nl | Deal pages: narrative, conditions, participation text. Fetching and parsing live in `websources.openaccessnl` (see "The websources package and the drop guard" below); the run fails when the publisher or deal counts drop more than 30 percent below the last full run unless it is started with `--allow-drop` |
| `ingest_jct` | cOAlition S JCT public dump, read through `bibliofabric.jct` | ESAC agreements + journal lists |
| `harvest_jct_calculate` | cOAlition S JCT live `/calculate` API, read through `bibliofabric.jct` (no key; the client paces itself at one request per second) | `jct_calculations`: the Journal Checker Tool's own compliance answer per (journal, JCT funder id, institution ROR), raw JSON plus the parsed verdict, keyed exactly as the query was sent. Prefills NWO and Horizon Europe across the institution's published-in journals (`journal_flags.works_count` > 0, the same universe `compute_compliance` uses); rows older than `--ttl-days` (default 35) or missing go first, so a `--limit` sample resumes. A run lock makes a second concurrent run exit, and the run fails when more fetches error than succeed. About 7,400 UT journals and 2 funders is roughly 4 hours; the other mapped funders fill on demand from the compliance endpoint. Every run also writes the cross-check against OJB's own four-route verdicts (agreement rate and per-route disagreements) to `landing/reports/jct-crosscheck/<date>/<inst>.json`. Monthly via `jct_prefill.sh` (`JB_JCT_PREFILL_CRON`) |
| `ingest_oaforward` | OA Forward registry of open publishing agreements, read through `websources.oaforward` (WordPress REST route first, the rendered page as fallback) | Agreements a hosted institution signed itself (no journal lists); the run fails when the agreement or term counts drop more than 30 percent below the last full run unless it is started with `--allow-drop` (see "The websources package and the drop guard" below) |
| `reconcile` | the two above | The deal register; participation per hosted institution (non-participation = no `deal_institutions` row; shared deals are never deleted) |
| `backfill_issn_l` | issn_map | Links deal journal ISSNs to the canonical ISSN-L |
| `harvest_issn_portal` | ISSN Portal (free, no key) | Resolves the deal journal ISSNs `backfill_issn_l` still flags, one JSON-LD request per ISSN at one request per second, and writes `issn_map` rows with source `issn_portal`. Cancelled ISSNs (the old identifiers of renamed journals) resolve through their successor. Rows whose ISSN-L now matches a journal lose the `needs_curation` flag; the rest stay flagged. Only flagged ISSNs are asked about, so a finished database makes no calls |
| `harvest_publisher_ror` | OpenAlex publishers (cached responses, free route) and ROR API (free, no key) | For publishers without a ROR link: confirms the match from the registry ids on the OpenAlex record (ROR, Wikidata, GRID) and stores `ror_id`, `ror_match_method`, `ror_matched_at`, country, and types. A single exact name match is only logged as a review candidate; ambiguous names are never written. Only unmatched publishers are asked about, so a finished database makes no calls |
| `harvest_journal_host_types` | stored OpenAlex journal payloads (free), OpenAlex publishers/institutions ($0 singleton batch GETs), ROR API (free, no key), Wikidata SPARQL (free) | Publisher typing for journals neither Jisc nor a publisher row can label (`publisher_id` NULL and no mapped Jisc relationship — mostly book series and proceedings): the OpenAlex source payload's `host_organization` resolves to the host publisher (its lineage root when it has no ROR id) or institution, and the journal stores `host_ror_id`, `host_ror_types`, and a Wikidata P31-derived class `host_wikidata_class` (a learned society or professional association overrides a wrong ROR reading — ROR types the IEEE's duplicate record `education` — while a Wikidata "publisher" never does, so MIT Press stays university_press). `services/bibliodiversity` reads the columns between Jisc and the publisher row (`publisher_types.py` owns the precedence). Only works-referenced journals still missing a usable type are resolved, so a finished database makes no calls; journals whose host chain yields nothing stay in the pool at no call cost |
| `ingest_openapc` | OpenAPC dataset, read through `bibliofabric.openapc` from the Zenodo release pinned by `RELEASE_PIN` in `harvest/openapc.py` (`v5.17.2-1-0` on 2026-12-09; the pin follows a versioned release instead of the moving `master` branch, and bumping it is a deliberate data change because aggregates and evidence rows shift with the release) | APC evidence and per-journal aggregates |
| `ingest_scimagojr` | tracked seed CSVs, materialized into landing on first use | Quartiles (scimagojr.com is behind Cloudflare protection; the update procedure is under "Manual and repair jobs" below; `backend/data/` holds the tracked first-boot seeds only) |
| `backfill_flags` | register + stats | Curation flags, browse visibility |
| `harvest_oa_colors` | locally stored OpenAlex works | Observed OA status on journals: the most common `oa_status` of each journal's stored works, recomputed every run and written only where it differs from the stored color. A journal whose works all left the store keeps its last color |
| `harvest_doaj` | DOAJ bulk CSV | DOAJ canon: `doaj_in_doaj`, APC flags per journal, plus the record's license list, preservation services, languages, subjects, OA start year, BOAI flag, and review process (`doaj_*` columns), plus one stored DOAJ record per matched journal (`source_records`, source `doaj`, entity `journal`: the DOAJ API `bibjson` shape rebuilt from the CSV row) |
| `fuse_venues` | locally stored DOAJ journal records + OpenAlex source payloads | bibliocanon's fused venue facts on journals: `fused_has_apc` (the DOAJ charge answer through the library's authority rules, so an OpenAlex list price no longer overrides a DOAJ no-fee declaration), `fused_oa_model` (the library's `diamond`/`gold`/`open` model), and `fused_provenance` (per-field source values, shown on the journal detail page). No API calls. Incremental: only journals whose DOAJ or OpenAlex input changed since the last fusion stamp. A journal DOAJ lists without a stored record (matched before the harvest kept records) is skipped and counted in `skipped_without_doaj_record`, so its last fusion stands until the DOAJ harvest stores the record. Weekly via `source_wave.sh` (stage `venue-fusion`, right after `doaj`) and a bootstrap step with the same name |
| `harvest_wikidata_journals` | Wikidata SPARQL (free) | Gap fill for `journals.homepage_url` and `journals.language`: batched SPARQL by ISSN (P236) over journals where either is NULL, with `homepage_url_source` / `language_source` set to `wikidata`. Never overwrites OpenAlex, DOAJ, or manually set values. One run asks about 15,000 journals (about 25 minutes) and stamps `journals.wikidata_checked_at`; never-asked journals go first, so the weekly runs cycle through the whole list in about twelve weeks |
| `harvest_crossref_journals` | Crossref journals API (free, polite pool) | `journals.crossref_dois_by_year`, `crossref_coverage`, and `crossref_harvested_at` for the bounded deal-covered plus recommended pool. Crossref returns 404 for DOAJ-only journals; those keep their previous values or stay NULL, and the detail card hides when no record exists |
| `harvest_ltwa_abbrevs` | ISSN LTWA table (free) | `journals.short_title`: ISO 4 abbreviations built from the LTWA word list, recomputed over all journals each run; only changed rows are written |
| `harvest_jisc` + `normalize_jisc` | Jisc Open Policy Finder | Green-OA policies per journal (`jisc_*` columns). Skips cleanly when `JB_JISC_API_KEY` is unset; the weekly source wave runs `normalize_jisc` right after the sweep to stamp the journal columns |
| `harvest_re3data_repositories` | re3data API, schema 4.0 (free, no key), through `bibliofabric.re3data` | re3data facts on `jisc_repositories`: `re3data_id`, certificates (`re3data_certificates`, e.g. CoreTrustSeal with its dates and evidence URL), PID systems (`re3data_pid_systems`), and data licences (`re3data_licenses`); the green-OA panel shows them next to a linked repository. Matching is strict: a re3data id mined from the repository's OAI Identify description (`source_records`, source `oai_pmh`) wins; otherwise a re3data name search must give a normalized-exact name match, and a re3data `repository_url` host that contradicts the `jisc_repositories.url` host rejects the match. Several same-named records need exactly one host match, or nothing is written. Every checked row stores its answer in `source_records` (source `re3data`) and rests for `--ttl-days` (default 90), so a finished corpus makes no calls; the first full pass takes about an hour, because the client paces itself at 2 requests per second. `--limit N` caps a test run. Weekly via `source_wave.sh` (stage `re3data-repositories`, after `oai-repositories`) |
| `harvest_pure` | your repository OAI-PMH | The works corpus. The weekly wave passes `--full-sweep`: every year of the data window, then the retirement of records the repository dropped. Retirement runs only after a complete sweep, only within the swept years, and refuses when a year returns no records or more than 10 percent of the swept works are absent |
| `harvest_pure` with `--cerif` | your repository OAI-PMH (CERIF sets) | The CERIF publication records with their author lists; `backfill_pure_authors` turns them into `work_pure_authors` |
| `harvest_pure_entities` | your repository OAI-PMH (CERIF entity sets) | Orgunits and persons (`pure_orgs`, `pure_persons`): the org tree and the author roster |
| `apply_org_edges` | tracked file `backend/data/org_edges/<code>.yaml` | Owner-approved parent edges for orgunits the OAI snapshot lists without a parent (`pure_org_parents`; currently UT's two faculty edges). Weekly via `source_wave.sh` (stage `org-edges:<code>`, right after `pure-entities`); the orgs rebuild deletes the edges through its delete cascade, so the stage puts the file's edges back. An institution without a file is a no-op |
| `enrich_works` | OpenAlex + Crossref | DOIs, types, citation counts per work (OpenAlex rung: $0 singleton GETs, runs ungated); the Crossref rung lands the payloads the author ORCID corroboration reads |
| `harvest_openaire` | OpenAIRE Graph | Institution works matched by DOI |
| `harvest_openaire_persons` | OpenAIRE Graph (`persons.batch_get_by_orcid`) | `openaire_persons`: one person record per stored author ORCID, stored verbatim in `source_records` and derived into the author page's ORCID block. Evidence only; rows older than 30 days are re-read. Weekly via `source_wave.sh` after the institution's OpenAIRE works stage |
| `derive_openaire_facts` | stored OpenAIRE products | Per-work facts row: diamond flag, usage, FOS, projects, abstract, license |
| `harvest_openaire_enrich` | OpenAIRE Graph (`researchProducts` by DOI) | `openaire_enriched`: abstract and license for institution DOIs the identity match missed; the publications list shows the abstract for works without an OpenAlex record. Rows older than `--ttl-days` (default 90) are asked again. Weekly via `source_wave.sh` |
| `harvest_openaire_links` | OpenAIRE Graph links route (`sourcePid` = bare work DOI) | `openaire_work_links`: relation targets of confirmed DOI'd works. Stamps `openaire_work_facts.links_fetched_at` on every fetched work, never-fetched works first and then the oldest stamp, at most `--limit` works per institution (default 2,000, about 19 minutes; `--limit 0` fetches every due work). A work is asked again after `--ttl-days` (default 90). A run lock makes a second concurrent run exit, and the run fails when more fetches error than succeed. Nightly backlog via `refresh_wave.sh` |
| `harvest_opindx` | Opindx OJF5 dataset on Zenodo (concept 23599869, CC-BY-4.0), through `bibliofabric.zenodo` | `opindx_journals`: the newest citation year's scores, replaced wholesale, with the dataset run and the pinned OpenAlex snapshot from `ojf5_manifest.json`. After each load the job compares them with OJB's OpenAlex venue data (about four minutes) and stores the result as `cache/opindx_discrepancies.json` in the landing dir, which the admin disagreements page shows. Weekly via `source_wave.sh` |
| `harvest_stats` | all of the above | Per-journal, per-year statistics. Credit-priced works filter ($0.0001 per page). Below the budget reserve it stops, closes its run as failed, and leaves the aggregate tables at their previous values |
| `build_openalex_works` | stored works-stats payloads | The normalized OpenAlex works store behind the works tab and the standalone author path |
| `backfill_parts` | OpenAlex ($0 single-entity GETs) | Part-of chips for Graph v12 payloads; resumable and idempotent |
| `backfill_pure_authors` | stored CERIF publication records | The `pure-authors` step and the only writer of `work_pure_authors`: full-replaces each work's pure authorship edges from the latest stored record (an export version beats a stream version). Incremental from the last completed run; `--full` re-parses every record |
| `harvest_author_orcid` | ORCID public API (optional `JB_ORCID_API_TOKEN` for the member pool; keyless requests share the 25k/day public quota, and the client paces itself either way) | Per-author ORCID evidence (`author_orcid_records`, `author_orcid_works`, `author_orcid_employments`): works the researcher's own ORCID record claims, matched to institution works by DOI, and employment affiliations with ROR ids. Runs TTL-incrementally (`JB_ORCID_REFRESH_DAYS`) in rotating slices so a nightly pass never exceeds the keyless quota. For authors without an ORCID, a bounded `expanded_search` by name lands candidates only (`author_orcid_candidates` and `author_identities` rows with source `orcid`); a name match never confirms an identity, and the admin review decides. Nightly via `refresh_wave.sh`, before `resolve_author_ids` so the orcid-works rung reads fresh evidence |
| `resolve_author_ids` | OpenAlex works listings + $0 singleton GETs | Author identity resolution (the cascade); the ORCID evidence above feeds two rungs: `orcid-works` confirms a name candidate whose own ORCID record claims exactly its matched works, and an ORCID employment naming the institution's ROR feeds the affiliation arm; budget-capped: stops below the reserve, needs an API key for the works listings |
| `ingest_authors` | local stores by default (`author_source=local`; the `JB_UT_METADATA_DSN` canonical-works DB is an opt-in accelerator) | Per-institution author roster: identity, faculty/research group/org derivation, work edges; also fills `crossref_orcid` from the stored Crossref payloads; run `enrich_works` first for maximum coverage |
| `harvest_work_funders` | OpenAlex ($0 single-entity GETs per DOI, staleness-gated: only works whose last fetch is older than 30 days) | `work_funders`: grant lines per work |
| `harvest_funder_awards` | OpenAlex awards. Matching pairs unknown to the table costs one list request per 100 award numbers ($0.0001 each) and gates on `openalex_budget_ok()`; known award ids refresh through $0 singleton GETs. Pairs OpenAlex does not answer keep a row with a NULL award id and leave the sweep for 90 days (`--ttl-days`) | `funder_awards`: one grant row per distinct `work_funders` award line, keyed on the same (funder id, award string); titles, amounts, currencies, dates, and lead investigators behind the funder pages' grants section. Raw payloads land in `source_records` |
| `harvest_openalex_funders` | OpenAlex ($0 singleton GETs) | `openalex_funders` gap-filled from works-linked funder ids |
| `harvest_openaire_funders` | OpenAIRE Graph | Curated funder canon pull |
| `harvest_cited_works` | OpenAlex ($0 singleton GETs, paced at `JB_CITED_WORKS_RPS`; `--bulk` takes list requests of 100 ids at $0.0001 each) and Europe PMC (free) | The cited-works chain: the reference lists of the institution's confirmed works (`citing_work_refs`, `work_references`), the cited works and their payloads (`cited_works`, `source_records` entity `cited_work`), and the flat `cited_reference_facts` the cited-literature page reads. One job with six steps (`seed`, `references`, `jats-refs`, `cited`, `publishers`, `project`); details in [docs/data-pipeline/cited-works.md](docs/data-pipeline/cited-works.md). `bootstrap --phase enrich` runs a 50,000-work seed only when `JB_ENABLE_CITED_WORKS=true`; the job is out of the nightly and weekly waves, so full historical backfills and later refreshes run by hand. The first backfill takes 10 to 13 hours of $0 singleton GETs for the University of Twente's works from 2020 on; `--bulk` does it in about an hour for about $0.80 in list requests, and `--citing-year` phases it across days. A run holds a Postgres advisory lock, so two runs cannot overlap |
| `derive_work_partners` | stored OpenAlex and OpenAIRE work payloads | `work_partners` (one row per work and partner ROR id) and stub `partner_institutions` rows for the Partners page |
| `derive_funder_aliases` | stored `work_funders` and OpenAIRE projects | `funder_aliases`: OpenAIRE funder names resolved to OpenAlex funders, by display name or by shared grant numbers |
| `harvest_ror` | ROR API (free, no key) and the monthly Zenodo data dump | `partner_institutions`: name, type, place and coordinates per partner; refreshes records older than 30 days, and bulk-refreshes every partner from the newest dump release (`--dump-latest`, skipped when that release is already stored) |
| `harvest_work_citations` | OpenCitations REST API v2 (free, no key; one count request per DOI at 3 requests per second) | `work_citation_counts`: a citation count for each DOI of a hosted work that OpenAlex has no record for (those rows would otherwise show 0 citations; works OpenAlex knows keep its count). An unknown DOI stores a zero and leaves the sweep until the 30-day window (`--ttl-days`) closes |
| `harvest_work_retractions` | Crossref `/works` (polite pool, one request per flagged DOI) | `work_retractions`: a Crossref-confirmed retraction flag, the retraction notice DOI, and an agreement stamp (`confirmed`, `openalex_only`, `crossref_missing`) for each DOI OpenAlex flags as retracted. Reruns only re-ask DOIs older than 30 days |
| `harvest_work_fulltext` | Europe PMC search API (free, no key; one core search per 50 DOIs) | `work_fulltext_links`: the PMCID and free full-text availability of PubMed-indexed works; an empty search stores a miss so non-PubMed works leave the sweep until the 90-day window closes. Weekly via `source_wave.sh`, which passes `--limit 10000`. One search asks for 50 DOIs at once, because Europe PMC takes 0.2 to 6 seconds per answer whatever its size. With one request per DOI the live sweep moved about 1,200 DOIs an hour, and it now moves 25,000 to 65,000 an hour. About one record in eight prints no DOI, so a few extra searches by PMCID find which asked DOI it answers; a chunk whose answer cannot be mapped falls back to one search per DOI. A run of 10,000 takes 10 to 25 minutes, more when many records print no DOI; the first fill of the 87,000 DOIs of both institutions takes about nine weeks at the weekly cap, and the 90-day refresh after that stays under the cap |
| `harvest_enrich_datacite` | doi.org registration-agency route (free, `mailto` contact pool) and the DataCite API for DataCite-registered DOIs | The DataCite rung of the work-enrichment ladder: every DOI the OpenAlex and Crossref rungs missed gets one batched agency lookup; DataCite DOIs store their record in `source_records`, confirm a `work_identity` row (source `datacite`, matched_by `doi`), and fill `works.work_type` / `works.publisher` only where Pure left them NULL. DOIs other agencies register get a `missing` identity stamp, so re-runs never ask doi.org about them again |
| `harvest_preprints` | arXiv Atom API (title search) and the bioRxiv/medRxiv published-article API | arXiv pass: DOI-less article and preprint works are title-searched, newest first, and a DOI is accepted only as a `candidate` identity row when pg_trgm title similarity reaches 0.80 (score and `published_doi` recorded in the row). rxiv pass: `10.1101/` DOIs get the published-article link; a hit confirms the identity row and records the journal article DOI. Near misses and unpublished preprints get `missing` rows, so re-runs skip them; so does a DOI the bioRxiv API answers with "not recognizable" (the client raises that as `APIError`, any other rejected request fails the run). Two Pure records of one paper share a title and search to the same preprint; the first work keeps the link and the later one is counted in `already_linked` and searched again next run. arXiv answers about one search every three seconds, so the weekly wave passes `--limit 1000` (about 50 minutes per institution); the University of Twente backlog of about 14,000 DOI-less works clears in roughly 14 weeks |
| `harvest_research_outputs` | DataCite and Zenodo search APIs, queried per institution name | `research_outputs` + `research_output_authors`: records whose creators carry an author's exact ORCID (normalized, dashed form) become the datasets-and-software canon; the first source to create a row keeps it and `item_type` only moves away from `other`. Upserts by DOI, so re-runs refresh display fields without duplicating |
| `harvest_scholix` | Scholexplorer link API (`source_pid` = bare work DOI; resolver URLs or `doi:` prefixes return 0 links) | `research_outputs` rows with source `scholix` plus `work_research_links`: dataset and software targets of institutional work DOIs, relation name included. A target whose creators carry a confirmed ORCID of an institution author also gets its `research_output_authors` rows, which puts it on that author's page next to the linked work; identifiers OpenAIRE inferred from co-authorship (`orcid_pending`) are ignored. Each checked work gets a `works.scholix_checked_at` stamp. A run asks at most `JB_SCHOLIX_LIMIT` works per institution (default 1500), never-checked works first and then the oldest check, so the nightly run works through the corpus as a resumable backlog (the host paces itself to about one request per second) |
| `harvest_people_utwente` | people.utwente.nl directory (its own JSON-RPC search endpoint) | Per-author people profile: portrait, canonical name, email, org list, org edges resolved onto `pure_orgs` (`people_utwente_person_orgs`, gap-fill evidence like `pure_person_orgs`), and the profile's research.utwente.nl portal link as the match oracle. Runs 20 author pipelines in flight (`--concurrency`), so the confirmed roster takes roughly 30-45 minutes; external, so keep it out of the daily wave. Outcomes are stamped in batches of 50, so re-runs only see new authors (`--retry-missed` / `--refresh` re-open old ones) |
| `embed_journals` | stats-built text | Journal embeddings for similar-journals. Each vector stores the sha256 of its text, so a rerun only embeds new or changed texts; `--follow` embeds the journals stamped since the last run |

The recommendation features (journal similar lists, author similar lists
and alternatives, the journal finder) offer only journals with OpenAlex
works in
the current or previous year that Scimago, DOAJ, an institutional deal, or an
OpenAlex `listed_in` entry vouches for (`services/search/recommendable.py`).
`harvest_journals` refreshes `journals.listed_in` and `last_active_year`, so
run it with `--refresh` when those inputs look stale. Browse and semantic
search apply the same two filters by default; users can switch each off
(`active=false`, `vouched=false`).

### The websources package and the drop guard

`backend/src/websources/` holds the fetching and parsing for sites and
files read outside bibliofabric. Eight subpackages are implemented:

- `aipolicy`: host probes (`robots.txt`, `tdmrep.json`, homepage TDM meta/headers, `ai.txt`) behind `probe_ai_policies`.
- `doaj_changelog`: DOAJ withdrawn-journals CSV/XLSX parser behind `load_doaj_withdrawals`.
- `hijacked`: Retraction Watch Hijacked Journal Checker CSV parser behind `load_hijacked_journals`.
- `openaccessnl`: the openaccess.nl deal pages
  (`scrape_openaccess_nl`).
- `oaforward`: the OA Forward agreement pages (`ingest_oaforward`).
  The client asks the site's WordPress REST route
  (`/wp-json/wp/v2/pages?slug=...`) for the page object first and falls
  back to the rendered HTML page when the route answers with an error;
  both land apart, and the same parser reads either.
- `peopleutwente`: the people.utwente.nl profile search, profiles and
  photos behind `harvest_people_utwente`.
- `portico`: Portico preserved e-journals XLSX holdings parser behind `harvest_preservation`.
- `scimago`: the SCImago Journal and Country Rank export parser behind
  `ingest_scimagojr`.

The contract for every module:

- A client takes an injected fetch function, returns typed models, and
  never touches the database or the settings. journal-browser injects a
  fetcher that saves every page to the landing store before it is
  parsed, so a break always leaves the page the parser choked on.
- A parse function raises `SourceChangedError` when a required page
  element is missing, and `AccessBlockedError` when a bot wall answers.
  It fails the run instead of producing silent empty output.
- Import-linter enforces the direction: `websources` never imports
  `journal_browser`, and `services` and `routers` never import
  `websources`, so a request can never end in a scrape. The eight site
  modules never import each other (`uv run lint-imports` checks all of
  this).

Each subpackage carries a README.md with the site facts, the request
volume, and what we would ask an API for.

#### The drop guard (`--allow-drop`)

A page-built-for-people source can still parse while silently stating
fewer rows, and no selector check catches that. `run_harvest`
(harvest/common.py) therefore compares a run's count keys with the last
completed full run of the same source, entity type and institution, and
fails the run when a count drops more than 30 percent. A job opts in by
naming its count keys. Three jobs do:

| Job | Keys |
|---|---|
| `scrape_openaccess_nl` | `publishers`, `deals_parsed` |
| `ingest_oaforward` | `agreements`, `with_terms` |
| `ingest_scimagojr` | one `rows_<year>` key per loaded export |

The failure message names the key, both counts and the flag:

    openaccess.nl: deals_parsed fell from 70 to 18 (-74%, more than the
    30% drop guard); rerun with --allow-drop to accept

Rules of the guard:

- A first run passes (no reference run exists yet).
- A run started with `--limit` neither checks the guard nor counts as
  the reference; the cap is recorded in its `harvest_runs.stats` as a
  `limit` key, and later runs skip any stats row that carries it.
- `--allow-drop` accepts the drop and completes the run; the warning
  stays in the job log.
- One deal page failing to fetch or parse is isolated and recorded as a
  parse failure, as before; the guard catches the case where many fail
  or the pages themselves state less.

`harvest_people_utwente` does not use the drop guard: its runs are
incremental and only ask about authors without a people row yet, so a
smaller count is a finished sweep, not a site change.

#### The live check

`backend/scripts/verify_websources.py` fetches a small live sample with
the project user agent, parses it with the same module the harvest uses,
and prints counts and per-field fill rates next to the reference counts
from the last completed run. It writes nothing to the database or the
landing store:

    cd backend && uv run python scripts/verify_websources.py --source openaccessnl --limit 5
    cd backend && uv run python scripts/verify_websources.py --source oaforward --limit 5
    cd backend && uv run python scripts/verify_websources.py --source peopleutwente --limit 5

Run it after a suspected break (the failed run's landing files are the
input for the repair loop) and at the end of the weekly source wave, where
`source_wave.sh` runs all three as a non-fatal report. Exit status 1 means
the module raised `SourceChangedError` or `AccessBlockedError` on the sample.

### APC prices

Two sets of columns keep a publisher's list price apart from what authors
paid. Both are recomputed by `harvest.denorm.refresh_apcs`, which runs after
`ingest_openapc`, `harvest_journals` and `harvest_doaj`.

- `journals.list_price_source`, `_currency`, `_amount`, `_year` and `_euro`
  hold the publisher's list price. The OpenAlex `apc_prices` entry wins: EUR
  first, then USD, then an entry with an exchange rate, then the first
  entry. Without one, the DOAJ maximum APC is used. `_year` is the year that
  source was last harvested, because neither source dates its price. `_euro`
  is the amount in euros at the 1 January ECB rate of the year of the
  refresh, or NULL when the currency has no rate. This display price is
  independent of the OA classification: since the bibliocanon venue fusion
  (`fuse_venues`, 2026-12-11) a DOAJ declaration that the journal is free
  makes the journal diamond even when OpenAlex still lists a price, and the
  detail page shows both sources' values in the fused field provenance.
- `journals.latest_apc_euro` and `latest_apc_period` hold the mean amount
  paid in the newest OpenAPC period with an article paid above €0. OpenAPC
  records an article that an agreement paid for as €0, and some rows carry
  no amount (`NA`). Both kinds count in `article_count` only, and the €0
  ones also in `journal_apc_aggregates.zero_count`; `paid_count` counts the
  rest. `euro_min`, `euro_max` and `euro_mean` cover the paid articles.

Browse, the APC filter and sort, and the finder budget use the list price.
They fall back to the paid mean for a journal without a list price. After
migration 0005, periods that mixed paid and €0 articles keep approximate
figures until `uv run python jobs/ingest_openapc.py` rebuilds the table.

### Manual and repair jobs

These jobs are not in bootstrap or the daily wave. All run from `backend/` as
`uv run python jobs/...`:

| Job | When to use it |
|---|---|
| `import_pure_export.py` | Manual ops import (`--file PATH`): stores a Pure backend export verbatim as `work_cerif_full`. The OAI stream truncates author identity; run this before/with the `pure-authors` backfill so author lists are full |
| `jobs/oneoff/import_utmetadata_works.py` | Twente only: copies the ut-metadata canonical works into `works` (full year range without a re-harvest); needs `JB_UT_METADATA_DSN` |
| `jobs/oneoff/import_utmetadata_raw.py` | Twente only: copies the verbatim OpenAlex/OpenAIRE/Pure/Crossref records behind that corpus into `source_records` and rebuilds the OA stats window |
| `jobs/oneoff/verify_utmetadata.py` | Dev-only gate comparing the local works table against ut-metadata (needs a reachable DSN) |
| `jobs/oneoff/bulk_work_identity.py` | Deploy-time curation: bulk-confirm/bulk-miss work identities from a decisions file |
| `jobs/oneoff/prune_sweep_payloads.py` | Deletes the `source_records` that the author sweep stored for external co-authors before December 24, 2026: payloads without the institution's ROR, without a confirmed author, without a DOI in `works`, and with fewer than 100 authors (OpenAlex cuts longer lists). Dry run by default, `--apply` deletes. Rebuild with `jobs/build_openalex_works.py` afterwards |
| `jobs/oneoff/ingest_emerald_contract.py <contract.xlsx>` | Repair while JCT serves the wrong UKB sheet upstream: rebuilds the Emerald deal journal list from the signed contract's title list (pass the xlsx path as the argument) |
| `jobs/funder_link_matrix.py` | Prints the funder-to-institution link matrix (report) |
| `jobs/enrich_usage_geo.py` | Backfills `usage_events.country` from the local DB-IP Country Lite database (downloads the monthly file into `landing/dbip/` on first use; requires `JB_ENABLE_USAGE_IP_TRACKING=true` to store IPs). Country data by DB-IP.com, CC BY 4.0 (https://db-ip.com) |
| `jobs/backfill_parts.py` | Also safe standalone: re-runs until no works lack a part-of check |
| `jobs/export_dumps.py` | CC BY-SA 4.0 Parquet dumps of the public canonical tables (journals, works, deals, discrepancy stats/records) plus `manifest.json`, `deletions.json` (keys removed since the previous dump), a CC-BY-SA-4.0 `LICENSE`, and a KBART title list (NISO RP-9-2026) into `<landing_dir>/dumps/<YYYY-MM-DD>/`. Read-only on the DB. The discrepancy records are the rows the public discrepancy page lists: only those the last `verify_discrepancies` run confirmed. `scripts/zenodo_dump.sh` runs it monthly before the Zenodo upload. Local run: `cd backend && JB_DATABASE_URL=... uv run python jobs/export_dumps.py [--out DIR] [--date YYYY-MM-DD]`. The latest dump folder serves read-only at `/dumps/` (noindex headers; the frontend proxies the path to the backend) |
| `jobs/publish_dumps_zenodo.py` | Publishes one dated dump directory (default the latest) as the next version of a single Zenodo record, so the concept DOI always points at the latest month. CC BY-SA 4.0 (the DOAJ journal metadata licence requires ShareAlike; the SCImago columns are left out because SCImago allows only non-commercial use), creator Samuel Mok (University of Twente, ORCID 0000-0003-0975-5189). Uses `JB_ZENODO_CLIENT_ID` and `JB_ZENODO_CLIENT_SECRET`; keeps the record id and each version's DOI in `<landing_dir>/dumps/zenodo.json`, so a rerun after success does nothing. `--draft` uploads without publishing, for a check by hand on zenodo.org; publish or delete that draft before the next run. A published version can never be deleted |
| `jobs/check_homepages.py` | Checks every journal homepage that sources disagree on (the homepage values of the last fusion's homepage disagreements) and stores the result in `homepage_checks`: the HTTP status after redirects, the URL the redirects ended on, or a connection failure. A homepage that does not load (404, 410, or no answer) or that redirects to another site ranks after the working ones in the next venue fusion, so the kept homepage is a working one, and the public discrepancy page says which link is broken. Bot blocks (403, 429) and timeouts count as unknown. Rechecks after 30 days; a failed connection is retried once in the same run, and a run where most checks fail to connect stops without writing. Journals whose link state changed are queued for the next fusion pass. Runs before `venue-fusion` in the source wave. Local run: `cd backend && uv run python jobs/check_homepages.py [--limit N] [--ttl-days D]` |
| `jobs/verify_discrepancies.py` | Re-derives every listed venue disagreement from the stored `source_records` payloads and re-runs the dissent through bibliocanon's comparator, then writes `<landing_dir>/verification/discrepancies_verification.json` (the per-row outcome the public `/public/discrepancies` endpoint serves) and `discrepancies_report.csv` (counts per field, source, level). Read-only on the DB; `--dry-run` writes only the CSV report and leaves the serving artifact alone — use it for report-only checks. Rerun after each venue fusion so the public page tracks the listing |
| `jobs/harvest_portal_persons.py` | research.utwente.nl portal persons + the ORCID disambiguation file |
| `prune_source_records.py` | Deletes superseded `source_records` payload versions. Dry run by default, `--apply` deletes. See [source_records retention](#source-records-retention) |
| `strip_source_records.py` | Removes the payload keys that the ingest projection no longer stores from rows written before it existed. Dry run by default, `--apply` rewrites. See [source_records retention](#source-records-retention) |

#### Adding a Scimago year

scimagojr.com answers scripts with a bot challenge, so the yearly export is a
manual download. `jobs/ingest_scimagojr.py` reads the landed copies
(`backend/landing/scimagojr/export_<year>.csv`) and `backend/data/scimagojr/`
holds the tracked first-boot seeds only.

1. Open https://www.scimagojr.com/journalrank.php in a normal browser.
2. Pick the year in the selector at the top of the page. The direct link
   skips the selector: `https://www.scimagojr.com/journalrank.php?year=2025&out=xls`.
3. Click "Download journal list in this page". The browser saves a text file.
   The address says `out=xls`, but the file is not an Excel file.
4. Rename the file to `export_<year>.csv`, with the year you picked in step 2.
5. Check the file before you go on. The first line starts with
   `Rank;Sourceid;Title;Type;Issn;`. It contains the column
   `Total Docs. (<year>)` with the year of the file name. It is about 11 MB
   and about 32,000 lines. The loader rejects a file whose header has no
   `Total Docs. (<year>)` column for the year in its name.
6. Put the file in one or both of two places.
   - To load it on this host now, copy it to
     `/home/dockeruser/journal-browser/backend/landing/scimagojr/export_<year>.csv`
     and make it readable by every user (`chmod 644`). The next weekly source
     wave loads it, or you run `cd backend && uv run python jobs/ingest_scimagojr.py`
     by hand.
   - To ship it with the repository, compress it and commit the result as
     `backend/data/scimagojr/export_<year>.csv.gz`
     (`gzip -9 -k export_<year>.csv`). A fresh install then starts with the
     new year.
7. Check the result. This query shows the new year with roughly 30,000 rows,
   and `harvest_runs` has a completed run with source `scimagojr`.

   ```
   docker exec journal-browser-db-1 psql -U journal -d journalbrowser -Atc \
     "select year, count(*) from scimagojr_metrics group by 1 order by 1"
   ```

Required format: plain text, semicolon-separated, fields quoted with `"`,
stored as 8-bit text that the loader reads as latin-1. Do not re-save the
file from Excel or a text editor, which changes the separators or the
encoding. These columns are required: `Rank`, `Sourceid`, `Title`, `Issn`,
`SJR`, `SJR Best Quartile`, `H index`. Numbers use decimal commas, one cell
can hold several ISSNs, and `-` in the quartile column means no quartile;
the loader handles all three. A run whose per-year row counts fall more than
30 percent below the last full run fails the drop guard; rerun it with
`--allow-drop` to accept.

Licence: the exports in `backend/data/scimagojr/` are shared under
[CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/), not under the
Apache-2.0 licence of the code. SCImago allows non-commercial use of its data
when it is cited ([SCImago help page](https://www.scimagojr.com/help.php)). See
`backend/data/scimagojr/README.md`. A commercial operator must leave these files
out.

### The deal register

Deals come from openaccess.nl (the canonical NL narrative) reconciled with
the JCT/ESAC dump. Rules:

- An ESAC sheet links to your institution through the consortium affiliation
  or an enumerated participant list; name variants ("University of Groningen"
  vs "Groningen University") are matched.
- Deals that exist only on openaccess.nl (ACM, ACS, AUP, IOS Press, ...) are
  derived: participation is parsed from the page's conditions text, coverage
  is the publisher's journal corpus. A page whose list omits your institution
  leaves the deal unlinked. That is correct
  behavior, not a bug (live case: Twente is not in the LWW 2024-2026
  agreement; Groningen is).
- An agreement your institution signed itself, outside the national deals,
  comes from the OA Forward registry (`ingest_oaforward`). The job keeps the
  rows whose licensee is a name of an active institution: its name, its short
  name, or a name on its ROR record. The registry has no journal list, so a
  current agreement covers no journals and stays flagged for curation until
  an admin adds its list in the deal editor. Expired agreements land as
  `archive`. `reconcile` never merges these rows into a national deal. A newly
  onboarded institution gets its agreements on the next weekly source wave.
- `reconcile` merges duplicate sources for one agreement (ESAC code aliases
  map to the openaccess.nl publisher name) and refreshes the search-side
  deal-coverage flags, so rerunning it after any register fix is safe and
  self-contained. Publisher-pattern coverage re-derives on every run (the
  insert is idempotent), so journals a publisher adds later join the deal;
  a deal with hand-curated coverage rows (`source` `manual` or `jct`)
  keeps its frozen list, and `ManualOverride` rows still win over any
  re-harvest. Duplicate narrative rows (a scrape that resolved to a
  differently named publisher row than the canonical agreement, live case
  2026-11-20) fold back into the canonical row. The keeper keeps its period,
  esac identity, and JCT journal list, and adopts the fork's page URL when
  it differed.
- **openaccess.nl is the primary source.** It owns which deals exist for
  your institutions and each deal's publisher, period, status, conditions,
  caps and links. JCT is secondary: it adds what only it has, the ESAC id,
  the journal list and the participants. The JCT ingest never writes its
  placeholder publisher, its status or its End Date onto a deal row that
  has an openaccess.nl page. `restore_openaccess_nl_facts` (the first
  step of `reconcile`) puts those facts back on rows an older ingest
  overwrote: the deal moves to the openaccess.nl publisher row of its ESAC
  code family, and a plain `YYYY-YYYY` duration sets the start and end
  year. A duration with an owner annotation and any field with a
  `ManualOverride` row stay as they are.
- **A JCT journal list is stored only when it is the deal's own.** The JCT
  index can link an agreement to the sheet of another publisher (live
  2026-11: `eme2025ukb`, the Emerald deal, pointed at the Elsevier UKB
  sheet, so 2,572 Elsevier titles counted as Emerald coverage). Before it
  stores a sheet, the ingest resolves the sheet's ISSNs against the
  journal universe and takes the publisher of the majority (at least 50
  journals, half or more of the resolved ones). That publisher must be
  the deal's own family by name (company words such as "BV" or
  "Publishing" are ignored), or the publisher of another stored sheet of
  the same family. When another family's sheets own that publisher, the
  sheet is withheld:
  - no journal rows are stored, and rows an earlier JCT ingest stored
    from it are removed; admin exclusions (`excluded`) and lists from
    other sources (`manual`, `publisher-pattern`) stay;
  - `jct_data_url` stays empty and the sheet's provenance entry carries
    the reason under `sheet_rejected`;
  - the deal is flagged `needs_curation` with a reason that starts with
    `JCT journal list rejected`;
  - the participants are stored anyway: the ESAC id and the consortium
    are the agreement's own, and the openaccess.nl page links it.

  `check_journal_list_publishers` runs in every `reconcile` over the whole
  register and flags, never drops, a deal whose journal list is mostly
  another publisher's (reason starts with `Journal list is mostly another
  publisher's`). A flag with a `sheet_rejected` marker behind it stays
  until the marker is gone, even when the deal carries a correct list from
  another source. A dismissal of one of these two reasons in the admin panel
  holds until the cause is gone; the openaccess.nl scrape leaves such a
  dismissal alone.
- `ManualOverride` rows keep hand fixes winning over re-harvests. The
  curation report (`landing/reports/curation_report.html`) lists everything
  that needs a human.

## Admin panel

Set `JB_ADMIN_PASSWORD` and restart the backend. `http://<host>/admin` then
shows the harvest run history with stats and deals flagged for curation,
edits the settings (`backend/state/settings.yaml`, reloaded live without a restart;
YAML values override `.env`), and edits per-institution configuration rows
(institution fields, sources, data windows; secrets stay masked). Runs carry
an institution column; shared/global steps are labeled "shared", and a
dropdown filters the list to one institution. Login exchanges the password
for a 12-hour signed token; changing the password in the panel invalidates
old tokens immediately.

## Public API

Anyone can read the data routes at `/api/v1/institutions` and
`/api/v1/{code}/...` without a key. The reference lives at
`/api/v1/api-docs` (Swagger UI), and its schema at `/api/v1/openapi.json`.
On the live site it is at
https://journalbrowser.samuelmok.cc/api/v1/api-docs. The site does not link
to it. The public schema leaves out the admin, feedback, usage, health and
in-app docs routes. The repo-root `openapi.json` is the full schema that the
frontend types come from.

`backend/src/journal_browser/ratelimit.py` limits each client IP per
60-second window with the three `JB_RATE_LIMIT_*` settings above. An
over-limit request gets `429` with `Retry-After`. Request bodies over 2 MB get
`413`. The client IP comes from `CF-Connecting-IP` only when
`JB_TRUST_CF_HEADER=true` (Cloudflare deployments). Otherwise it reads the
rightmost non-private `X-Forwarded-For` hop, or falls back to the TCP peer.
Requests from a private address without forwarding headers are internal
(Next.js server fetches, healthchecks) and skip the limits. The counters
live in the single uvicorn process, so a backend restart resets them.

Every admin route except `POST /api/v1/admin/login` requires the bearer
token. The admin router enforces the token for all of its sub-routers, so a
new admin endpoint is protected even without its own `AdminDep`. Failed
logins lock out a client IP after 5 attempts in 15 minutes, and all clients
after 50.

## Adding a second institution

One deployment serves any number of universities at `/{code}/...` paths
(for example `/ut` and `/rug`). The journal universe, deal register,
OpenAPC, Scimago, and embeddings are shared; each institution only adds
its own works corpus, stats, and participation. Onboarding is one SQL
statement plus one harvest run, with no second stack and no extra ports:

```sql
-- Precondition: the first boot has completed. The `institutions` table
-- lists every openaccess.nl participant (inactive, no code) only after
-- the deal ingests have run, so the row to claim does not exist on a
-- fresh database.
-- Match on the ROR id, not the name: display names differ between
-- openaccess.nl and OpenAlex ("Rijksuniversiteit Groningen" vs
-- "University of Groningen"), and the ROR is the stable identifier.
UPDATE institutions SET
  code = 'rug', short_name = 'RUG', active = true,
  pure_oai_base_url = 'https://pure.rug.nl/ws/oai',
  openaire_org_id = 'openorgs____::81371ea94b1a09d3243e73d6ec3527ec',
  data_window_start = 2025, data_window_end = 2025,
  library_url = 'https://www.rug.nl/library',
  support_email = 'openaccess@rug.nl'
WHERE ror = 'https://ror.org/012p63287';

-- Fallback when the row is absent (institution not on openaccess.nl, or
-- the deal ingests have not run yet): insert it.
INSERT INTO institutions
  (name, ror, code, short_name, active, pure_oai_base_url, openaire_org_id,
   data_window_start, data_window_end, library_url, support_email)
SELECT 'University of Groningen', 'https://ror.org/012p63287', 'rug', 'RUG',
       true, 'https://pure.rug.nl/ws/oai',
       'openorgs____::81371ea94b1a09d3243e73d6ec3527ec',
       2025, 2025, 'https://www.rug.nl/library', 'openaccess@rug.nl'
WHERE NOT EXISTS (
  SELECT 1 FROM institutions WHERE ror = 'https://ror.org/012p63287'
);
```

```bash
# Re-runs every per-institution step of the bootstrap plan for one code; the
# global layer is already in place.
docker compose run --rm bootstrap sh -c "uv run --no-dev python jobs/bootstrap.py --institution rug"
```

The landing page (`/`) lists every active institution and redirects to it
when only one exists. `JB_*` env vars still configure the default
institution; every other institution reads its config from its row.

Institution-row config (`openaire_org_id`, `data_window_start`, ...) is
seeded from the env the first time the bootstrap runs and no row with that
ROR exists yet (`ensure_home_institution` in `harvest/common.py`); an
existing row never picks up later env changes. If a step skips with
"has no openaire_org_id" (the OpenAIRE job finishes in seconds), set the
column on the row; the env var will not propagate on its own:

```sql
UPDATE institutions SET openaire_org_id = 'openorgs____::...'
WHERE code = 'ut' AND openaire_org_id IS NULL;
```

## Daily refresh wave

Harvested data goes stale, and rerunning the pipeline one job at a time is
easy to get wrong. `backend/scripts/refresh_wave.sh` runs the repeating set
of harvest and derivation jobs as one dependency graph: a stage starts once
the stages whose output it reads have finished, and independent stages run
side by side (see [How the waves run stages](#how-the-waves-run-stages)).
Every job in it is idempotent, so rerunning the whole wave or any stage is
safe. The `scheduler` service runs it nightly (see "Nightly scheduler"
below); run it by hand right after the daily OpenAlex credit reset
(00:00 UTC):

```bash
cd backend
bash scripts/refresh_wave.sh
```

The script prints the remaining daily credit budget before the first stage,
because the credit-priced stages must run while that budget is fresh. OpenAlex
bills per request against the free key's $1/day budget, resetting at 00:00 UTC.
Measured 2026-11-20 against the live key: singleton GETs (`/works/{id}`) bill
$0, a list or filter page bills $0.0001, a search bills $0.001. Only list and
search stages draw the budget. Each credit-priced OpenAlex stage checks
`openalex_budget_ok()` before each chunk and stops cleanly, with a stats note,
once the remaining budget falls below `JB_OPENALEX_RESERVE_USD` (default
0.25). Singleton-only stages such as `enrich_works` run ungated because every
request there bills $0. The bibliofabric client's own limiter paces every
OpenAlex client, at 10 requests per second by default.
`JB_OPENALEX_MIN_INTERVAL_S` maps onto it as `1 / interval` requests per
second (for example 0.08 means 12.5 requests per second), and an explicit
`OPENALEX_MAX_REQUESTS_PER_SECOND` wins over the mapping. On
2026-11-07 a manually ordered wave spent about seven hours of the fresh
budget on the then credit-priced oa colors step. The funder harvest after it
crashed five seconds in, and the wave's exit gate stopped the remaining
stages. The wave applies both lessons. Credit-priced stages run at the top,
while the budget is fresh. A failing stage no longer stops the wave. The
stages that need its output are skipped, every other stage still runs, and
the wave exits with code 1 (details follow the stage list).

The first stage, `resume_paused`, continues the first-boot steps a spent
OpenAlex budget paused (see "First boot") and does nothing when none are
paused. The other stages follow, grouped by what they read; `refresh_stages`
in `backend/jobs/wave_dag.py` holds the exact dependencies:

1. `build_openalex_works` and `backfill_parts`. The store rebuild derives
   from the `works_stats` payloads that the weekly source wave's
   `stats:<code>` stage stores, so citation counts can lag up to a week.
   `backfill_parts` (`--limit 36000`) follows it in the same slot: $0
   single-entity GETs in 500-parent chunks with a harvest run record
   that fill the part-of chips for OpenAlex Graph v12 payloads, resumable
   and idempotent (while `build_openalex_works` stamps `"parent_works": []`
   rows as already checked).
2. `backfill_pure_authors`, then `harvest_author_orcid`, then author
   resolution: `resolve_author_ids` + `ingest_authors`. The resolver reads
   `openalex_work_authors` and `work_pure_authors`, which the store
   rebuild and the pure-authors backfill rewrite. Running resolution
   after them follows the bootstrap DAG instead of lagging one wave.
   The resolver reads its stores in DOI slices and holds about 0.7 GB on
   the University of Twente's 156k works, inside the scheduler's 3 GB
   limit. Loading the same stores whole took 2.4 GB, and the scheduler
   killed the job before it resolved anyone.
   The nightly wave runs `resolve_author_ids` with `--no-sweeps`, so it
   resolves against stored data and makes no credit-priced call. Its
   per-author works sweep runs in the weekly source wave instead (see
   "Weekly source wave"). `ingest_authors` is a local projection right after
   identity resolution. It publishes confirmed author identities to the
   served roster and makes no API calls. `harvest_oa_colors` closes this
   block with a local read of `works.oa_status`, which the store rebuild
   re-synced in stage 1.
3. `harvest_cited_works` runs outside the nightly and weekly waves.
   `bootstrap --phase enrich` runs a 50,000-work seed only when
   `JB_ENABLE_CITED_WORKS=true`, and full historical backfills run by hand.
   The job runs six steps (`seed`, `references`, `jats-refs`, `cited`,
   `publishers`, `project`). It seeds the citing works confirmed since the
   last run, fetches reference lists and cited works past their TTL, reads
   the reference list of the article's own full text for works OpenAlex
   holds no references for, caches new publisher ids, and rebuilds
   `cited_reference_facts`. Every OpenAlex request is a
   $0 singleton GET, and `--bulk` trades them for list requests of 100 ids
   at $0.0001 each. The first backfill fills about 1.2 million reference
   edges for the University of Twente's works from 2020 on and takes 10 to
   13 hours at the default `JB_CITED_WORKS_RPS` of 20 requests per second
   (details in
   [docs/data-pipeline/cited-works.md](docs/data-pipeline/cited-works.md)).
   From `backend/`, run
   `uv run python jobs/harvest_cited_works.py --no-limit`. On a compose
   deployment, run
   `docker compose run --rm bootstrap uv run --no-dev python jobs/harvest_cited_works.py --no-limit`.
   Resume a stopped backfill by rerunning the command. Finished work stays
   done, and SIGINT or SIGTERM stops the job after the current batch of
   500. A run holds a Postgres advisory lock for the whole run, so two
   runs cannot overlap.

   The `jats-refs` step covers the citing works whose OpenAlex record
   lists no references and whose DOI has a PMCID with `in_epmc` in
   `work_fulltext_links` (the `work-fulltext` stage fills that table). For
   each it reads `client.articles.full_text(pmcid)` through bibliofabric
   at Europe PMC's courtesy pace of 3 requests per second, resolves the
   reference DOIs with OpenAlex list requests of 100 DOIs at $0.0001 each,
   adds the edges to `work_references` with `refs_source = 'jats'`, and
   queues the
   cited ids as pending. Each asked row ends in one of three states:
   `jats_refs_count` holds the entries of the article's own list (0 when
   the document has a body and lists none), `jats_refs_reason` says why no
   list could be read (`no_full_text`, `withheld`, `no_body`,
   `bad_document`), or both stay NULL, which means that the row was not
   asked, because it has no PMCID or the step has not reached it. A row
   is asked
   once; to ask again, set `jats_refs_reason` and `jats_refs_count` back
   to NULL for the rows you want. A Europe PMC 429 stops the step and
   leaves the rows not reached due for the next run. Run the step alone
   with `uv run python jobs/harvest_cited_works.py --step jats-refs`, then
   `--step cited` to fetch the metadata of the queued works and
   `--project-only` to rebuild the facts table. On 2026-12-29 the live
   database held 44 due rows (43 distinct PMCIDs) out of 52,489 citing
   rows. The step reads one document at a time, and Europe PMC answered
   one full-text request in 27 seconds that day, so count on about 20
   minutes for 43 documents.
4. The funder backfills. `harvest_work_funders` fetches works by DOI as
   $0 single-entity GETs and commits per chunk, so an interrupted run
   resumes as a rerun. It only re-fetches a work whose last funders fetch
   is older than 30 days (`--ttl-days` / `JB_WORK_FUNDERS_TTL_DAYS`).
   The job stamps `works.funders_checked_at` for every fetched work, works
   without awards included, so both leave the nightly sweep until the TTL
   passes. `harvest_funder_awards` then matches the
   distinct award numbers in `work_funders` against the OpenAlex awards
   endpoint. Pairs the table has never checked go out as one list request
   per 100 award numbers of a funder (budget-gated). Pairs with a stored
   OpenAlex award id refresh through $0 singleton GETs, and pairs OpenAlex
   does not answer stay checked off for 90 days. The rows behind
   `funder_awards` carry each grant's title, amount, currency, period, and
   lead investigator for the funder pages. `harvest_openalex_funders`
   fetches full
   funder payloads only for ids the table lacks. `harvest_openaire_funders`
   pulls the curated funder canon from the OpenAIRE graph.
   OpenAlex funder ids are stored bare (`F4320321800`, never with the
   `https://openalex.org/` prefix). `refresh_funder_links` writes bare
   ids, and migration `0006_bare_openalex_funder_ids` renamed the rows
   that kept the prefix. It links each Jisc funder record to the OpenAlex
   funders that share its ROR or its Funder Registry id. Jisc keeps one
   record per funding programme for some funders, all with the same ROR
   (the European Research Council has FP7, Horizon 2020, and Horizon Europe
   records). A record for one programme gets only the OpenAlex funder of
   that programme, and the record for the funder as a whole keeps them
   all. When OpenAlex has no funder for a programme (it has none for
   Horizon Europe), the programme record keeps only the links of its own
   Funder Registry id.
5. The collaboration partners. `derive_work_partners` rebuilds
   `work_partners` from the stored OpenAlex and OpenAIRE work payloads
   (OpenAlex first, OpenAIRE for works OpenAlex links to no partner).
   `derive_funder_aliases` resolves OpenAIRE funder names to OpenAlex
   funders, so the Partners page shows each funder once. Both make no API
   calls. `harvest_ror` then fetches the ROR records of new partners and
   refreshes records older than 30 days (`--ttl-days`), paced at 5
   requests per second, under ROR's limit of 2000 requests per 5 minutes.
   The same stage first bulk-refreshes every partner from ROR's monthly
   data dump (`--dump-latest`). It reads the newest release from Zenodo,
   skips the 100 MB+ download when that release is already stored under
   `landing/ror/dump/`, and otherwise loads every partner the dump holds
   before the API pass asks only about the partners the dump lacks. A
   local dump file works the same way for a first fill:
   `jobs/harvest_ror.py --dump /app/state/ror/<file>.zip`. Later nightly
   runs fetch the new and stale ones.
   `derive_work_partners` advances a partner's `updated_at` only when the
   stub gives the row a value it lacked, so the 30-day clock counts from
   the last real change and not from last night's derive.
   `harvest_scholix` follows in the same nightly wave as a resumable
   backlog. It asks Scholexplorer for the datasets and software linked to
   each institutional work DOI (bare DOIs only; resolver URLs and `doi:`
   prefixes return 0 links), writes `research_outputs` rows with source
   `scholix` and the `work_research_links` edges, and stamps
   `works.scholix_checked_at` in batches of 25. Each run asks at most
   `JB_SCHOLIX_LIMIT` works per institution (default 1500, two requests each),
   never-checked works first and then the oldest check. The host allows about
   one request per second, so a run takes up to about 50 minutes per
   institution and the first pass over a large corpus takes many nights. A
   work is asked again once its check is older than `JB_SCHOLIX_TTL_DAYS`
   (default 365), because datasets are often deposited long after the paper.
   A new check adds links and never removes one.
   `harvest_openaire_links` follows as a second backlog: one OpenAIRE Graph
   request per confirmed DOI'd work, at most 2,000 works per institution a
   night, never-fetched works first and then the oldest stamp, refreshed
   after 90 days. A run lock makes it skip while a backfill
   (`harvest_openaire_links.py --limit 0`, about 14 hours for 90,000 works at
   OpenAIRE's 7,200 requests an hour) is running, and the run fails when
   more fetches error than succeed.
   Two per-DOI signal sweeps follow the partner stage: `harvest_work_citations`
   fills the citation counts OpenAlex misses (OpenCitations, 3 requests per second,
   an unknown DOI stores a zero and rests for 30 days), and `harvest_work_retractions`
   confirms OpenAlex's retracted flags against Crossref, one polite-pool request per
   flagged DOI, and records the retraction notice DOI.
6. `harvest_publishers`. It resolves journal host organizations in
   credit-priced 50-id pipe-filter batches ($0.0001 per page), gated by
   the budget reserve. Results cache in
   `openalex_publishers`, so only a fresh install pays for the full
   ~16k-host sweep once. Right after it, `harvest_publisher_ror` links the
   publishers that still lack a ROR id. It confirms matches from the
   registry ids on the cached OpenAlex records (free) and asks the ROR API
   (free, no key) only about those, so a finished database makes no calls.
   Right after that, `harvest_journal_host_types` types the journals
   neither Jisc nor a publisher row can label (mostly book series and
   proceedings): it reads `host_organization` from the stored journal
   payloads, resolves the host through OpenAlex, ROR and one batched
   Wikidata query, and stamps the three `journals.host_*` columns the
   bibliodiversity publisher type falls back to. It asks only about
   works-referenced journals still missing a usable type, so a finished
   database makes no calls.
7. `embed_journals` last. It re-embeds journals from the stats-built text,
   and on CPU it is the slow step of the wave, at about 45 minutes for a
   full run. It reads the journal rows in keyset-paginated chunks and
   bounds each model call to 256 times 32 tokens squared (attention cells),
   splitting any call that would pass that budget, because ONNX Runtime
   keeps the memory arena of its largest call for the life of the process.
   The one-shot run held every journal row, text and vector at once, 2.6 GB
   for 40k journals, and the scheduler killed it at 2 GB. One unbounded
   call of 256 texts of 194 tokens took 1.8 GB on its own. The bounded run
   peaks under 1 GB and produces the same vectors.

A feature that needs a long backfill ships behind its feature flag. Deploy
the code with `enable_cited_works=false` (`JB_ENABLE_CITED_WORKS=false`),
run the full historical backfill first, and verify cold-cache page timings
before flipping `enable_cited_works=true` in production. Note that
`bootstrap --phase enrich` runs a 50,000-work `cited-works` seed only when
`JB_ENABLE_CITED_WORKS=true`.

A failed stage prints `== <stage>: FAILED` and `<wave>: <stage> failed`
(for example `refresh_wave: harvest_work_funders failed`) and does not stop the
wave. The stages that read its output are skipped, and with them every
stage that reads theirs (the log names each one). All other stages still
run, and the wave exits with code 1 after printing its failed stages and
the command that resumes it. Both waves work this way; see "Nightly
scheduler" for the alert. `--from STAGE` runs the named stage and every
stage listed after it in `wave_dag.py`, and treats the earlier ones as
done. Stage names match the `backend/jobs/` script names, and an unknown
name exits with code 2 and prints the valid list:

```bash
bash scripts/refresh_wave.sh --from harvest_openalex_funders
```

Each stage prints a stats summary as JSON when it finishes. The runner
prefixes every output line of a stage with `[<stage>]`, so the lines of
stages that run side by side stay apart. Most stages also record a run in
the `harvest_runs` table, which the admin panel's run history lists. The
wave keeps no log file of its own, so pipe the output through `tee` when
you want a record:

```bash
bash scripts/refresh_wave.sh 2>&1 | tee wave.log
```

`backfill_pure_authors`, `resolve_author_ids`, `ingest_authors` and
`build_openalex_works` cover every active institution.
`backfill_pure_authors` is incremental: it re-parses only the CERIF
records stored since its last completed run (`--full` re-parses all of
them).

## Weekly source wave

The nightly wave adds no works. It derives from stored data and $0
OpenAlex singletons.
The sources that create works and coverage (Pure, the deal
sources, the journals universe, OpenAPC, DOAJ, JISC) would otherwise run
at bootstrap only, so a filled database freezes in steady state.
`backend/scripts/source_wave.sh` refreshes them once a week, per active
institution, as a dependency graph like the nightly wave. It also runs the
per-author works sweep that the nightly wave no longer runs:

```bash
cd backend
bash scripts/source_wave.sh
```

Every job is idempotent, so rerunning the wave or any stage is safe. A
failing stage does not stop the wave (the nightly wave's rule, above), and
`--from STAGE` runs that stage and every stage listed after it. STAGE is a
stage name (`deals-reconcile`, `openapc`, `pure:rug`, `stats:rug`) or a job
script name with or without `.py` (`reconcile`, `harvest_doaj.py`); the
script prints the full list when the name is unknown. The stages, in list
order (`source_stages` in `backend/jobs/wave_dag.py` holds the exact
dependencies):

1. Global deal and reference sources run first, each after the stages it
   reads. The wave opens with `fetch_ecb_rates`, one download of the ECB
   daily history zip that `currency.py` converts APC prices with (without
   a landed copy it falls back to the bundled wheel table, which ends at
   its 2026-10-30 release), so the price-converting stages that follow
   always run on the freshest rates. Then the wave runs
   `scrape_openaccess_nl`, `ingest_jct`,
   `ingest_oaforward`, and `harvest_journals --refresh-stale` (the default
   credit-free route, which combines the deal seed, $0 singleton GETs for
   cited journals missing from the table, and a 40,000-journal
   stale-payload slice). Next come `ingest_scimagojr` (matching every
   journal against the tracked Scopus exports), `reconcile`
   (re-deriving publisher-pattern coverage), `backfill_issn_l`, and
   `deals-issn-portal`. The block finishes with `ingest_openapc`,
   `harvest_doaj`, `venue-fusion` (the bibliocanon restamp of the fused
   OA-model columns), `wikidata-journals` (filling only NULL homepages and
   languages), `crossref-journals`, `ltwa-abbrevs`, `harvest_jisc`,
   `normalize_jisc`, and `work-fulltext` (the Europe PMC free-copy sweep,
   limited to 10,000 DOIs per run).
2. Per-institution stages run in dependency order. The repository and
   enrichment block runs `harvest_pure --full-sweep` (the whole data window),
   `harvest_pure --cerif`, `harvest_pure_entities`, `apply_org_edges`, `enrich_works`,
   `harvest_enrich_datacite`, `harvest_preprints` (arXiv title gate plus
   bioRxiv and medRxiv, serialised per `arxiv` group and bounded by
   `data_window_start` with `--limit 1000`), and `harvest_research_outputs`. The OpenAIRE block
   runs `harvest_openaire`, `derive_openaire_facts`, `harvest_openaire_enrich`,
   and `harvest_openaire_persons`. `author-sweep` (`resolve_author_ids
   --sweep-budget 14000`) runs after the CERIF author lists, the org edges,
   the OpenAIRE works it reads, and every institution's `stats` stage (step 3). It sweeps up to 14,000 OpenAlex
   profiles per run, only of authors with a confirmed affiliation (`authors.confirmed`): authors never swept first, then the
   least recently swept. Each 50-author batch records its author ids in
   its run, so a stopped sweep resumes with the authors it did not reach.
3. `backfill_flags` once (works_2020_plus / last_active_year recompute over
   the fresh corpus), then `harvest_stats --institution` per institution
   (needs that institution's enrichment, OpenAIRE and facts stages and
   `flags`). It runs before that institution's author sweep: both spend
   the same daily OpenAlex credits, the sweep spends them down to the
   reserve, and a stopped sweep resumes next week where a skipped stats
   listing would leave citation counts unchanged for another week.
4. `landing-audit` (`audit_landing.py`) rehashes every landed file against
   its `raw_files` row and lists the bad ones in the wave log; the stage
   never fails the wave (see "Landing store audit").
5. `prune-source-records` (`prune_source_records.py --apply`) deletes the
   stored source-record versions that no table points at any more, so
   `source_records` does not grow back (see "source_records retention").

The wave runs free routes by design. The Pure sweep reads the institution's
OAI endpoint, the deal sources are two scrapes plus local ingests, DOAJ and
OpenAPC are CSV downloads, and JISC skips cleanly without
`JB_JISC_API_KEY`. Two OpenAlex consumers cost credits: `harvest_stats`
and the per-author works sweep. Both gate on `openalex_budget_ok()` and
stop below the budget reserve. `harvest_journals`, the enrichment and the
OpenAIRE match use $0 single-entity GETs.

The `scheduler` service runs the wave Sunday 22:00 UTC (override with
`JB_SOURCE_WAVE_CRON`). The author sweep runs the wave past the Monday
01:30 nightly wave, so the nightly wave waits for it. Each wave queues
behind a wave that still runs, for up to `JB_WAVE_WAIT_SECONDS` (default
12 hours), then alerts and starts anyway. A rerun of the wave is harmless
any day.

For a sense of scale: on the trial instance (Twente only, data window
2025 to 2025, 16 CPUs) the stages from `deals-issn-l` to the end took
3 h 20 min on 2026-12-02, one stage at a time. Half of that was
`wikidata-journals` (101 minutes), the Pure stages took 40 minutes and
`openaire:ut` 14 minutes. On live the author sweep alone takes about
eight hours, and it is the longest chain of the graph.

### How the waves run stages

`backend/jobs/wave_dag.py` runs both waves. Each stage names the stages
whose output it reads, in one of two ways:

- `needs`: when a needed stage fails or is skipped, this stage is skipped too.
- `after`: ordering only. The stage still runs when that stage failed, and
  then reads the data of the previous run, as the serial waves did.

Groups cap how many stages share a resource at once. Two stages share the
OpenAlex key (`openalex`, 30 requests per second for the key; each process
paces itself at 10). One stage at a time loads the corpus into memory
(`heavy`), because the scheduler container has 3 GB. One stage at a time
talks to each Pure OAI endpoint (`pure-oai:<code>`), to Crossref
(`crossref`), and to OpenAIRE (`openaire`). `JB_WAVE_CONCURRENCY` caps
the total (default 3). Among the stages that are ready, the one with the
longest chain of dependents starts first, using the per-stage minutes in
`wave_dag.py` (14-day averages from `harvest_runs`).

Print a wave's graph, with each stage's longest remaining chain in
minutes, without running it:

```bash
cd backend
uv run python jobs/wave_dag.py source_wave --plan
```

On the 2026-12-13 averages the longest chain of the source wave takes
about 10.5 hours against 19 hours one stage at a time, and the nightly
wave about 45 minutes against 2.5 hours.

The resume command in a failure alert names the first listed stage that
had not finished when the alert went out, so it reruns every stage that
was still open then. The `resume with:` line at the end of the wave log
names the first listed stage that did not succeed.

### Data freshness

`GET /api/v1/{inst}/meta/freshness` reports, for one institution, when
each data source last refreshed successfully and whether that is still on
schedule. Three places show it:

- The About page (`/{inst}/about#data-freshness`) has one row per source:
  what it provides, the last successful refresh with its age, the schedule
  it is expected on, and a status (up to date, overdue, or refresh failed).
  From the `md` breakpoint up it is a table; on phones each source is a card.
- The footer of every institution page says "Data updated {date}". The
  date comes from the older of the two core sources, Pure and the OpenAlex
  publication counts, and the footer links to the table.
- The admin Operations card lists the failed and overdue sources first,
  then the full table for every active institution.

The rules are in `backend/src/journal_browser/services/freshness.py`, and
the two wave scripts point back to it:

- `SOURCES` lists each source with its schedule and the `harvest_runs` rows
  (source and entity type) or table column that record a refresh. When a
  stage moves between the waves, move its `SOURCES` entry with it.
- `EXPECTED` gives each schedule its interval and slack. A source is
  **overdue** when its last success is older than 1 day plus 12 hours
  (nightly) or 7 days plus 1 day (weekly). A job that is in neither wave
   runs by hand and is never overdue. One source overrides the default.
   ROR records a run every night and refetches only records older than 30
   days. Until the first run row exists, the newest
   `partner_institutions.updated_at` stands in for a success; the expected
   interval stays a week.
- A source is **failed** when the newest run of any of its parts failed.
  A run still marked `running` 24 hours after it started (`ORPHAN_AFTER`)
  counts as failed, because a killed process cannot close its row. Failed
  outranks overdue.
- A source with several parts is as old as its oldest part. It counts as
  loaded only once every part has succeeded.
- The nightly wave runs all hosted institutions inside `wave_dag.py`
  (`nightly_wave` / `source_wave`). Per-year summary snapshots for
  orgunits, authors, cited works, and collaborations are built by
  precomputing yearly counts in `cache_store` and slicing the active
  header year range without scanning raw tables on read.
- `public=False` keeps a source out of the public table. The admin card
  still lists it. It covers the Jisc Open Policy Finder landing, which
  only feeds the policies step that the table shows.

## Nightly scheduler

The `scheduler` service runs the same backend image as the API, with
supercronic (v0.2.51, checksum-verified in `backend/Dockerfile`) executing
`backend/scripts/crontab`:

- `0 22 * * 0` runs `backend/scripts/source_wave.sh`, the weekly source
  wave (see above). It runs into Monday morning, and the nightly wave
  queues behind it instead of overlapping it.
- `30 1 * * *` runs `backend/scripts/refresh_wave.sh`, the daily refresh
  wave (see above). It starts just after the 00:00 UTC OpenAlex credit
  reset so the credit-priced stages run on a fresh budget; they stop at
  the reserve, so nothing breaks when the wave runs at another time.
- `0 4 * * *` runs `backend/scripts/backup.sh`, the nightly database
  backup (see below). It waits for a running wave before it dumps.
- `0 5 3 * *` runs `backend/scripts/jct_prefill.sh`, the monthly JCT
  `/calculate` prefill.
- `0 6 10 * *` runs `backend/scripts/zenodo_dump.sh`, the monthly CC BY-SA 4.0 dump.
  It waits for a running wave, re-checks the discrepancy list
  (`jobs/verify_discrepancies.py`), writes the dump (`jobs/export_dumps.py`),
  and publishes it as the next version of the Zenodo record
  (`jobs/publish_dumps_zenodo.py`). Without `JB_ZENODO_CLIENT_ID` it writes
  the dump and skips the upload.

All schedules are UTC and overridable from `.env` (`JB_SOURCE_WAVE_CRON`,
`JB_REFRESH_WAVE_CRON`, `JB_BACKUP_CRON`, `JB_JCT_PREFILL_CRON`,
`JB_ZENODO_DUMP_CRON`); changing them needs a scheduler
restart (`docker compose up -d scheduler`). Job output lands in the
container log:

```bash
docker compose logs scheduler
```

Run a job by hand through the same service. The waves need bash, so pass it
as the entrypoint:

```bash
docker compose run --rm --entrypoint /bin/bash scheduler /app/scripts/refresh_wave.sh
docker compose run --rm --entrypoint /bin/bash scheduler /app/scripts/source_wave.sh --from enrich:ut
docker compose run --rm --entrypoint /bin/sh scheduler /app/scripts/backup.sh
```

The backend warms its caches itself. When the last harvest run of a wave has
bumped the data epoch and five minutes pass without another bump, the
backend requests the pages behind the default views (see
[Response caches](#response-caches)). The waves do not trigger it, so it
also runs after a wave in which a stage failed.

### Alerts and recovery

A wave must not die unnoticed. On 2026-11-22 a redeploy recreated the
scheduler in the middle of the source wave. The rest of the wave never ran
and nothing reported it. Three mechanisms in `backend/scripts/lib.sh` cover
that:

- **Failure alerts.** With `JB_ALERT_WEBHOOK_URL` set, a failing stage, a
  failing backup and a wave that could not start POST one JSON message,
  `{"text": "..."}`, to that URL. A Slack or Mattermost incoming webhook
  takes the body as is. The text names the host (`JB_ALERT_HOST`, else the
  container hostname), the job, the stage that failed and the command that
  resumes it. Without the URL the same line is only logged.
- **Dead waves.** A wave writes the stages it runs, the stages that
  failed, and its resume stage to `backend/landing/waves/<wave>.state`,
  and removes the file when it exits. A wave killed before that (SIGKILL,
  the OOM killer, a container recreate) leaves the file, and the next
  scheduler start or wave start reports it with the resume command, which
  starts from the first listed stage that had not succeeded. A wave that still runs holds
  `waves/<wave>.lock`; a second copy of the same wave refuses to start.
  The other wave and the compose `enrich` phase wait up to
  `JB_WAVE_WAIT_SECONDS` (default 12 hours) for that lock to go, then
  alert and start anyway, so a hung wave cannot block the schedule for good.
- **Heartbeat.** With per-job `JB_HEARTBEAT_REFRESH_URL`,
  `JB_HEARTBEAT_SOURCE_URL`, `JB_HEARTBEAT_BACKUP_URL`, or the fallback
  `JB_HEARTBEAT_URL` set, each wave and the backup send one GET after they
  finish successfully, as a healthchecks.io check expects. Nothing pings while the scheduler
  is down or a job never starts, so the check goes late there.

The scheduler start and the start of each wave also run
`jobs/reap_orphaned_runs.py`. Harvest runs that a killed process left
`running` become `failed`, with `{"error": "orphaned: process gone at
<timestamp>"}` in their stats. A run whose process still holds its lock
(`backend/landing/run-locks/<run id>.lock`) is left alone.

## Backups and restore

`backend/scripts/backup.sh` waits out the weekly source wave and the
compose `enrich` phase first. It then takes a shared lock (`flock -s`) on
`refresh_wave.lock` within `JB_BACKUP_LOCK_WAIT` (default 7200 seconds) so
overlapping waves finish before `pg_dump` starts. The source wave runs
past 04:00 UTC on Monday because it carries the author sweep, so without
that wait the Monday backup can dump on top of it.

Once the lock clears, `backup.sh` runs
`pg_dump --format=custom --compress=zstd:level=15,long` into
`./backups/journalbrowser-<UTC timestamp>.dump`. On December 23, 2026,
the archive of the 83 GB live database was 5.7 GB. The script runs
`pg_restore --list` as a sanity check and prunes older files to keep the
newest `JB_BACKUP_KEEP` (default 7) archives. The backend image installs
`postgresql-client-17` from the PGDG apt repo, so `pg_dump` and
`pg_restore` always match Postgres 17 and support zstd. The bootstrap
service hands the root-owned `./backups` bind mount to uid 1000 on first
start.

Hand-made data has its own nightly export, because a harvest can't rebuild it
and the full backup keeps few archives. At 01:15 UTC
`scripts/curation_export.sh` writes
`./backups/curation/curation-<UTC timestamp>.json.gz` and keeps the newest 30
files (20 MB each on December 23, 2026). A file holds the curated deals, the
overrides, the identity decisions, the doc edits, and the literature mapper
projects with their papers and decisions. The id of a mapper project gives
access to that project, so the files are readable by their owner only. To
restore one into a database that has its harvested data, run this command. It
adds missing rows and overwrites changed ones:

```bash
docker compose run --rm --entrypoint uv scheduler run --no-dev python \
    jobs/curation_bundle.py import --in /backups/curation/curation-<timestamp>.json.gz
```

Run a backup on demand:

```bash
docker compose run --rm --entrypoint /bin/sh scheduler /app/scripts/backup.sh
```

Why zstd. A 1.16 GB sample of the live `source_records` JSONB (63,099
rows), dumped into the test Postgres with the scheduler image's `pg_dump`
17.12, three runs per setting, gave:

| Compression | Archive | Share of the gzip archive | Dump | Decompress |
|---|---|---|---|---|
| none | 1,173 MB | 742% | 15.4 s | 0.3 s |
| gzip:6, the pg_dump default | 158 MB | 100% | 18.0 s | 2.65 s |
| zstd:3 | 130 MB | 82% | 15.2 s | 0.73 s |
| zstd:6 | 113 MB | 72% | 15.1 s | 0.64 s |
| zstd:9 | 104 MB | 66% | 15.4 s | 0.59 s |

The dump time barely moved across compression levels. Postgres produced the
JSONB text at about 75 MB/s, and `pg_dump` compressed while waiting for the
server, so only gzip:6 cost extra time (2.6 s per 1.16 GB). An ad-hoc
extrapolation from that 1.16 GB `source_records` sample estimated about
18 minutes and an archive near 6.5 GB. Actual nightly dumps of the full
~36 GB live database produce 3.5 to 4 GB archives and take about
2 h 10 min. Decompression is 4.5 times faster than gzip, though a real
restore spends most of its time rebuilding tables and indexes. Archives
written before the switch (gzip) still restore with the same commands.

Why level 15 with the long window. On 2026-12-23, `zstd` compressed a
300 MB sample of the same JSONB on one core:

| Compression | Archive | Time |
|---|---|---|
| level 9 | 20.9 MB | 3.5 s |
| level 9, long | 19.7 MB | 3.9 s |
| level 12, long | 18.9 MB | 6.3 s |
| level 15, long | 18.2 MB | 16.9 s |

On a 200 MB sample, level 19 took 96 s where level 15 took 15 s, and its
archive was 12% smaller.

The restore drill proves an archive reads back without touching the live
database. The scratch database lives on the running db service, and
`pg_restore` runs inside the db container over its local socket, so it
needs no password:

```bash
docker compose exec db createdb -U journal restore_check
docker compose exec -T db pg_restore -U journal -d restore_check --no-owner \
    --exit-on-error < backups/journalbrowser-<timestamp>.dump
docker compose exec db psql -U journal -d restore_check -c \
    "SELECT count(*) FROM journals;"
docker compose exec db dropdb -U journal restore_check
```

The drill above restores into the live database service, so it adds a
full copy (about 30 GB) to the live volume and loads production for the
whole restore. To keep the live database untouched, restore into a
throwaway container of the same image instead:

```bash
# The db image is named after the compose project (the checkout directory).
docker run -d --name jb-restore-drill --memory 2g \
    -e POSTGRES_USER=journal -e POSTGRES_PASSWORD=drill -e POSTGRES_DB=restore_check \
    -v "$PWD/backups/journalbrowser-<timestamp>.dump:/dump/db.dump:ro" "$(basename "$PWD")-db"
docker exec jb-restore-drill pg_restore -U journal -d restore_check --no-owner -j 2 /dump/db.dump
docker exec jb-restore-drill psql -U journal -d restore_check -c "SELECT count(*) FROM journals;"
docker rm -f jb-restore-drill
```

Last drill: 2026-11-25, archive `journalbrowser-20261125-040000.dump`
(6.2 GB, zstd). The restore took 53 minutes with a 2 GB memory cap and
two jobs, produced a 30 GB database at migration head, and matched live
row counts on journals, works, deals, deal_journals, source_records,
openalex_works, harvest_runs and authors. Most of the time goes to
copying `source_records`; pruning it (see [source_records retention](#source-records-retention))
shortens the restore accordingly.

A restore rebuilds the HNSW embeddings index, which needs shared memory in
the db container. On 2026-12-01, the first in-service drill (a fresh
Twente 2025 instance, 870 MB archive) failed with `No space left on device`
at `shm_size: 512mb`. At `1gb`, which compose sets now, it restored in
3.5 minutes with matching journal counts. Keep `shm_size` above
`maintenance_work_mem` plus the index graph.

Disaster recovery requires both the database dump and host-side config
files. First restore `.env` (`chmod 600 .env`),
`backend/state/settings.yaml` (`chmod 600 backend/state/settings.yaml`),
and any custom quarterly CSVs under `backend/landing/scimagojr/`. Next
bring up only `db` on a fresh `pgdata` volume and restore the newest dump
into the empty `journalbrowser` database before starting `backend` (the
schema is inside the custom-format archive, so no migrations are needed):

```bash
chmod 600 .env backend/state/settings.yaml
docker compose up -d db
docker compose exec -T db pg_restore -U journal -d journalbrowser --no-owner \
    --exit-on-error < backups/<newest archive>.dump
docker compose up -d
```

The dump stays on the same disk as the database unless you mount another
disk at `/backups` in `compose.override.yml` for the `bootstrap`,
`backend` and `scheduler` services. Copy `.env`,
`backend/state/settings.yaml`, `backend/landing/scimagojr/`, and the
database dumps off-host.

## Query statistics

The `db` service preloads `pg_stat_statements`. Compose starts Postgres
with `shared_preload_libraries=pg_stat_statements` and
`pg_stat_statements.track=top`, so only the statements clients send are
counted, not those inside functions. Migration `0007_pg_stat_statements`
creates the extension; it skips that step on a server that does not preload
the library (CI). On an instance that predates the setting, check that the
library is loaded, then create the extension by hand:

```sql
SHOW shared_preload_libraries;  -- must list pg_stat_statements
CREATE EXTENSION IF NOT EXISTS pg_stat_statements;
```

Postgres 17 keeps the counters across a clean restart of the db container
and loses them on a crash. The statements that used the most time, with the
first 100 characters of each:

```sql
SELECT calls,
       round(total_exec_time::numeric) AS total_ms,
       round(mean_exec_time::numeric, 1) AS mean_ms,
       rows,
       left(query, 100) AS query
FROM pg_stat_statements
ORDER BY total_exec_time DESC
LIMIT 20;
```

`queryid` identifies a statement across readings, so compare two readings
around a change. To start over, `SELECT pg_stat_statements_reset(0, 0, 0,
false);` clears every counter of every database.

## Maintenance

- **Re-harvest on demand:** every job is a standalone script under
  `backend/jobs/`; run any of them through the bootstrap image (see
  First boot variants). `JB_BOOTSTRAP=always` reruns the full pipeline.
- **After hand-fixing a deal** (alias, participation, merge): rerun
  `jobs/reconcile.py`. It re-derives, re-merges, refreshes coverage flags,
  and rewrites the curation report.
- **Updating Scimago quartiles:** drop `export_<year>.csv` into
  `backend/landing/scimagojr/` (the compose bind mount). The next weekly
  source wave ingests it, or rerun `jobs/ingest_scimagojr.py` by hand.
  `backend/data/` holds the tracked first-boot seeds only; a CSV dropped
  there is never read.
- **Importing the ut-metadata corpus (Twente):** with `JB_UT_METADATA_DSN`
  set, `jobs/oneoff/import_utmetadata_works.py` copies every canonical work
  that maps to a Pure uuid into `works` (the full year range without a
  re-harvest), refreshes the stats and journal flags, and widens the
  institution's data window to the oldest stored work. The script is
  idempotent; canonical works without a Pure uuid stay out (they still
  surface on journal pages through the live merge).
  `jobs/oneoff/import_utmetadata_raw.py` then copies the
  verbatim OpenAlex / OpenAIRE / Pure / Crossref work records behind that
  corpus into `source_records`, reconfirms OpenAIRE DOI identities, and
  rebuilds the OpenAlex per-journal/year OA stats window-bounded, so
  year charts and FWCI/citation metrics cover the whole data window rather
  than only the years the live harvests ran.
- **Logs and request tracing:** every API request carries an id. To
  follow one request across log lines, send an `X-Request-ID` header (or
  read the one echoed back on each response) and grep `docker compose logs`
  for it. Set `JB_LOG_FORMAT=json` in `.env` for one JSON object per line
  when shipping logs to a collector. The API redacts credential-looking
  substrings (`password=`, `token=`, Bearer headers) from its output.
- **Upgrading the stack:** `git pull && ./deploy.sh`. By default the
  wrapper rebuilds and restarts only the app services: it builds the
  `backend` and `frontend` images, runs the one-shot `bootstrap` service
  first (that applies pending migrations), then recreates `backend`,
  `scheduler` and `frontend`. While a wave or backup holds a lock in
  `backend/landing/waves/`, it recreates only `backend` and `frontend`, so
  the wave keeps running; rerun it afterwards to update the scheduler, or
  pass `--force-scheduler` to stop the wave. It never touches the `db` container: a
  rebuild of the db image can change its image id, and a plain
  `docker compose up -d --build` would recreate Postgres and drop every
  open connection. Pass `--with-db` after changing `db/Dockerfile` or the
  `db` service in `docker-compose.yml`. When `db` is not running (first
  boot), the script takes the full path instead, so the first-boot
  instructions above stay correct. The wrapper prunes the build cache
  afterwards. Databases created before the
  migration history was squashed (2026-11) sit at revision `0069` and must
  be re-stamped once (see "Migrations" below). Fresh databases get the
  single `0001_baseline` migration, whose semantic-search index builds an
  HNSW graph and needs a few minutes plus about 100 MB of Postgres shared
  memory (compose sets `db.shm_size: 1gb`; raise it for external
  databases). Check the changelog-worthy notes in this
  file before major version bumps; new settings always
  default to the Twente values, so existing deployments keep working.

### source_records retention

`source_records` stores one row per payload version (unique on source,
entity_type, source_pk, content_hash). A re-harvest that sees a changed
payload adds a version, and nothing removed the older one, so the live
table reached 28.5 GB in November 2026 with 39% of its rows superseded.

Readers use the newest version of each key. Pure entities, OpenAlex works
and the author listings look inside one institution's harvest runs. JISC,
OpenAIRE facts, work partners, OpenAPC evidence and journal info look
across all runs. The only other dependency is
`apc_evidence.source_record_id`, which points at 297 payload rows. Two
jobs shrink the table:

1. `jobs/prune_source_records.py` deletes superseded versions. It keeps the
   newest `--keep` versions per key and institution (default 1) and never
   deletes a version that `apc_evidence` points at.
2. `jobs/strip_source_records.py` removes the keys that the ingest
   projection no longer stores (`ingest.PAYLOAD_DROP_KEYS`) from rows
   written before the projection existed.
   OpenAlex `referenced_works` is an exception. The ingest stopped
   dropping it on 2026-12-02, and `works_stats` rows written before that
   date carry no reference list.

Both jobs default to a dry run that prints rows and compressed payload
bytes per source and entity type. Run them inside the backend image, in
this order:

```bash
docker compose run --rm bootstrap uv run --no-dev python jobs/prune_source_records.py  # dry run
docker compose run --rm bootstrap uv run --no-dev python jobs/prune_source_records.py --apply
docker exec journal-browser-db-1 psql -U journal -d journalbrowser \
  -c "VACUUM (ANALYZE) source_records"
docker compose run --rm bootstrap uv run --no-dev python jobs/strip_source_records.py  # dry run
docker compose run --rm bootstrap uv run --no-dev python jobs/strip_source_records.py --apply
docker exec journal-browser-db-1 psql -U journal -d journalbrowser \
  -c "VACUUM (ANALYZE) source_records"
```

Run the prune before the strip job, because a superseded version gets
deleted instead of rewritten. `--apply` in both jobs holds row locks for
one id range (10,000 ids) at a time and never blocks readers. The space a
run frees, and the space the strip job needs for its new row versions, only
settles with the `VACUUM` that follows. Plain `VACUUM` blocks neither reads
nor writes. After these steps the table files keep their size on disk, and
about half of each file is free space that new versions reuse.

To return the free space to the operating system, run `VACUUM FULL
source_records` in a quiet window. It holds an ACCESS EXCLUSIVE lock for
the whole rewrite, so API requests that read payloads wait (estimate 10 to
20 minutes for the live table), and it needs free disk space of about the
table's final size.

After a crash of the host or of Postgres, and after `VACUUM FULL`, check
that the large tables still have a visibility map. A crash clears the
counters that start autovacuum, and `VACUUM FULL` leaves the map empty.
Without the map, the covering indexes read the table for every row, and
author and publisher pages can hit the 60-second statement timeout:

```sql
SELECT relname, relpages, relallvisible FROM pg_class
WHERE relkind = 'r' AND relpages > 5000 AND relallvisible = 0;
```

Run `VACUUM (ANALYZE)` on each table that the query lists. To limit the
disk load, run `SET vacuum_cost_delay = '4ms'` first in the same session.

The weekly source wave adds new versions and ends with a
`prune-source-records` stage (`prune_source_records.py --apply`), so the
table no longer grows back; autovacuum makes the freed space reusable.

First run on live, 2026-11-25: the prune deleted 1,942,848 rows (11.1 GB
of payload) in 16 minutes, the strip took about 30 minutes, and `VACUUM
FULL` took 11 minutes. `source_records` went from 26 GB to 12 GB on disk
and the database from 30 GB to 17 GB. API requests kept answering during
the rewrite.

### Landing store audit

Every file a harvest downloads lands under `landing/<source>/<entity_type>/`
with a `raw_files` row that names its path, size and sha256.
`jobs/audit_landing.py` reopens each of those files and judges it:

| Verdict | Meaning |
|---|---|
| `ok` | The file is there and its size and sha256 match the row. |
| `missing` | The path does not exist. |
| `lfs_pointer` | The file is a Git LFS pointer stub: its first line is `version https://git-lfs.github.com/spec/v1`, so the download saved the pointer and not the file. The row carries the stub's own size and sha256, so only the text tells it apart. |
| `size_mismatch` | The file's size differs from the row. |
| `hash_mismatch` | The file's sha256 differs from the row. |

The job reads files and the database only and makes no network request, so
it can run on the live host at any time. It prints one line per bad row
and the counts per verdict. The weekly source wave runs the plain report
as its `landing-audit` stage, after every stage that lands files: a bad
row shows in the wave log under the `[landing-audit]` prefix and never
fails the wave. Run it by hand from `backend/`:

    uv run python jobs/audit_landing.py            # report; exit 0 whatever it found
    uv run python jobs/audit_landing.py --strict   # report; exit 1 when it found a bad row
    uv run python jobs/audit_landing.py --repair   # delete the bad files and their rows

The exit status is 0 whatever the run found, unless `--strict` is given:
then it is 1 when the run found a bad row, repaired or not.

`--repair` deletes every bad file and every `raw_files` row that points at
one. A harvest skips a file that `raw_files` already lists, and
`store_raw_file` never rewrites a path that exists, so the deletion is what
makes the next harvest fetch the file again. A pointer stub comes back when
the source still serves it, so repair the download as well as the store.
`--limit N` judges the first N rows by id.

The stored paths are relative (`landing/...`) and resolve against the
working directory: `backend/` on the host, `/app` in the container. When
the landing dir is not there, the job stops instead of judging every file
as missing, so run it from `backend/`.

## Migrations

The history of the original 70-migration chain is squashed into
`0001_baseline`, followed by incremental reversible revisions from
`0002_collaborations` on (`backend/alembic/versions/` holds the current head).
Seven `0010_*` revisions branch after `0009_indexes_and_scimago_clean` and
merge again in `0011_merge_bibliofabric_sources`. `0009` adds `lz4` TOAST
compression on `source_records.payload`, operational indexes, a rebuilt
author-name trigram index, and Scimago `"-"` cleanup.

- **Ongoing deploys:** `bootstrap` and `backend` run `uv run --no-dev alembic upgrade head` on start; every revision remains reversible via `alembic downgrade`.
- **Fresh installs:** `alembic upgrade head` applies `0001_baseline` through head.
- **Existing databases** (at `0069` from before the squash): do NOT run
  `alembic upgrade head`. The old revisions no longer exist in the repo,
  and alembic refuses to work against a version row it cannot resolve.
  Re-stamp once, with no schema change:

  ```
  cd backend && uv run alembic stamp 0001_baseline --purge
  ```

  `--purge` is required because the stored version (`0069...`) no longer
  resolves; it clears the version row, then writes `0001_baseline`. The
  schema is untouched. A test database upgraded through the old chain to
  `0069` kept all 53 public tables when `stamp --purge` flipped its version
  to `0001_baseline`.


## Backbone export

Everything institution-neutral lives in global tables with no institution
columns, so a filled database doubles as a bootstrap backbone for a fresh
instance (another university's own deployment starts hours ahead by
restoring them before its first boot):

| Table | Contents |
|---|---|
| `journals` | OpenAlex journal universe (ISSN-L keyed) |
| `issn_map` | ISSN to ISSN-L resolution |
| `publishers`, `deals`, `deal_journals` (shared rows: `institution_id IS NULL`) | NL deal register and journal lists |
| `apc_evidence`, `journal_apc_aggregates` | APC evidence and OpenAPC prices |
| `journals.embedding` (column) | Semantic-search vectors (institution-neutral; HNSW-indexed) |

Export with `pg_dump -Fc -t journals -t issn_map ...`. Restore the archive
into the empty database before the first `docker compose up` (the restore
commands are in "Backups and restore"). A plain `auto` bootstrap then
refuses to start, because journals are present and no bootstrap plan ever
completed. Run the plan from the repository harvest on by hand instead.
That run skips the global layer the archive provides and writes the plan
marker:

```bash
docker compose run --rm bootstrap uv run --no-dev python jobs/bootstrap.py --phase core --from pure
docker compose up -d
```

Institution-scoped tables (`works`, `institution_works_stats`,
`journal_flags`, `harvest_runs`, `harvest_state`, `deal_institutions`, plus
per-institution `deal_journals` rows) stay behind. They are
per-deployment data.
