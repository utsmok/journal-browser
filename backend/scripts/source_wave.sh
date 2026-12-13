#!/usr/bin/env bash
# The weekly source wave: refreshes every primary and reference source the
# nightly wave never touches, for every active institution.
#
# The nightly refresh_wave.sh only derives from stored data plus $0 OpenAlex
# singletons (list pages and searches cost credits). The sources that create
# works and coverage (Pure, openaccess.nl, JCT, OA Forward, OpenAPC, DOAJ,
# JISC), the journals universe (the default credit-free route: deal seed
# plus the $0 singleton delta) and the Scopus export would otherwise run at
# bootstrap only, so new publications and coverage flags never enter a
# filled database. Per institution, the rotating per-author works sweep
# (resolve_author_ids --sweep-budget 14000) replaces the nightly
# --no-sweeps resolution's capped sweep. Every job here is idempotent, so
# rerunning the wave or any stage is safe.
#
# Mostly free/non-credit routes, by design: the Pure sweep reads the
# institution's OAI endpoint, the deal sources are three scrapes plus local
# ingests, DOAJ and OpenAPC are CSV downloads, harvest_journals uses the
# $0 singleton route, and JISC is a keyed API that skips cleanly without
# JB_JISC_API_KEY. The OpenAlex consumers, the per-author works sweep and
# harvest_stats, gate themselves on openalex_budget_ok() and stop
# cleanly once the remaining budget falls below the reserve.
#
# The stages, what each reads, and the resources they share are in
# jobs/wave_dag.py (source_stages); independent stages run side by side.
# backend/src/journal_browser/services/freshness.py names these stages as
# weekly sources for the data-freshness table; move a stage's entry there
# when the stage moves to or from this wave.
#
# Scheduled Sunday 22:00 UTC (override with JB_SOURCE_WAVE_CRON in .env),
# ahead of the Monday 01:30 nightly wave so both fit in one weekend night.
# A failing stage names itself and alerts (scripts/lib.sh). The stages
# that depend on it are skipped, every other stage still runs, and the wave
# exits 1. Resume with the command it prints: --from STAGE runs that stage
# and every stage listed after it, where STAGE is a script name
# ("reconcile") or a per-institution step ("pure:rug", "stats:rug"), e.g.:
#   bash scripts/source_wave.sh --from enrich:ut
set -euo pipefail
cd "$(dirname "$0")/.."
. scripts/lib.sh

from=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --from)
      [[ -n "${2:-}" ]] || { echo "source_wave: --from needs a stage name"; exit 2; }
      from=(--from "$2")
      shift 2
      ;;
    *)
      echo "source_wave: unknown option '$1' (usage: source_wave.sh [--from STAGE])"
      exit 2
      ;;
  esac
done

# A wrong --from fails now, not after waiting out the other waves.
if [[ ${#from[@]} -gt 0 ]]; then
  uv run --no-dev python jobs/wave_dag.py source_wave "${from[@]}" --plan > /dev/null || exit 2
fi

wave_begin source_wave "${from[*]:+resume}"
reap_orphans

status=0
wave_run "${from[@]}" || status=$?
if [[ $status -eq 2 ]]; then
  WAVE_USAGE_ERROR=1
  exit 2
fi
if [[ $status -ne 0 ]]; then
  echo "source_wave: failed stages: ${WAVE_FAILED:-none}; skipped: ${WAVE_SKIPPED:-none}"
  echo "source_wave: resume with: $(job_command bash source_wave.sh "$WAVE_RESUME")"
  exit 1
fi

for src in openaccessnl oaforward peopleutwente; do
  echo "== source_wave: verify_websources --source $src"
  uv run --no-dev python scripts/verify_websources.py --source "$src" --limit 5 \
    || echo "verify_websources: non-fatal report warning ($src)"
done

echo "source_wave: complete"
