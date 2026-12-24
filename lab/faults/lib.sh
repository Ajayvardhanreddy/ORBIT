#!/usr/bin/env bash
# Shared helpers for fault scripts. Source it from a case script:
#
#   # shellcheck source=lab/faults/lib.sh
#   source "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/lib.sh"
#
# Rules for every fault script (docs/FAULT_LAB.md, section 5):
#   - idempotent: running it twice is safe
#   - every wait has a timeout and fails loudly
#   - progress goes to stderr, and stdout carries only what the runner reads
#   - never run as the orbit or orbit-exec user, never call ORBIT
#
# The helpers below work today and are tested in tests/test_lab_lib.py. The ones that need
# the lab (on_host, wait_node_state, cluster_is_clean) are written on Day 3.

set -euo pipefail

log() {
  printf '%s %s\n' "$(date -u +%H:%M:%SZ)" "$*" >&2
}

die() {
  log "FAIL: $*"
  exit 1
}

# require_env NAME...: stop unless every named variable is set and not empty.
require_env() {
  local name
  for name in "$@"; do
    [[ -n "${!name:-}" ]] || die "environment variable $name is not set"
  done
}

# retry_until SECONDS INTERVAL COMMAND...
# Run COMMAND until it succeeds. Give up, with status 1, once SECONDS have passed.
# date +%s counts whole seconds, so it gives up only when the second is past the deadline.
# That waits at least SECONDS from any start within a second, and at most about
# SECONDS + 1 + INTERVAL.
retry_until() {
  local limit="$1" interval="$2"
  shift 2
  local deadline=$(($(date +%s) + limit))
  until "$@"; do
    if (($(date +%s) > deadline)); then
      return 1
    fi
    sleep "$interval"
  done
}

# emit_bindings KEY VALUE [KEY VALUE ...]
# Print the run's bindings as one JSON object on stdout. This is the only thing inject.sh
# may print on stdout. Example: emit_bindings pinned_job "$job_id"
emit_bindings() {
  (($# % 2 == 0)) || die "emit_bindings needs pairs of key and value"
  python3 -c '
import json, sys
pairs = sys.argv[1:]
print(json.dumps(dict(zip(pairs[0::2], pairs[1::2])), sort_keys=True))
' "$@"
}

# on_host HOST COMMAND...: run a command on a lab host over SSH. Written on Day 3.
on_host() {
  die "on_host is not built yet. It arrives on Day 3 of docs/BUILD_PLAN.md."
}

# wait_node_state NODE PATTERN SECONDS: wait until the scheduler shows NODE in a state that
# matches PATTERN. Written on Day 3, from states seen on the lab.
wait_node_state() {
  die "wait_node_state is not built yet. It arrives on Day 3 of docs/BUILD_PLAN.md."
}

# cluster_is_clean: the preflight. Every node idle and in service, no jobs, no hook files,
# no extra firewall rules, the scheduler config equal to the committed one, and no failing
# episode of the case's target check on the bound node inside the flap window
# (docs/FAULT_LAB.md section 5.2). Written on Day 3.
cluster_is_clean() {
  die "cluster_is_clean is not built yet. It arrives on Day 3 of docs/BUILD_PLAN.md."
}
