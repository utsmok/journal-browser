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
# Never inherit dev/CI warmup suppression into a live deploy.
unset JB_SKIP_EMBEDDING_WARMUP

with_db=0
force_scheduler=0
prune=1
while [ $# -gt 0 ]; do
    case "$1" in
        --with-db) with_db=1 ;;
        --force-scheduler) force_scheduler=1 ;;
        --no-prune) prune=0 ;;
        *) echo "usage: $0 [--with-db] [--force-scheduler] [--no-prune]" >&2; exit 2 ;;
    esac
    shift
done

# Recreating the scheduler (or the db) kills a running wave. A wave or
# backup holds its lock in backend/landing/waves/ for as long as it runs.
wave_running() {
    [ "$force_scheduler" = 0 ] || return 1
    for lock in backend/landing/waves/*.lock; do
        [ -e "$lock" ] || continue
        if ! flock -n "$lock" true 2>/dev/null; then
            echo "deploy: active wave lock held: $lock" >&2
            return 0
        fi
    done
    return 1
}

if [ "$with_db" = 0 ] && docker compose ps --status running --quiet db | grep -q .; then
    # App-only deploy. Migrations and the core phase run first, from the
    # freshly built image, as a one-off container that never touches the
    # running db; auto mode exits in seconds on a populated database.
    # --no-deps on both commands keeps compose from recreating or starting
    # any service outside the named list.
    docker compose build backend frontend
    docker compose run --rm --no-deps bootstrap
    # Checked after the build: a nightly wave can start while it runs.
    if wave_running; then
        echo "deploy: scheduler keeps running on the old image; rerun after the wave," \
            "or pass --force-scheduler to stop the wave" >&2
        docker compose up -d --no-deps backend frontend
    else
        docker compose up -d --no-deps backend scheduler frontend
    fi
else
    # Explicit --with-db, or db is down (fresh host): full up, including
    # db creation/recreation and the normal depends_on bootstrap chain.
    # Recreating db stops every job, so refuse while a wave runs.
    docker compose build
    if wave_running; then
        echo "deploy: refusing --with-db while a wave runs (pass --force-scheduler" \
            "to stop it)" >&2
        exit 1
    fi
    docker compose up -d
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
