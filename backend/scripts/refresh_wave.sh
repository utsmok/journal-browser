#!/usr/bin/env bash
# The daily refresh wave: every harvest and derivation job a filled database
# needs, run as one command.
#
# Run after the daily OpenAlex credit reset (00:00 UTC), from backend/:
#   bash scripts/refresh_wave.sh
# Every job is idempotent, so rerunning the wave or any stage is safe.
#
# The stages, what each reads, and the resources they share are in
# jobs/wave_dag.py (refresh_stages); independent stages run side by side.
# Credit-priced stages wait only for resume_paused, so they start while the
# budget is fresh: the 2026-11-07 wave burned ~7h of the fresh daily budget
# on the then credit-priced oa-colors step. Live-verified 2026-11-26,
# singleton GETs (including `works/doi%3A...`, the route
# bibliofabric.openalex uses for DOI lookups) bill $0, while list pages cost
# $0.0001 and searches $0.001. Only credit-priced list/search stages
# (harvest_funder_awards and fresh-install harvest_publishers) gate on
# openalex_budget_ok() and stop cleanly once the remaining budget falls
# below JB_OPENALEX_RESERVE_USD (default 0.25); $0 singleton stages run
# ungated unless upstream pricing drifts above $0. harvest_stats and
# resolve_author_ids' per-author works sweep run weekly in source_wave.sh,
# budget-gated inside the jobs; here resolve_author_ids runs --no-sweeps.
# backend/src/journal_browser/services/freshness.py names these stages as
# nightly sources for the data-freshness table; move a stage's entry there
# when the stage moves to or from this wave.
#
# A failing stage names itself and alerts (scripts/lib.sh). The stages that
# depend on it are skipped, every other stage still runs, and the wave
# exits 1. Resume with the command it prints: --from STAGE runs that stage
# and every stage listed after it, e.g.:
#   bash scripts/refresh_wave.sh --from harvest_openalex_funders
set -euo pipefail
cd "$(dirname "$0")/.."
. scripts/lib.sh

from=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --from)
      [[ -n "${2:-}" ]] || { echo "wave: --from needs a stage name"; exit 2; }
      from=(--from "$2")
      shift 2
      ;;
    *)
      echo "wave: unknown option '$1' (usage: refresh_wave.sh [--from STAGE])"
      exit 2
      ;;
  esac
done

# A wrong --from fails now, not after waiting out the other waves.
if [[ ${#from[@]} -gt 0 ]]; then
  uv run --no-dev python jobs/wave_dag.py refresh_wave "${from[@]}" --plan > /dev/null || exit 2
fi

wave_begin refresh_wave "${from[*]:+resume}"
reap_orphans

echo "== 0. OpenAlex daily credit budget"
budget="$(uv run --no-dev python -c '
import asyncio

from journal_browser.harvest.common import openalex_credits_remaining

remaining = asyncio.run(openalex_credits_remaining())
if remaining is None:
    print("unknown (rate-limit check failed; in-code gates stay open)")
elif remaining <= 0:
    print("0 USD (exhausted; priced stages stop at the reserve, resets 00:00 UTC)")
else:
    print(f"{remaining:.2f} USD")
')" || { echo "wave: budget check failed"; exit 1; }
echo "wave: daily OpenAlex credit budget: $budget"

status=0
wave_run "${from[@]}" || status=$?
if [[ $status -eq 2 ]]; then
  WAVE_USAGE_ERROR=1
  exit 2
fi
if [[ $status -ne 0 ]]; then
  echo "wave: failed stages: ${WAVE_FAILED:-none}; skipped: ${WAVE_SKIPPED:-none}"
  echo "wave: resume with: $(job_command bash refresh_wave.sh "$WAVE_RESUME")"
  exit 1
fi

echo "wave: complete"
