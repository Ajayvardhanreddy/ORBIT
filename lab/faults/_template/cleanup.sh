#!/usr/bin/env bash
# Fault case CASE_ID: return the cluster to clean.
#
# Must work from every state: before injection, half-way through it, after clear.sh, and
# after ORBIT has acted. Ends by running the preflight, so a run never leaves a mess for
# the next one.
set -euo pipefail

# shellcheck source=lab/faults/lib.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/lib.sh"

die "this is the template. Copy the folder, then replace this line with the cleanup, ending in cluster_is_clean."
