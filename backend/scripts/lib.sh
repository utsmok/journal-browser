# shellcheck shell=sh
# Shared helpers for the scheduled jobs: refresh_wave.sh, source_wave.sh,
# backup.sh and run_scheduler.sh source this file. POSIX sh on purpose: the
# waves run under bash, backup.sh and the scheduler entrypoint under dash.
#
# Failure alerts. With JB_ALERT_WEBHOOK_URL set (a Slack or Mattermost
# incoming webhook), a job that fails POSTs one JSON message,
# {"text": "..."}: which host, which job, which stage failed, and the
# command that resumes it. Without the variable the alert is the log line
# alone.
#
# Success heartbeat. With a job-specific JB_HEARTBEAT_*_URL or the fallback
# JB_HEARTBEAT_URL set, a job that ends well sends one GET, as a
# healthchecks.io check expects.
#
# Wave record. A wave writes the stages it runs to landing/waves/<wave>.state
# and removes the file when it exits. A wave killed by SIGKILL or the OOM
# killer cannot, so the next scheduler or wave start reports the leftover
# (report_dead_waves). The file's resume field names the --from that reruns
# every stage not yet done. While it runs, the wave holds an flock on
# landing/waves/<wave>.lock: that tells a wave that still runs elsewhere
# from a dead one, and stops a second copy of the same wave.
# wait_for_waves additionally keeps the two waves, the nightly backup and
# the compose enrich phase from running on top of each other.
# Compose bind-mounts the landing directory into every service that runs
# jobs, so all containers see the same files.

_jb_root="$(cd "$(dirname "$0")/.." && pwd)"
JB_WAVE_DIR="${JB_LANDING_DIR:-$_jb_root/landing}/waves"
host="${JB_ALERT_HOST:-$(hostname 2> /dev/null || echo unknown)}"

alert_post() {
    # $1: message. Logs it, and POSTs it when JB_ALERT_WEBHOOK_URL is set.
    # Returns 1 only when a configured post failed.
    echo "alert: $1"
    [ -n "${JB_ALERT_WEBHOOK_URL:-}" ] || return 0
    body="$(printf '%s' "$1" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g' | tr '\n\r\t' '   ')"
    if ! curl -fsS --max-time 15 -X POST -H 'Content-Type: application/json' \
        --data "{\"text\": \"$body\"}" "$JB_ALERT_WEBHOOK_URL" > /dev/null 2>&1; then
        echo "alert: could not post to JB_ALERT_WEBHOOK_URL" >&2
        return 1
    fi
    return 0
}

heartbeat() {
    # $1: optional per-job URL overriding JB_HEARTBEAT_URL.
    # One GET after a job ended well (a healthchecks.io dead-man's switch).
    hb_url="${1:-${JB_HEARTBEAT_URL:-}}"
    if [ -n "$hb_url" ]; then
        curl -fsS --max-time 10 --retry 3 "$hb_url" > /dev/null 2>&1 ||
            echo "heartbeat: could not reach heartbeat URL" >&2
    fi
    return 0
}

job_command() {
    # $1 interpreter, $2 script, $3 stage (may be empty): the command that
    # reruns the job by hand, from the repository root. The waves need bash,
    # not sh: they use arrays.
    if [ "$_jb_root" = /app ]; then
        prefix="docker compose run --rm --entrypoint /bin/$1 scheduler /app/scripts/"
    else
        prefix="$1 scripts/"
    fi
    echo "$prefix$2${3:+ --from $3}"
}

_field() {
    # $1 state file, $2 key: its value, or empty.
    sed -n "s/^$2=//p" "$1" 2> /dev/null | head -n 1
}

_wave_alive() {
    # $1 wave. Exit 0 while a live process holds its lock.
    [ -e "$JB_WAVE_DIR/$1.lock" ] && ! flock -n "$JB_WAVE_DIR/$1.lock" true 2> /dev/null
}

wait_for_waves() {
    # $1 this wave, $2..: the waves that must not overlap it. While one
    # holds its lock, sleep JB_WAVE_POLL_SECONDS (default 60) and say so
    # once per wave; after JB_WAVE_WAIT_SECONDS (default 43200) alert once
    # and start anyway, so a wedged wave cannot stall the schedule for
    # good. The bound covers a normal weekly wave, whose author sweep
    # alone takes about eight hours on live, so the Monday 01:30 nightly
    # wave queues up behind it instead of barging in. wave_begin calls
    # this before taking its own lock, and the compose enrich phase calls
    # it directly, so the nightly wave, the weekly wave and a fresh
    # install's enrichment queue up instead of running on top of each
    # other (2026-12-01: a hand-resumed weekly wave ran inside the
    # nightly one for hours).
    [ $# -ge 2 ] || return 0
    self="$1"
    shift
    limit="${JB_WAVE_WAIT_SECONDS:-43200}"
    since="$(date +%s)"
    said=""
    while :; do
        other=""
        for wave in "$@"; do
            if _wave_alive "$wave"; then
                other="$wave"
                break
            fi
        done
        if [ -z "$other" ]; then
            return 0
        fi
        # The enrich phase records no state file; an empty stage is fine.
        stage=""
        if [ -e "$JB_WAVE_DIR/$other.state" ]; then
            stage="$(_field "$JB_WAVE_DIR/$other.state" stage)"
        fi
        if [ "$(($(date +%s) - since))" -ge "$limit" ]; then
            echo "$self: waited ${limit}s for $other (stage ${stage:-none}); starting anyway"
            alert_post "[$host] $self waited ${limit}s for $other (stage ${stage:-none}); starting anyway" || :
            return 0
        fi
        case " $said " in
            *" $other "*) : ;;
            *)
                said="$said $other"
                echo "$self: waiting for $other (stage ${stage:-none})"
                ;;
        esac
        sleep "${JB_WAVE_POLL_SECONDS:-60}"
    done
}

report_dead_waves() {
    # Report every wave killed before it could exit, once: the leftover
    # state file is the record, and goes away with the delivered report.
    # The resume stage is the first stage that failed, when any; else the
    # stage that was running.
    # $1: a wave to leave alone.
    for state in "$JB_WAVE_DIR"/*.state; do
        [ -e "$state" ] || continue
        wave="${state##*/}"
        wave="${wave%.state}"
        [ "$wave" != "${1:-}" ] || continue
        _wave_alive "$wave" && continue
        failed="$(_field "$state" failed)"
        stage="$(_field "$state" resume)"
        [ -n "$stage" ] || stage="${failed%% *}"
        [ -n "$stage" ] || stage="$(_field "$state" stage)"
        stage="${stage%% *}"
        message="[$host] $wave was stopped before it finished and is not running."
        [ -z "$failed" ] || message="$message Failed stages: $failed."
        message="$message Last stage: $(_field "$state" stage) (since $(_field "$state" since))."
        if alert_post "$message Resume: $(job_command bash "$wave.sh" "$stage")"; then
            rm -f "$state"
        fi
    done
    return 0
}

wave_begin() {
    # $1 wave name, $2 "resume" when the operator passed --from. Reports
    # waves killed earlier, refuses to start while another copy runs, then
    # arms the exit trap. A leftover of a resumed wave is not reported: the
    # operator is already acting on it. Before its own lock, it waits out
    # the waves it must not overlap (wait_for_waves).
    WAVE="$1"
    WAVE_STAGE=""
    WAVE_SINCE=""
    WAVE_FAILED=""
    WAVE_SKIPPED=""
    WAVE_REPORTED=""
    WAVE_RESUME=""
    mkdir -p "$JB_WAVE_DIR" 2> /dev/null
    case "$WAVE" in
        refresh_wave) wait_for_waves "$WAVE" source_wave backup enrich ;;
        source_wave) wait_for_waves "$WAVE" refresh_wave backup enrich ;;
    esac
    if ! exec 9> "$JB_WAVE_DIR/$WAVE.lock"; then
        echo "$WAVE: cannot write $JB_WAVE_DIR" >&2
        alert_post "[$host] $WAVE could not start: $JB_WAVE_DIR is not writable" || :
        exit 1
    fi
    if [ "${2:-}" = resume ]; then
        report_dead_waves "$WAVE"
    else
        report_dead_waves
    fi
    if ! flock -n 9; then
        other="$(_field "$JB_WAVE_DIR/$WAVE.state" stage)"
        echo "$WAVE: another copy is still running (stage ${other:-none}); not starting a second one" >&2
        alert_post "[$host] $WAVE did not start: another copy is still running at stage ${other:-none}" || :
        exit 1
    fi
    rm -f "$JB_WAVE_DIR/$WAVE.state"
    wave_stage ""
    trap _wave_exit EXIT
}

usage_error() {
    # $1 wave, $2 message. Exit 2 for a wrong command line; that is not an
    # outage, so WAVE_USAGE_ERROR keeps the exit trap from alerting it.
    WAVE_USAGE_ERROR=1
    echo "$1: $2" >&2
    exit 2
}

wave_stage() {
    # $1: the stages now running, space-separated ("" = none yet).
    WAVE_STAGE="$1"
    WAVE_SINCE="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    wave_state
}

wave_state() {
    # Rewrite the wave's state file: what runs, since when, what failed,
    # and the --from stage that resumes it.
    printf 'stage=%s\nsince=%s\nfailed=%s\nresume=%s\n' \
        "$WAVE_STAGE" "$WAVE_SINCE" "$WAVE_FAILED" "$WAVE_RESUME" \
        > "$JB_WAVE_DIR/$WAVE.state.tmp" \
        && mv -f "$JB_WAVE_DIR/$WAVE.state.tmp" "$JB_WAVE_DIR/$WAVE.state" \
        || echo "$WAVE: could not update $JB_WAVE_DIR/$WAVE.state" >&2
}

wave_fail() {
    # $1: a stage that exited non-zero. The wave keeps going after it; the
    # stages that need its output are skipped. The first failure posts the
    # alert; later failures only log, unless that post failed too.
    WAVE_FAILED="${WAVE_FAILED:+$WAVE_FAILED }$1"
    echo "$WAVE: $1 failed"
    wave_state
    if [ -z "$WAVE_REPORTED" ]; then
        alert_post "[$host] $WAVE failed at stage $1. The wave keeps running; stages that need its output are skipped. Resume when it ends: $(job_command bash "$WAVE.sh" "${WAVE_RESUME:-$1}")" &&
            WAVE_REPORTED=1
    fi
    return 0
}

_wave_exit() {
    # Exit trap. A non-zero end that wave_fail did not report means the
    # wave failed to start, was killed or broke between stages. The state
    # file goes away once the report is out; if the post failed it stays,
    # and the next scheduler start reports the wave again.
    status=$?
    trap - EXIT
    keep_state=""
    if [ "$status" -ne 0 ] && [ -z "$WAVE_REPORTED" ] && [ -z "${WAVE_USAGE_ERROR:-}" ]; then
        WAVE_REPORTED=1
        if [ -n "$WAVE_FAILED" ]; then
            message="[$host] $WAVE ended with exit status $status; failed stages: $WAVE_FAILED."
        else
            message="[$host] $WAVE stopped with exit status $status while running ${WAVE_STAGE:-no stage} and is not running."
        fi
        stage="${WAVE_RESUME:-${WAVE_FAILED%% *}}"
        stage="${stage:-${WAVE_STAGE%% *}}"
        alert_post "$message Resume: $(job_command bash "$WAVE.sh" "$stage")" || keep_state=1
    fi
    [ -n "$keep_state" ] || rm -f "$JB_WAVE_DIR/$WAVE.state"
    if [ "$status" -eq 0 ]; then
        case "${WAVE:-}" in
            refresh_wave) heartbeat "${JB_HEARTBEAT_REFRESH_URL:-}" ;;
            source_wave) heartbeat "${JB_HEARTBEAT_SOURCE_URL:-}" ;;
            *) heartbeat ;;
        esac
    fi
    exit "$status"
}

wave_skip() {
    # $1: a stage skipped because a stage it reads failed or was skipped.
    WAVE_SKIPPED="${WAVE_SKIPPED:+$WAVE_SKIPPED }$1"
}

wave_run() {
    # $@: extra jobs/wave_dag.py arguments (--from STAGE). Runs the wave's
    # stage graph and records the events the runner writes to fd 3: the
    # running stages in the state file, failures through wave_fail, skips
    # through wave_skip, and the resume stage. Bash only: lastpipe keeps
    # the loop, and so the variables it sets, in this shell. Returns the
    # runner's exit status (pipefail): 0, 1 when a stage failed or was
    # skipped, 2 for a bad command line.
    shopt -s lastpipe
    exec 4>&1
    local rc=0
    uv run --no-dev python jobs/wave_dag.py "$WAVE" "$@" 3>&1 1>&4 4>&- |
        while read -r event name rest; do
            case "$event" in
                start) wave_stage "${WAVE_STAGE:+$WAVE_STAGE }$name" ;;
                ok | fail)
                    left=""
                    for r in $WAVE_STAGE; do
                        [ "$r" = "$name" ] || left="${left:+$left }$r"
                    done
                    WAVE_STAGE="$left"
                    if [ "$event" = fail ]; then wave_fail "$name"; else wave_state; fi
                    ;;
                skip)
                    echo "$WAVE: skipping $name (needs $rest)"
                    wave_skip "$name"
                    ;;
                resume)
                    WAVE_RESUME="$name"
                    [ "$name" != - ] || WAVE_RESUME=""
                    wave_state
                    ;;
            esac
        done || rc=$?
    exec 4>&-
    return "$rc"
}

reap_orphans() {
    # Fail the harvest_runs rows a killed job left 'running' (the job
    # prints one line per row) and alert about them. Never fatal: run from
    # the backend root, where the job module lives.
    if ! out="$(timeout 300 uv run --no-dev python jobs/reap_orphaned_runs.py)"; then
        echo "reaper: could not check for orphaned harvest runs" >&2
        return 0
    fi
    [ -n "$out" ] || return 0
    echo "reaper: marked failed as orphaned:"
    echo "$out"
    # No `read` here: the joined line has no trailing newline, so `read`
    # returns 1, and under the waves' `set -e` that ended the whole wave.
    runs="$(printf '%s\n' "$out" | tr '\n' ';')"
    alert_post "[$host] harvest runs left 'running' by a killed process are now marked failed: $runs" || :
    return 0
}
