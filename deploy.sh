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

with_db=0
force=0
prune=1
while [ $# -gt 0 ]; do
    case "$1" in
        --with-db) with_db=1 ;;
        --force) force=1 ;;
        --no-prune) prune=0 ;;
        *) echo "usage: $0 [--with-db] [--force] [--no-prune]" >&2; exit 2 ;;
    esac
    shift
done

check_active_waves() {
    [ "$force" = 0 ] || return 0
    for lock in backend/landing/waves/*.lock; do
        [ -e "$lock" ] || continue
        if ! flock -n "$lock" true 2>/dev/null; then
            echo "deploy: active wave lock held: $lock (pass --force to deploy anyway)" >&2
            exit 1
        fi
    done
}

check_active_waves

if [ "$with_db" = 0 ] && docker compose ps --status running --quiet db | grep -q .; then
    # App-only deploy. Migrations and the core phase run first, from the
    # freshly built image, as a one-off container that never touches the
    # running db; auto mode exits in seconds on a populated database.
    # --no-deps on both commands keeps compose from recreating or starting
    # any service outside the named list.
    docker compose build backend frontend
    check_active_waves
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

# The image build just repopulated the build cache. Drop dangling builder
# cache unless --no-prune was passed (keep layer cache intact; avoid -a
# wiping the host's reusable build layers).
if [ "$prune" = 1 ]; then
    docker builder prune -f
fi

df -h / | tail -1
