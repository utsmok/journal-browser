#!/bin/sh
# Redeploy the live stack, then reclaim the Docker build cache the image
# build just created. A bare `docker compose up -d --build` stays correct;
# this wrapper only adds the prune and a status printout. See AGENTS.md
# ("Working rules") and DEPLOYMENT.md ("Upgrading the stack").
set -eu
cd "$(dirname "$0")"

docker compose up -d --build

# Give healthchecks a moment to settle, then show status. Verify container
# health and the public site before calling the deploy done.
sleep 15
docker compose ps

# The image build just repopulated the build cache. Nothing on this host
# needs it once the images exist, so drop it instead of letting it grow.
docker builder prune -a -f

df -h / | tail -1
