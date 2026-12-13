#!/usr/bin/env bash
# The daily refresh wave: every harvest and derivation job a filled database
# needs, run in sequence as one command.
#
# Run after the daily OpenAlex credit reset (00:00 UTC), from backend/:
#   bash scripts/refresh_wave.sh
# Every job is idempotent, so rerunning the wave or any stage is safe.
#
# Credit-priced stages run first, while the budget is fresh: the 2026-11-07
# wave burned ~7h of the fresh daily budget on the then credit-priced
# oa-colors step, and a 5-second funder crash stopped the remaining stages
# via the exit gate. Live-verified 2026-11-26, singleton GETs (including
# `works/doi%3A...`, the route bibliofabric.openalex uses for DOI lookups)
# bill $0, while list pages cost $0.0001 and searches $0.001. Only
# credit-priced list/search stages (harvest_stats and fresh-install
# harvest_publishers) gate on openalex_budget_ok() and stop cleanly once
# the remaining budget falls below JB_OPENALEX_RESERVE_USD (default 0.25);
# $0 singleton stages
# (backfill_parts, harvest_work_funders, harvest_openalex_funders) run
# ungated unless upstream pricing drifts above $0. resolve_author_ids runs
# --no-sweeps here: its credit-priced per-author works sweep runs weekly
# in source_wave.sh, budget-gated inside the job.
#
# A failing stage names itself and alerts (scripts/lib.sh). The stages that
# depend on it are skipped, every other stage still runs, and the wave
# exits 1. Resume with the command it prints: --from STAGE runs that stage
# and every later one, e.g.:
#   bash scripts/refresh_wave.sh --from harvest_openalex_funders
set -euo pipefail
cd "$(dirname "$0")/.."
. scripts/lib.sh

# "stage[||requires]" or "stage||script args||requires". Stage names match
# the backend/jobs/ scripts so --from takes a job name; the optional second
# form names the command line when the script needs arguments (its first
# word is a file in backend/jobs/, so the segment is told apart from a
# requires list by its .py suffix). requires lists the stages whose output
# this one reads: a failed stage skips its dependents and nothing else.
# Every stage comes after the stages it reads.
# backend/src/journal_browser/services/freshness.py names these stages as
# nightly sources for the data-freshness table; move a stage's entry there
# when the stage moves to or from this wave.
STAGES=(
  # Bootstrap steps a spent OpenAlex budget paused (jobs/resume_paused.py):
  # first, so they get the fresh budget. A no-op when nothing is paused.
  resume_paused
  # Credit-priced sweep, while the daily budget is fresh (see header).
  harvest_stats
  # Store rebuild + backfills before author resolution: the resolver reads
  # openalex_work_authors and work_pure_authors, which the first two stages
  # rewrite (bootstrap DAG: author-ids depends on openalex-works and
  # pure-authors).
  build_openalex_works
  "backfill_parts||build_openalex_works"
  backfill_pure_authors
  # ORCID evidence before identity resolution: the orcid-works rung and
  # the profile-affiliation arm read author_orcid_works and
  # author_orcid_employments written here.
  "harvest_author_orcid||backfill_pure_authors"
  # --no-sweeps: resolution against stored data only, a few minutes. The
  # rotating per-author works sweep costs ~45 list pages and ~90 minutes
  # per night at the default budget; it runs weekly in source_wave.sh
  # (author-sweep:<code>, --sweep-budget 14000) and the next night's
  # resolution reads what it landed.
  "resolve_author_ids||resolve_author_ids.py --no-sweeps||build_openalex_works,backfill_pure_authors,harvest_author_orcid"
  # Local projection right after identity resolution: publishes confirmed
  # author identities to the served roster; no API calls.
  "ingest_authors||resolve_author_ids"
  # Local derivation from stored data, no API calls; reads works.oa_status,
  # which build_openalex_works re-synchronized above.
  "harvest_oa_colors||build_openalex_works"
  # The cited-works harvest is out of the wave for now: a full backfill
  # takes days, so it runs by hand (the job's advisory lock keeps one run
  # at a time). Move its freshness.py entry back to NIGHTLY when it
  # returns.
  # Funder backfills: $0 single-entity GETs, then OpenAIRE. The OpenAlex
  # gap-fill reads work_funders; the alias derive reads both funders.
  # The award match reads work_funders too and gates itself on the daily
  # budget (one list request per 100 award numbers); singleton refreshes
  # are $0.
  harvest_work_funders
  "harvest_funder_awards||harvest_work_funders"
  "harvest_openalex_funders||harvest_work_funders"
  harvest_openaire_funders
  # Partner links from the stored OpenAlex and OpenAIRE work payloads, the
  # OpenAIRE funder names resolved to OpenAlex funders, then the ROR records
  # of new and stale partners (free, no key).
  derive_work_partners
  "derive_funder_aliases||harvest_work_funders,harvest_openaire_funders"
  # New and stale partner records come from the ROR API; --dump-latest
  # refreshes every partner from the monthly Zenodo dump first, skipping
  # releases it already stored (free, no key).
  "harvest_ror||harvest_ror.py --dump-latest||derive_work_partners"
  # FundRef -> ROR funder map from that dump, then the canonical ror
  # backfill on jisc_funders/openalex_funders and a funder_links rebuild
  # through ROR (fundref stays a lookup alias; free, local).
  "funder-ror-map||harvest_funder_ror_map.py||harvest_ror"
  # Scholexplorer dataset/software links for institutional work DOIs.
  # Nightly backlog: the host paces itself to about one request per
  # second and the job stamps each checked work, so the run is resumable.
  # Never-checked works come first, then checks older than a year; the
  # first pass over a large corpus takes many nights.
  "harvest_scholix||harvest_scholix.py"
  # Per-DOI work signals (free routes, paced by their bibliofabric
  # clients): OpenCitations citation counts for the works OpenAlex
  # misses, then Crossref retraction checks for the flagged works.
  harvest_work_citations
  harvest_work_retractions
  # Per-journal integrity signals from stored data + the weekly watchlist
  # loads (retraction rate/trend, hyperprolific share, hijacked and DOAJ
  # withdrawal matches); no API calls, one grouped query per signal.
  "build-journal-integrity||build_journal_integrity.py||harvest_work_retractions"
  # Credit-priced only on a fresh install (empty publisher cache).
  harvest_publishers
  # ROR registry links for publishers without one; makes no calls at all
  # once every publisher is matched (free, self-gating).
  "harvest_publisher_ror||harvest_publishers"
  # Host-organisation typing for journals neither Jisc nor a publisher
  # row can label (book series / proceedings with publisher_id NULL):
  # OpenAlex host_organization -> publisher/institution entity -> ROR
  # types, with a Wikidata P31 society override. After publisher_ror so
  # a freshly linked publisher row removes its journals from the pool;
  # makes no calls at all once every pool journal is resolved.
  "harvest_journal_host_types||harvest_publisher_ror"
  # Slow CPU step last, so it never delays the priced stages.
  embed_journals
)

from=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --from)
      [[ -n "${2:-}" ]] || { echo "wave: --from needs a stage name"; exit 2; }
      from="$2"
      shift 2
      ;;
    *)
      echo "wave: unknown option '$1' (usage: refresh_wave.sh [--from STAGE])"
      exit 2
      ;;
  esac
done

names=()
scripts=()
args=()
requires=()
for entry in "${STAGES[@]}"; do
  names+=("${entry%%||*}")
  rest=""
  if [[ "$entry" == *"||"* ]]; then rest="${entry#*||}"; fi
  if [[ "$rest" == *".py"* ]]; then
    # "stage||script args[||requires]": the command line is explicit.
    cmd="${rest%%||*}"
    scripts+=("${cmd%% *}")
    if [[ "$cmd" == *" "* ]]; then args+=("${cmd#* }"); else args+=(""); fi
    if [[ "$rest" == *"||"* ]]; then requires+=("${rest#*||}"); else requires+=(""); fi
  else
    # "stage[||requires]": the job script is the stage name.
    scripts+=("${names[-1]}.py")
    args+=("")
    requires+=("$rest")
  fi
done

start=0
if [[ -n "$from" ]]; then
  start=""
  for i in "${!names[@]}"; do
    if [[ "${names[i]}" == "$from" ]]; then start="$i"; break; fi
  done
  [[ -n "$start" ]] || usage_error refresh_wave "unknown --from stage '$from' (stages: ${names[*]})"
fi

wave_begin refresh_wave "${from:+resume}"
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

for i in "${!names[@]}"; do
  (( i < start )) && continue
  stage="${names[i]}"
  if [[ -n "${requires[i]}" ]] && wave_failed_any "${requires[i]}"; then
    echo "wave: skipping $stage (needs ${requires[i]})"
    wave_skip "$stage"
    continue
  fi
  wave_stage "$stage"
  echo "== $(( i + 1 )). $stage"
  if [[ -n "${args[i]}" ]]; then
    # shellcheck disable=SC2086  # the stage args are deliberately word-split
    if uv run --no-dev python "jobs/${scripts[i]}" ${args[i]}; then
      continue
    fi
  else
    if uv run --no-dev python "jobs/${scripts[i]}"; then
      continue
    fi
  fi
  wave_fail "$stage"
done

if [[ -n "$WAVE_FAILED" ]]; then
  echo "wave: failed stages: $WAVE_FAILED"
  echo "wave: resume with: $(job_command bash refresh_wave.sh "${WAVE_FAILED%% *}")"
  exit 1
fi

echo "wave: complete"
