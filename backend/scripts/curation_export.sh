#!/bin/sh
# Nightly export of the data that people made by hand: curated deals,
# overrides, identity decisions, doc edits, and literature mapper projects
# (jobs/curation_bundle.py). A harvest cannot rebuild these, and the full
# backup keeps few archives. Writes $JB_BACKUP_DIR/curation/, keeps the
# newest 30 files. Read-only on the database, so it does not wait for a
# running wave. Scheduled by scripts/crontab; safe to run by hand. Restore
# steps: DEPLOYMENT.md, section "Backups and restore".
set -eu

. "$(dirname "$0")/lib.sh"

# A mapper project id in the file gives access to the project.
umask 077
dir="${JB_BACKUP_DIR:-/backups}/curation"
mkdir -p "$dir"
out="$dir/curation-$(date -u +%Y%m%d-%H%M%S).json.gz"
tmp="$dir/.partial.json.gz"

fail() {
    rm -f "$tmp"
    alert_post "[$host] curation export failed: $1. Resume: $(job_command sh curation_export.sh)" || :
    exit 1
}

cd "$_jb_root"
uv run --no-dev python jobs/curation_bundle.py export --out "$tmp" || fail "the export exited $?"
gzip -t "$tmp" || fail "gzip cannot read the file back"
mv "$tmp" "$out"
echo "curation_export: ok ($out, $(du -h "$out" | cut -f1))"

ls -1t "$dir"/curation-*.json.gz | tail -n +31 | while IFS= read -r old; do
    rm -f -- "$old"
done
