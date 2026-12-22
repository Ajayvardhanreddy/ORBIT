#!/usr/bin/env bash
# Node health check. slurmd runs it as root every HealthCheckInterval (slurm.conf).
#
# Each run appends one JSON line to /var/log/slurm-healthcheck.log, which only root can
# write. rsyslog forwards that file to the controller under the tag slurm-healthcheck. A
# line sent with `logger -t slurm-healthcheck` by any other user is not forwarded.
# Known limit: a process on a compute node can still open TCP 514 to the controller itself
# and send a line for its own node. Only ubuntu, which has sudo, runs jobs on this lab.
# When a check fails, the node drains itself with the reason "[HC] <check>", checks joined
# by "; ".
# It never resumes a node. Returning a node to service is a separate decision
# (docs/DECISIONS.md D-19).
#
#   slurm-healthcheck.sh               run the checks, log the line, drain on failure
#   slurm-healthcheck.sh --check-only  run the checks and print the line. No scontrol,
#                                      no log line. Used by orbit-probe.
#
# Root and orbit-probe get the same result (D-25) for every fault in the fault lab: no check
# reads a file that needs root, and the write test uses a unique name that is removed on
# exit. One known exception: root ignores permission bits, so a /tmp made unwritable by mode
# alone fails only for orbit-probe. The fault lab breaks /tmp in ways that stop root too.
#
# Exit status: 0 when every check passes, 1 when one fails, 2 on a usage error.
set -euo pipefail

FORCE_FAIL_FILE=/tmp/slurm-force-fail
ROOT_DISK_LIMIT_PCT=90
SCONTROL=/usr/bin/scontrol
LOG_FILE=/var/log/slurm-healthcheck.log

mode=run
case "${1:-}" in
    "") ;;
    --check-only) mode=check_only ;;
    *)
        echo "usage: slurm-healthcheck.sh [--check-only]" >&2
        exit 2
        ;;
esac

now_ms() {
    local ns
    ns="$(date +%s%N)"
    if [[ "$ns" == *N ]]; then
        # date without %N support (not GNU). Whole seconds are enough there.
        echo $(($(date +%s) * 1000))
    else
        echo $((ns / 1000000))
    fi
}

started_ms="$(now_ms)"
# Epoch seconds when the run started. It makes every line unique, so rsyslog never folds two
# runs into one, and it gives the node's own log a time for each run.
started_s=$((started_ms / 1000))
node="$(hostname -s)"
probe_file=""
trap 'if [[ -n "$probe_file" ]]; then rm -f "$probe_file"; fi' EXIT

checks_json=()
failed=()

# record NAME OK DETAIL. Names and details are fixed text written in this file, so they
# need no JSON escaping beyond what is here.
record() {
    checks_json+=("{\"name\": \"$1\", \"ok\": $2, \"detail\": \"$3\"}")
    if [[ "$2" == false ]]; then
        failed+=("$1")
    fi
}

# Test hook: a fault is simulated by creating this file.
if [[ -e "$FORCE_FAIL_FILE" ]]; then
    record forced_failure false "test hook file is present"
else
    record forced_failure true "test hook file is absent"
fi

root_used_pct="$(df -P / | awk 'NR == 2 { sub("%", "", $5); print $5 }')"
if [[ ! "$root_used_pct" =~ ^[0-9]+$ ]]; then
    record root_disk_full false "could not read root disk usage"
elif ((root_used_pct >= ROOT_DISK_LIMIT_PCT)); then
    record root_disk_full false "root disk at ${root_used_pct}%, limit ${ROOT_DISK_LIMIT_PCT}%"
else
    record root_disk_full true "root disk at ${root_used_pct}%, limit ${ROOT_DISK_LIMIT_PCT}%"
fi

if probe_file="$(mktemp /tmp/slurm-healthcheck.XXXXXX 2>/dev/null)"; then
    rm -f "$probe_file"
    probe_file=""
    record tmp_not_writable true "a file was created in /tmp"
else
    probe_file=""
    record tmp_not_writable false "no file could be created in /tmp"
fi

ok=true
action=none
if ((${#failed[@]} > 0)); then
    ok=false
    if [[ "$mode" == run ]]; then
        action=drain
    fi
fi

duration_ms=$(($(now_ms) - started_ms))
joined=""
for item in "${checks_json[@]}"; do
    joined+="${joined:+, }$item"
done
line="{\"node\": \"$node\", \"ts\": $started_s, \"ok\": $ok, \"checks\": [$joined], \"action\": \"$action\", \"duration_ms\": $duration_ms}"

if [[ "$mode" == check_only ]]; then
    echo "$line"
else
    # Drain first, so a node with a failed check is closed even if the log cannot be written.
    if [[ "$action" == drain ]]; then
        reason="[HC]"
        separator=" "
        for name in "${failed[@]}"; do
            reason+="$separator$name"
            separator="; "
        done
        "$SCONTROL" update NodeName="$node" State=DRAIN Reason="$reason"
    fi
    printf '%s\n' "$line" >>"$LOG_FILE"
fi

if [[ "$ok" == true ]]; then
    exit 0
fi
exit 1
