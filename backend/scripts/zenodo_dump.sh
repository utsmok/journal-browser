#!/bin/sh
# Monthly CC BY-SA 4.0 dump on Zenodo (ECO-8): re-checks the discrepancy list
# against the stored source records (jobs/verify_discrepancies.py), writes
# the dated Parquet dump (jobs/export_dumps.py), and publishes it as the
# next version of the Zenodo record (jobs/publish_dumps_zenodo.py). Waits
# for a running wave so the dump never catches a half-fused journal table.
# Without JB_ZENODO_CLIENT_ID the dump is written but not uploaded.
# Scheduled by scripts/crontab in the scheduler service; safe to run by
# hand. Alerts on failure and pings JB_HEARTBEAT_URL after success
# (scripts/lib.sh).
set -eu

. "$(dirname "$0")/lib.sh"

fail() {
    alert_post "[$host] zenodo_dump failed at $1: $2. Resume: $(job_command sh zenodo_dump.sh)" || :
    exit 1
}

cd "$_jb_root"
wait_for_waves zenodo_dump refresh_wave source_wave enrich

log="$(mktemp)"
for job in verify_discrepancies export_dumps publish_dumps_zenodo; do
    if [ "$job" = publish_dumps_zenodo ] && [ -z "${JB_ZENODO_CLIENT_ID:-}" ]; then
        echo "zenodo_dump: JB_ZENODO_CLIENT_ID is not set; the dump is not uploaded"
        break
    fi
    if ! uv run --no-dev python "jobs/$job.py" >"$log" 2>&1; then
        fail "$job" "$(tail -n 5 "$log" | tr '\n' ' ')"
    fi
    tail -n 5 "$log"
done
rm -f "$log"
heartbeat
