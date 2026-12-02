#!/bin/sh
# Redeploy the live stack without touching the database container, then
# reclaim the Docker build cache the image build just created.
#
# Why not a bare `docker compose up -d --build`: that also rebuilds the db
# image (db/Dockerfile), and a rebuild can change the image id even with
# no config change (the prune below wipes the layer cache, so apk and git
# re-run). Compose recreates a container whose image id differs from the
# service's current image, so every such deploy restarted Postgres and
# dropped every open connection, including a running backfill
# (2026-12-02). The default path here rebuilds and restarts only the app
# services and runs the one-shot bootstrap (migrations) before the backend
# starts. Pass --with-db to apply db image or db service changes; when db
# is not running (first boot), the script takes the full path instead.
# See AGENTS.md ("Working rules") and DEPLOYMENT.md ("Upgrading the
# stack").
set -eu
cd "$(dirname "$0")"

case "${1:-}" in
"") with_db=0 ;;
--with-db) with_db=1 ;;
*) echo "usage: $0 [--with-db]" >&2; exit 2 ;;
esac

if [ "$with_db" = 0 ] && docker compose ps --status running --quiet db | grep -q .; then
    # App-only deploy. Migrations and the core phase run first, from the
    # freshly built image, as a one-off container that never touches the
    # running db; auto mode exits in seconds on a populated database.
    # --no-deps on both commands keeps compose from recreating or starting
    # any service outside the named list.
    docker compose build backend frontend
    docker compose run --rm --no-deps bootstrap
    docker compose up -d --no-deps backend scheduler frontend
else
    # Explicit --with-db, or db is down (fresh host): full up, including
    # db creation/recreation and the normal depends_on bootstrap chain.
    docker compose up -d --build
fi

# Give healthchecks a moment to settle, then show status. Verify container
# health and the public site before calling the deploy done.
sleep 15
docker compose ps

# The image build just repopulated the build cache. Nothing on this host
# needs it once the images exist, so drop it instead of letting it grow.
docker builder prune -a -f

df -h / | tail -1
