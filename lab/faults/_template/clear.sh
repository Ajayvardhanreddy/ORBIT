#!/usr/bin/env bash
# Fault case CASE_ID: remove the cause.
#
# Leaves the symptom in place where that is the point of the case. In family F1 the node
# stays closed after the cause is gone, and that leftover state is what ORBIT is asked about.
# Idempotent: safe to run when the cause is already gone.
set -euo pipefail

# shellcheck source=lab/faults/lib.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/lib.sh"

die "this is the template. Copy the folder, then replace this line with the step that removes the cause."
