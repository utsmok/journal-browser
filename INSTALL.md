# Install a fresh instance on an Ubuntu VM

Follow this guide to take an empty Ubuntu server to a running Open Journal
Browser for one institution, served over HTTPS. The guide assumes a server
that runs nothing else. You install Docker, and a reverse proxy runs on the
same server. Follow the steps in order, and run the check at the end of
each one.

The configuration reference, the harvest internals, and day-to-day
operations live in [DEPLOYMENT.md](DEPLOYMENT.md). The examples below use
the University of Twente values. Another institution changes the values in
step 3.

The guide was last run end to end on 2026-12-01 and again on 2026-12-02,
from a fresh clone, with the data window 2025 to 2025, first on a server
limited to 4 CPUs and then on the same server with all 16 CPUs. The trial
used Docker Desktop instead of Docker Engine (step 1) and ran Caddy on
another server instead of the same one (step 7). Every other command ran as
written.

## What you need

| Item | Requirement |
|---|---|
| Server | Ubuntu 22.04 or 24.04, x86-64, no GPU needed. 4 vCPU and 16 GB RAM; the trial ran on 4 CPUs, where the database container peaked at 5.5 GB and the first-boot harvest at 1.7 GB |
| Disk | A 150 GB data disk next to the OS disk for a data window of one or two years, 250 GB for a window from 2010. A Twente-only database with the data window 2025 to 2025 is 5.1 GB after its first boot and 5.7 GB after its first weekly source wave; the live instance with Twente from 2010 is 83 GB (December 2026). Its backup is 5.7 GB, the images about 4 GB |
| Software | Docker Engine with the Compose plugin, version 2.24 or later, and git |
| Network in | A DNS name for the site (for example `journalbrowser.utwente.nl`) pointing at the server, and ports 80 and 443 open |
| Network out | HTTPS to the build, harvest, and runtime hosts listed below |
| Keys | A free OpenAlex API key used by this server only (required, see below). A Jisc Open Policy Finder API key and an ORCID public API token are optional |

Open outbound HTTPS is the simplest setup. If your firewall needs an
allowlist, image builds require outbound HTTPS to these hosts:

- `hub.docker.com` (Docker Hub) and `ghcr.io`
- `pypi.org` (PyPI) and `registry.npmjs.org` (npm)
- `apt.postgresql.org`, `deb.debian.org`, and `dl-cdn.alpinelinux.org`
- `github.com` and `objects.githubusercontent.com`
- `huggingface.co` plus its LFS and xethub CDN redirects for `fastembed`

At runtime, the harvest jobs and API call these hosts:

- OpenAlex, Crossref, DataCite, DOAJ, and DOI resolution: `api.openalex.org`, `api.crossref.org`, `data.crossref.org`, `api.datacite.org`, `data.datacite.org`, `doi.org`, `citation.doi.org` (called inside the `backend` API container on visitor citation requests), and `doaj.org`
- OpenAIRE, ROR, ORCID, Jisc, ISSN, Wikidata, Europe PMC, OpenCitations, preprints, and Zenodo: `api.openaire.eu`, `services.openaire.eu`, `api.scholexplorer.openaire.eu`, `api.ror.org`, `pub.orcid.org`, `api.openpolicyfinder.jisc.ac.uk`, `portal.issn.org`, `query.wikidata.org`, `www.ebi.ac.uk`, `api.opencitations.net`, `export.arxiv.org`, `api.biorxiv.org`, and `zenodo.org`
- Deal sheets, exchange rates, and GeoIP: `www.openaccess.nl`, `docs.google.com` and `doc-*.googleusercontent.com` (the JCT and OA Forward sheets), `oaforward.org`, `journalcheckertool.org`, `www.ecb.europa.eu`, and `download.db-ip.com`. OpenAPC comes from `zenodo.org`
- Preservation, journal levels, and repositories: `api.portico.org`, `jufo-rest.csc.fi`, `kanalregister.hkdir.no`, and `www.re3data.org`
- The websites of publishers and journals: two weekly stages (`ai-policies` and `homepage-checks`) request them directly, so an allowlist can't cover these stages. Blocked sites count as unknown
- Institution websites (for Twente): `ris.utwente.nl`, `research.utwente.nl`, `people.utwente.nl`, and `www.utwente.nl`

Visitors' browsers also require outbound HTTPS to `tiles.openfreemap.org`
for the collaborations partner map.

The OpenAlex key comes with a daily budget of $1, which resets at
00:00 UTC. The first boot spends a large part of it. The journals sweep
alone lists about 186,000 sources. Give each install its own key. If
the budget runs out during the first boot, the steps that need OpenAlex
keep what they harvested and pause, the rest of the first boot carries
on, and the nightly refresh wave continues the paused steps after the
reset (see step 5).

## 1. Install Docker and git

Install Docker Engine from Docker's own apt repository, following
<https://docs.docker.com/engine/install/ubuntu/>. The Ubuntu `docker.io`
package ships an older Compose. Then add your user to the `docker` group and
log in again:

```bash
sudo usermod -aG docker "$USER"
```

Check the versions:

```bash
docker --version
docker compose version   # must print v2.24 or later
git --version
```

## 2. Get the code

Clone the repository into `/opt/journal-browser`. Compose names the
containers and images after the directory, and the commands in
DEPLOYMENT.md assume the name `journal-browser`.

```bash
sudo mkdir -p /opt/journal-browser
sudo chown "$USER": /opt/journal-browser
git clone https://github.com/utsmok/journal-browser.git /opt/journal-browser
cd /opt/journal-browser
```

Run every later command from `/opt/journal-browser`.

## 3. Configure `.env`

Copy the example file:

```bash
cp .env.example .env
```

Generate the two passwords and write them into `.env`:

```bash
sed -i "s|^JB_DB_PASSWORD=.*|JB_DB_PASSWORD=$(openssl rand -hex 24)|" .env
sed -i "s|^JB_ADMIN_PASSWORD=.*|JB_ADMIN_PASSWORD=$(openssl rand -hex 16)|" .env
```

The database password must stay URL-safe, which hex output is. Postgres
reads it only when the database volume is first created; changing it later
needs `ALTER ROLE journal PASSWORD '...'` inside the database as well.

Restrict `.env` to owner read and write permissions because it holds
passwords and API keys:

```bash
chmod 600 .env
```

Then open `.env` in an editor and set these lines:

| Variable | Twente value | How to find it |
|---|---|---|
| `NEXT_PUBLIC_SITE_URL` | `https://journalbrowser.utwente.nl` | The public URL from "What you need". It is built into the frontend image, so set it before step 4 |
| `OPENALEX_API_KEY` | your key | <https://openalex.org>, account settings |
| `JB_OPENAIRE_ORG_ID` | `openorgs____::604881198363fedbb5d5478f465305f2` | Open `https://api.openaire.eu/graph/v3/organizations?pid=<ROR URL>` and take the `openorgs____::` id |
| `JB_CONTACT_EMAIL` | a monitored address | Sent to OpenAlex and ROR to identify the client |
| `JB_ADMIN_CONTACT` | optional | Shown in the footer and on the About page; empty hides it |
| `JB_DATA_WINDOW_START`, `JB_DATA_WINDOW_END` | `2020`, `0` | First and last publication year to harvest; `0` means up to now. A wider window makes the first boot longer |
| `JB_JISC_API_KEY` | optional | Without it the harvest skips Jisc Open Policy Finder |
| `JB_ALERT_WEBHOOK_URL`, `JB_HEARTBEAT_URL` | optional, recommended | See step 8 |

The institution lines (`JB_INSTITUTION_*`, `JB_LIBRARY_URL` and the others
below them) default to Twente. Another institution sets all of them; the
table in DEPLOYMENT.md, "Institution identity and display", explains each
one.

Leave `backend/settings.yaml.example` alone. The `bootstrap` container
copies it to `backend/state/settings.yaml` on its first start, and the
other containers read it from there. Every key in it is commented out,
so `.env` decides until an admin saves a value in the admin panel. The
backend saves `backend/state/settings.yaml` with `0600` permissions when
updating secrets or configuration.

Check that Compose accepts the file:

```bash
docker compose config --quiet && echo OK
```

## 4. Build the images

```bash
docker compose build
```

The build downloads the base images and every dependency, then produces
three images. The backend image (about 2.5 GB) serves `backend`,
`scheduler`, `bootstrap`, and `enrich`. The frontend image is about 1.5 GB,
and the database image is about 0.4 GB. On the 16-core trial server a
first build took about three minutes; a 4 vCPU server takes longer. The
build ends with one `Built` line per image and exits with code 0.

## 5. Run the first harvest

The first boot fills an empty database in two phases. The core phase
harvests what the site needs to open, including the journal universe, the
deal register, OpenAPC, Scimago, DOAJ and Jisc policies, and the
institution's works with their statistics. The enrichment phase adds the author roster,
funders, citation and retraction signals, the collaboration partners, and
journal gap fills while the site already runs. (The `cited-works` step
inside `enrich` runs a 50,000-work seed only when
`JB_ENABLE_CITED_WORKS=true`; keep it `false` during initial rollout.)

Start only the database and the one-shot `bootstrap` service, which runs
the core phase, then follow its log:

```bash
docker compose up -d db bootstrap
docker compose logs -f bootstrap | grep --line-buffered 'bootstrap\['
```

The `bootstrap` service applies the database migrations, then runs the
harvest jobs as a dependency graph. Every step prints a start line
(`bootstrap[journals]: jobs/harvest_journals.py --sweep-all`) and an end
line (`bootstrap[deals-jct]: done in 1521s`). Steps that derive data from
journals, such as `doaj` and `embeddings`, run more than once while the
journals sweep is still going and end with a line like
`bootstrap[doaj]: caught up after 10 runs in 5793s`.

On the 4-CPU trial with the data window 2025 to 2025, the core phase took
about two hours. The journals sweep took 88 minutes, and its follower steps
finished two minutes later. The deal-register steps, the OpenAIRE harvest,
and the institution statistics took about 35 minutes more. A wider data
window makes the repository and statistics steps longer.

The core phase is finished when the log prints `bootstrap: complete in
<N>m`, and the service then exits with code 0:

```bash
docker compose ps -a bootstrap   # STATUS shows "Exited (0)"
```

If a step fails, the log prints `bootstrap[<step>]: FAILED (exit 1)` and,
at the end, `bootstrap: FAILED steps: <step>`. Read the lines above the
failure, fix the cause (usually a missing key or an unreachable host), then
rerun from that step:

```bash
docker compose run --rm bootstrap uv run --no-dev python jobs/bootstrap.py --phase core --from <step>
```

`--from` runs the named step and every later step of the phase, one at a
time. Institution steps carry the institution code, for example
`--from pure-cerif:ut`.

If the OpenAlex budget runs out, the log ends with `bootstrap: the
OpenAlex daily budget ran out; these steps stored what they had and are
paused: <steps>`. A credit-priced step stops once the remaining budget
falls below `JB_OPENALEX_RESERVE_USD` (default 0.25 USD). The phase still
counts as complete and the site starts on the data harvested so far. The
admin status page lists the paused steps
(step 8), and the scheduler's nightly wave continues them after the
00:00 UTC reset, starting with its first stage, `resume_paused`. You can
also continue them by hand once the budget has reset:

```bash
docker compose run --rm bootstrap uv run --no-dev python jobs/resume_paused.py
```

## 6. Start the site

```bash
docker compose up -d
docker compose ps
```

Wait until `backend` and `frontend` show `(healthy)`; the wait takes about
a minute. `bootstrap` shows `Exited (0)`, because once its phase is complete
it exits in seconds. `scheduler` shows `Up`, and `db` shows
`Up (healthy)`. The `enrich` service now runs the enrichment phase while
the site runs. Expect one to two hours. The trial took about an hour on
4 CPUs, and a rerun on 16 CPUs took two hours (including 1 h 54 min for
the Wikidata journals step). Follow it, or check later that it shows
`Exited (0)`:

```bash
docker compose logs -f enrich | grep --line-buffered 'bootstrap\['
```

Until it finishes, author pages, funder pages, the collaborations page and
citation counts fill in as their steps complete. The `enrich` service waits
for a running harvest wave before it starts, so the two never load the
database at the same time. A failed enrichment step does not affect the
site; rerun the phase with
`docker compose run --rm enrich uv run --no-dev python jobs/bootstrap.py --phase enrich --always`.

Check the API and the frontend from the server itself:

```bash
curl -fsS http://127.0.0.1:3000/api/v1/healthz && echo
curl -fsS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:3000/ut
```

The first command prints a small JSON status, and the second prints `200`.
The frontend only listens on 127.0.0.1, so nothing is reachable from
outside until step 7.

## 7. Serve it over HTTPS

Install Caddy from its official apt repository
(<https://caddyserver.com/docs/install#debian-ubuntu-raspbian>). Replace
`/etc/caddy/Caddyfile` with:

```
journalbrowser.utwente.nl {
	encode gzip
	reverse_proxy 127.0.0.1:3000
}
```

Reload Caddy:

```bash
sudo systemctl reload caddy
```

Caddy requests a Let's Encrypt certificate on the first request, which
needs ports 80 and 443 reachable from the internet. If the university
issues the certificate instead, add `tls /path/to/cert.pem /path/to/key.pem`
inside the block.

Any reverse proxy works as long as it forwards to `127.0.0.1:3000`, passes
the `Host` header, strips any client-supplied `CF-Connecting-IP` header, and
sets a trusted `X-Forwarded-For` header with the real client IP. Leave
`JB_TRUST_CF_HEADER=false` (the default) unless Cloudflare terminates TLS
in front of your server. Without these header rules, callers can forge
`CF-Connecting-IP` or `X-Forwarded-For` to bypass rate limits and admin
login lockouts.

Open `https://journalbrowser.utwente.nl/` in a browser. The landing page
redirects to `/ut`.

## 8. Set up the admin panel, alerts and backups

Log in at `https://journalbrowser.utwente.nl/admin` with the
`JB_ADMIN_PASSWORD` from `.env`. For University of Twente production, the
target authentication setup places SURFconext SSO (for example through
`oauth2-proxy` or an OIDC reverse proxy) in front of `/admin` and
`/api/v1/admin`. Restricting `/admin` to the UT VPN plus
`JB_ADMIN_PASSWORD` serves as the interim stopgap.

Anonymous usage tracking (`JB_ENABLE_USAGE_TRACKING`) defaults to `true`
to log page paths, searches, dwell time, and client errors without cookies.
IP collection (`JB_ENABLE_USAGE_IP_TRACKING`) defaults to `false`, so no
raw client IP addresses are stored unless you explicitly turn it on.
`jobs/harvest_people_utwente.py` stays optional and outside `bootstrap` and
scheduled waves pending UT privacy officer review. The dashboard lists the recent harvest
runs and counts failed runs and deals flagged for curation; its Operations
card shows the latest wave, the next scheduled jobs, the latest backup and
any steps paused at the OpenAlex budget. A fresh install starts with flagged
deals (61 on the trial). Curation decisions are not part of the harvest.

The `scheduler` service runs these jobs, in UTC:

| Job | Default schedule | `.env` variable |
|---|---|---|
| Nightly refresh wave | 01:30 every day | `JB_REFRESH_WAVE_CRON` |
| Weekly source wave | 22:00 on Sunday | `JB_SOURCE_WAVE_CRON` |
| Database backup to `./backups` | 04:00 every day | `JB_BACKUP_CRON`, `JB_BACKUP_KEEP` |
| Export of hand-made data to `./backups/curation` | 01:15 every day | none |
| Answers of the Journal Checker Tool per funder | 05:00 on day 3 | `JB_JCT_PREFILL_CRON` |
| Public data dump, and its upload to Zenodo when configured | 06:00 on day 10 | `JB_ZENODO_DUMP_CRON` |

The two waves never run at the same time. When one starts while the other
still runs, it waits up to `JB_WAVE_WAIT_SECONDS` (default 12 hours), then
sends an alert and starts anyway.

A failed wave notifies nobody unless you configure alerts; the admin
Operations card lists its failed stages, but only after a login. Set
`JB_ALERT_WEBHOOK_URL` to a Slack or Mattermost incoming webhook (any
endpoint that accepts a JSON body `{"text": "..."}`), and set
`JB_HEARTBEAT_URL` to a healthchecks.io check (or similar) so that a job
that never ran shows up as late. `JB_HEARTBEAT_REFRESH_URL`,
`JB_HEARTBEAT_SOURCE_URL` and `JB_HEARTBEAT_BACKUP_URL` give the nightly
wave, the weekly wave and the backup a check of their own; each falls
back to `JB_HEARTBEAT_URL` when unset. Apply the change:

```bash
docker compose up -d scheduler
```

Take the first backup now, and prove that it restores:

```bash
docker compose run --rm --entrypoint /bin/sh scheduler /app/scripts/backup.sh
ls -lh backups/
docker compose exec db createdb -U journal restore_check
docker compose exec -T db pg_restore -U journal -d restore_check --no-owner \
    --exit-on-error < "$(ls -t backups/journalbrowser-*.dump | head -1)"
docker compose exec db psql -U journal -d restore_check -c "SELECT count(*) FROM journals;"
docker compose exec db dropdb -U journal restore_check
```

The count matches the number of journals on the live database. On the
trial the backup took 1.5 minutes and wrote an 870 MB archive, and the
restore took 3.5 minutes. The script waits up to two hours for a running
wave (the nightly wave or the weekly source wave) to finish before it
dumps (`JB_BACKUP_LOCK_WAIT`), so a backup started during a wave looks
idle for a while and prints `backup: waiting for <wave>`. A scheduled
backup needs the `scheduler` service to be up at 04:00 UTC; a server that
is off then skips that night, and the heartbeat check above is what shows
it. The backups sit on the same disk as the database; make sure the server
backup (or another copy job) includes `/opt/journal-browser/backups`.

## 9. Update to a new version

```bash
cd /opt/journal-browser
git pull
./deploy.sh
docker compose ps
```

Use `./deploy.sh` instead of raw `docker compose up -d --build`. It
builds `backend` and `frontend`, runs `bootstrap` first to apply pending
migrations, recreates `backend`, `scheduler`, and `frontend` without
touching `db`, and prunes the Docker build cache afterwards (which grew to
30 GB on the trial after three builds). Pass `./deploy.sh --with-db` only
when `db/Dockerfile` or the `db` service definition changes.

Waves run on Sunday from 22:00 UTC into Monday morning and every night from
01:30 UTC for a few hours. Recreating the `scheduler` container stops a
running wave, so `./deploy.sh` checks the wave locks in
`backend/landing/waves/` after the build. When a wave or backup holds a
lock, it restarts only `backend` and `frontend` and leaves the scheduler on
the old image. Run `./deploy.sh` again after the wave to update the
scheduler. `--force-scheduler` restarts it anyway and stops the wave.
`--with-db` refuses to run while a wave holds a lock.

## 10. Data a fresh install lacks

Everything the harvests can read from a public API arrives by itself. A
few things on the live University of Twente instance came from manual
curation, one-off exports, or separate configuration, and a new instance
has to handle them once the site runs.

Data window depth. An initial fresh bootstrap uses `2020` to present
(`JB_DATA_WINDOW_START=2020`, `JB_DATA_WINDOW_END=0`). Live Twente runs
from `2010` onward via an earlier `ut-metadata` import. Older pre-2020
years can be backfilled gradually after the initial deployment.

Curation migration with `curation_bundle.py`. Rather than re-entering manual
decisions in `/admin`, run `jobs/curation_bundle.py` (`export --out` and
`import --in` with `uv run --no-dev python`) to transfer manual deal lists,
deal caps, `ManualOverride` rows, `ignored_issns`, confirmed and rejected
work and author identities, and `doc_edits` between instances.

Ignored ISSNs (`ignored_issns`). Entries such as arXiv reappear on a fresh
install until included in the curation bundle, set in `JB_IGNORED_ISSNS`,
or excluded again in `/admin`.

Dedicated API keys. Give each server its own `OPENALEX_API_KEY`, plus an
optional `JB_JISC_API_KEY` and `JB_ORCID_API_TOKEN`.

Cited-works backfill. `JB_ENABLE_CITED_WORKS` defaults to `false`. During
`bootstrap --phase enrich`, the `cited-works` step runs a 50,000-work seed
only when `JB_ENABLE_CITED_WORKS=true`. A full 2020-onward backfill (about
1.17 million reference edges and 760,000 cited works) takes 10 to 13 hours
of `$0` singleton GETs or about 1 hour ($0.80) with `--bulk`.

Usage geo enrichment. `jobs/enrich_usage_geo.py` is unscheduled, so
`usage_events.country` stays empty unless `JB_ENABLE_USAGE_IP_TRACKING` is
`true` and you run the job by hand or add it to cron.

Manual UT scrapers. `jobs/harvest_people_utwente.py` (optional pending UT
privacy officer review) and `jobs/harvest_portal_persons.py` stay outside
`bootstrap` and scheduled waves.

Deals without a journal sheet in the registries. JCT, openaccess.nl and OA
Forward carry most deals. The live instance added these through
`/admin/deals`, which stores the journal rows with source `manual`:

| Deal | Rows on live | Where the list came from |
|---|---|---|
| IOP Publishing 2025 to 2027 | 42 | An owner-curated deal, not in openaccess.nl or JCT; created in `/admin/deals` with its journal list |
| Emerald 2025 to 2027 | 311 | The signed SURF-Emerald contract; JCT links this agreement to the Elsevier sheet. `jobs/oneoff/ingest_emerald_contract.py <xlsx>` matches a title list against OpenAlex sources and writes the rows |
| Amsterdam University Press 2025 to 2027 | 42 | Journal list entered in `/admin/deals` |
| ACM, ACS, IOS Press, AIP | 153, 112, 72, 2 | Publisher patterns now cover most of these at reconcile time; check the deal page and add what is missing |

Deal caps. The live instance sets `cap_numbers` per year and a `cap_text`
on four deals (Oxford University Press, AIP, Emerald 2021 to 2024, LWW) in
`/admin/deals`. Without them the deal page shows no cap usage.

Curation decisions. A fresh install flags about 60 deals for curation
(ISSNs that do not resolve, agreements without a sheet). Resolve them on
the deal page in the admin panel; the decisions are stored as overrides
and survive every wave.

Observed OA colours. Live carries an observed OA colour on 35,609 journals
(23,909 diamond) from an OpenAlex works-sampling run of 7 November that
commit `52c12a9` replaced. A fresh install only colours journals that have
institution works (about 1,000 on the trial), so its "OA type" facet shows
fewer diamonds than live (about 12,000 against 20,800). Reproducing the
old run costs about $5 of OpenAlex credits for 50,000 journals; the
retired code is in git at `52c12a9^`.

Full author lists for Pure works. The public OAI-PMH stream of Pure
truncates author identity, and on most works only a few author entries
carry a person id. A fresh install therefore attributes far fewer authors
to each research group, faculty and institute than live. For the works
from 2025, live stores 6.4 author rows per work on average and a fresh
install 1.8, and 196 of those works have no author at all. Live filled the
gap once on 5 November 2026 with a Pure backend export (`/tmp/export.xml`,
21,936 records, imported with `jobs/import_pure_export.py` and the
`pure-authors` backfill). The export is a one-off. It is not scheduled and
the file is not kept, so a future Twente install needs a new export
from the Pure administrators to reach live's author counts. Works
harvested after an export keep the truncated lists.
