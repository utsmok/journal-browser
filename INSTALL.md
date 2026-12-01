# Install a fresh instance on an Ubuntu VM

This guide takes you from an empty Ubuntu server to a running Open Journal
Browser for one institution, served over HTTPS. It assumes a VM that runs
nothing else, with Docker installed by you and a reverse proxy on the same
machine. Follow the steps in order; each one ends with a check.

The configuration reference, the harvest internals and day-to-day
operations live in [DEPLOYMENT.md](DEPLOYMENT.md). The examples below use
the University of Twente values; another institution changes the values in
step 3.

The guide was last run end to end on 2026-12-01, from a fresh clone, with
the data window 2025 to 2025.

## What you need

| Item | Requirement |
|---|---|
| Server | Ubuntu 22.04 or 24.04, x86-64, no GPU needed. 4 vCPU and 16 GB RAM recommended; 2 vCPU and 12 GB work but the first boot takes longer |
| Disk | TRIAL_DISK |
| Software | Docker Engine with the Compose plugin, version 2.24 or later, and git |
| Network in | A DNS name for the site (for example `journalbrowser.utwente.nl`) pointing at the server, and ports 80 and 443 open |
| Network out | HTTPS to the harvest sources listed below, plus Docker Hub, ghcr.io, PyPI, npm, apt.postgresql.org and github.com for the image builds |
| Keys | A free OpenAlex API key (required). A Jisc Open Policy Finder API key and an ORCID public API token are optional |

The harvests call these hosts over HTTPS: api.openalex.org,
api.crossref.org, doaj.org, api.openaire.eu, services.openaire.eu,
api.ror.org, pub.orcid.org, api.openpolicyfinder.jisc.ac.uk,
portal.issn.org, journalcheckertool.org, www.openaccess.nl, zenodo.org,
raw.githubusercontent.com, www.scimagojr.com, www.ebi.ac.uk (Europe PMC),
opencitations.net, api.scholexplorer.openaire.eu, download.db-ip.com and the
institution's own repository (for Twente: ris.utwente.nl,
research.utwente.nl and people.utwente.nl).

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

Then open `.env` in an editor and set these lines:

| Variable | Twente value | How to find it |
|---|---|---|
| `NEXT_PUBLIC_SITE_URL` | `https://journalbrowser.utwente.nl` | The public URL from "What you need". It is built into the frontend image, so set it before step 4 |
| `OPENALEX_API_KEY` | your key | <https://openalex.org>, account settings |
| `JB_OPENAIRE_ORG_ID` | `openorgs____::604881198363fedbb5d5478f465305f2` | Open `https://api.openaire.eu/graph/v3/organizations?pid=<ROR URL>` and take the `openorgs____::` id |
| `JB_CONTACT_EMAIL` | a monitored address | Sent to OpenAlex and ROR to identify the client |
| `JB_DATA_WINDOW_START`, `JB_DATA_WINDOW_END` | `2020`, `0` | First and last publication year to harvest; `0` means up to now. A wider window makes the first boot longer |
| `JB_JISC_API_KEY` | optional | Without it the Jisc Open Policy Finder harvest skips |
| `JB_ALERT_WEBHOOK_URL`, `JB_HEARTBEAT_URL` | optional, recommended | See step 8 |

The institution lines (`JB_INSTITUTION_*`, `JB_LIBRARY_URL` and the others
below them) default to Twente. Another institution sets all of them; the
table in DEPLOYMENT.md, "Institution identity and display", explains each
one.

Leave `backend/settings.yaml.example` alone. The containers copy it to
`backend/state/settings.yaml` on first start. Every key in it is commented
out, so `.env` decides until an admin saves a value in the admin panel.

Check that Compose accepts the file:

```bash
docker compose config --quiet && echo OK
```

## 4. Build the images

```bash
docker compose build
```

TRIAL_BUILD

## 5. Run the first harvest

The first boot fills an empty database. Start only the database and the
one-shot `bootstrap` service, then follow its log:

```bash
docker compose up -d db bootstrap
docker compose logs -f bootstrap | grep --line-buffered '^bootstrap'
```

The `bootstrap` service applies the database migrations, then runs the
harvest jobs as a dependency graph. Every step prints a start line
(`bootstrap[journals]: jobs/harvest_journals.py --sweep-all`) and an end
line (`bootstrap[journals]: done in 1534s`). TRIAL_TIMELINE

The run is finished when the log prints `bootstrap: complete in <N>m`, and
the service then exits with code 0:

```bash
docker compose ps -a bootstrap   # STATUS shows "Exited (0)"
```

If a step fails, the log prints `bootstrap[<step>]: FAILED (exit 1)` and,
at the end, `bootstrap: FAILED steps: <step>`. Read the lines above the
failure, fix the cause (usually a missing key or an unreachable host), then
rerun from that step:

```bash
docker compose run --rm bootstrap uv run --no-dev python jobs/bootstrap.py --from <step>
```

`--from` runs the named step and every step after it, one at a time.
Institution steps carry the institution code, for example `--from pure-cerif:ut`.

## 6. Start the site

```bash
docker compose up -d
docker compose ps
```

Wait until `backend` and `frontend` show `(healthy)`; that takes about a
minute. `bootstrap` shows `Exited (0)`, because on a filled database it
checks for a completed run and exits in seconds. `scheduler` and `db` show
`Up`.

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
inside the block. Any reverse proxy works as long as it forwards to
`127.0.0.1:3000` and passes the `Host` header.

Open `https://journalbrowser.utwente.nl/` in a browser. The landing page
redirects to `/ut`.

## 8. Set up the admin panel, alerts and backups

Log in at `https://journalbrowser.utwente.nl/admin` with the
`JB_ADMIN_PASSWORD` from `.env`. The "Runs" page lists every harvest step
from step 5, and the status card shows the next scheduled waves and the
latest backup.

The `scheduler` service runs three jobs, in UTC:

| Job | Default schedule | `.env` variable |
|---|---|---|
| Nightly refresh wave | 01:30 every day | `JB_REFRESH_WAVE_CRON` |
| Weekly source wave | 22:00 on Sunday | `JB_SOURCE_WAVE_CRON` |
| Database backup to `./backups` | 04:00 every day | `JB_BACKUP_CRON`, `JB_BACKUP_KEEP` |

A failed wave does not show up anywhere unless you configure alerts. Set
`JB_ALERT_WEBHOOK_URL` to a Slack, Mattermost or Teams incoming webhook
that accepts `{"text": "..."}`, and set `JB_HEARTBEAT_URL` to a
healthchecks.io check (or similar) so that a job that never ran shows up
as late. Apply the change:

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

The count matches the number of journals on the live database. The
backups sit on the same disk as the database; make sure the VM backup (or
another copy job) includes `/opt/journal-browser/backups`.

## 9. Update to a new version

```bash
cd /opt/journal-browser
git pull
docker compose up -d --build
docker compose ps
```

The `bootstrap` service applies new database migrations and exits; the
other services restart on the new images. Avoid updating while a wave
runs (Sunday 22:00 to about Monday 06:00, and every night from 01:30):
recreating the `scheduler` container stops the wave, and the alert webhook
reports it at the next start.
