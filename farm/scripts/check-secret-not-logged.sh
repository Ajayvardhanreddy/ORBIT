#!/usr/bin/env bash
# Run from the laptop after the farm is up: farm/scripts/check-secret-not-logged.sh
#
# Checks that no farm host has a copy of its MUNGE key in its logs (Day 1 acceptance, D-22).
# The orbit user is in group adm, which can read these logs, so a copy there would be a leak.
#
# secret-scan.py goes to each host on standard input and runs there as root. The key is read
# on the host, compared in memory and never leaves it. It scans everything under /var/log,
# rotated .gz files included, and the whole journal with every field. Only counts come back.
#
# Exit 0: every host scanned clean. 1: a copy was found on some host. 2: the check is
# incomplete, because a host, a log or sudo could not be reached or the scan failed.
#
#   --self-test  scans the key's own folder instead, where the key must be found. It proves
#                the scan works on each host. Exit 0 only if every host finds it.
set -euo pipefail

cd "$(dirname "$0")/.."
TERRAFORM_DIR=infra/terraform
SSH_KEY="${SSH_KEY:-$HOME/.ssh/slurm-lab}"
KNOWN_HOSTS="${XDG_STATE_HOME:-$HOME/.local/state}/orbit/farm_known_hosts"
SCAN=scripts/secret-scan.py
MUNGE_KEY=/etc/munge/munge.key
SCAN_FOUND=3
TARGETS="/var/log --journal"
self_test=no
case "${1:-}" in
    "") ;;
    --self-test)
        self_test=yes
        TARGETS="$(dirname "$MUNGE_KEY")"
        ;;
    *)
        echo "usage: check-secret-not-logged.sh [--self-test]" >&2
        exit 2
        ;;
esac

controller="$(terraform -chdir="$TERRAFORM_DIR" output -raw controller_public_ip)"
compute_lines="$(terraform -chdir="$TERRAFORM_DIR" output -json compute_public_ips |
    python3 -c 'import json, sys; [print(name, ip) for name, ip in sorted(json.load(sys.stdin).items())]')"
if [ -z "$controller" ] || [ -z "$compute_lines" ]; then
    echo "check-secret-not-logged: terraform output has no farm addresses" >&2
    exit 2
fi

found=no
missed=no
incomplete=no
while read -r name ip; do
    status=0
    # The remote command is fixed text built from the constants above. sudo -n fails instead
    # of waiting for a password, and that failure counts as incomplete, never as found.
    # shellcheck disable=SC2029
    ssh -i "$SSH_KEY" -o BatchMode=yes -o ConnectTimeout=10 -o StrictHostKeyChecking=yes \
        -o UserKnownHostsFile="$KNOWN_HOSTS" "ubuntu@$ip" \
        "sudo -n python3 -I - $MUNGE_KEY $TARGETS" < "$SCAN" |
        while IFS= read -r line; do printf '%s: %s\n' "$name" "$line"; done || status=$?
    if ((status == SCAN_FOUND)); then
        found=yes
    elif ((status == 0)) && [ "$self_test" = yes ]; then
        missed=yes
        echo "$name: self-test did not find the key"
    elif ((status != 0)); then
        incomplete=yes
        echo "$name: scan did not finish cleanly (exit $status)"
    fi
done <<<"controller $controller
$compute_lines"

if [ "$self_test" = yes ]; then
    if [ "$missed" = no ] && [ "$incomplete" = no ]; then
        echo "check-secret-not-logged: self-test passed, every host found its key"
        exit 0
    fi
    echo "check-secret-not-logged: self-test failed, the scan cannot be trusted" >&2
    exit 2
elif [ "$found" = yes ]; then
    echo "check-secret-not-logged: a copy of the MUNGE key was found, see the counts above" >&2
    exit 1
elif [ "$incomplete" = yes ]; then
    echo "check-secret-not-logged: the check is incomplete, see the hosts above" >&2
    exit 2
fi
echo "check-secret-not-logged: no copy of the MUNGE key in any log on any host"
