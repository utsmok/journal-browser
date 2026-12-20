#!/bin/sh
# Monthly JCT /calculate prefill (backend/jobs/harvest_jct_calculate.py):
# refreshes jct_calculations for NWO and Horizon Europe across the
# institution's published-in journals at JCT's own one-request-per-second
# pace, then writes the cross-check report against OJB's local engine to
# landing/reports/jct-crosscheck/<date>/<inst>.json. Scheduled by
# scripts/crontab in the scheduler service; safe to run by hand. Alerts on
# failure and pings JB_HEARTBEAT_URL after success (scripts/lib.sh).
set -eu

. "$(dirname "$0")/lib.sh"

fail() {
    alert_post "[$host] jct_prefill failed: $1. Resume: $(job_command sh jct_prefill.sh)" || :
    exit 1
}

log="$(mktemp)"
# ut only, per jb-15d: the prefill scope is UT's published-in journals.
if ! uv run --no-dev python jobs/harvest_jct_calculate.py --institution ut \
    >"$log" 2>&1; then
    fail "$(tail -n 5 "$log" | tr '\n' ' ')"
fi
tail -n 20 "$log"
rm -f "$log"
heartbeat
