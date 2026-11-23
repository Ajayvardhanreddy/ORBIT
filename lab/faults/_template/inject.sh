#!/usr/bin/env bash
# Fault case CASE_ID: one line that says what this injects.
#
# Starts the fault and waits until the scheduler shows the symptom named in truth.json.
# Prints the run's bindings as one JSON object on stdout, and nothing else there.
# Idempotent: running it twice leaves one fault, not two.
set -euo pipefail

# shellcheck source=lab/faults/lib.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/lib.sh"

die "this is the template. Copy the folder, then replace this line with the injection."

# Shape of a finished script:
#
#   log "creating the hook file on compute-01"
#   on_host compute-01 sudo touch /tmp/slurm-force-fail
#   wait_node_state compute-01 'DRAIN' 90 || die "compute-01 did not drain within 90 seconds"
#   job_id="$(on_host controller sbatch --parsable -w compute-01 jobs/hello.sbatch)"
#   emit_bindings pinned_job "$job_id"
