#!/usr/bin/env bash
# Run from the laptop after the farm is up: farm/scripts/check-secret-not-logged.sh
#
# Checks that no farm host has a copy of its MUNGE key in its logs (Day 1 acceptance, D-22).
# The orbit user is in group adm, which can read these logs, so a copy there would be a leak.
#
# secret-scan.py goes to each host on standard input and runs there as root. The key is read
# on the host, compared in memory and never leaves it. Only counts come back:
# "<log> raw=N base64=N hex=N". The script exits 1 if any host has a copy, 2 if a log could
# not be read, and 0 when every count is zero.
set -euo pipefail

cd "$(dirname "$0")/.."
TERRAFORM_DIR=infra/terraform
SSH_KEY="${SSH_KEY:-$HOME/.ssh/slurm-lab}"
KNOWN_HOSTS="${XDG_STATE_HOME:-$HOME/.local/state}/orbit/farm_known_hosts"
SCAN=scripts/secret-scan.py
MUNGE_KEY=/etc/munge/munge.key
LOGS="/var/log/cloud-init-output.log /var/log/cloud-init.log /var/log/syslog"

controller="$(terraform -chdir="$TERRAFORM_DIR" output -raw controller_public_ip)"
compute_lines="$(terraform -chdir="$TERRAFORM_DIR" output -json compute_public_ips |
    python3 -c 'import json, sys; [print(name, ip) for name, ip in sorted(json.load(sys.stdin).items())]')"

worst=0
while read -r name ip; do
    status=0
    # The remote command is fixed text built from the constants above.
    # shellcheck disable=SC2029
    ssh -i "$SSH_KEY" -o BatchMode=yes -o ConnectTimeout=10 -o StrictHostKeyChecking=yes \
        -o UserKnownHostsFile="$KNOWN_HOSTS" "ubuntu@$ip" \
        "sudo python3 -I - $MUNGE_KEY $LOGS --journal" < "$SCAN" |
        sed "s|^|$name: |" || status=$?
    if ((status == 1)); then
        worst=1
    elif ((status != 0 && worst == 0)); then
        worst=2
    fi
done <<<"controller $controller
$compute_lines"

case "$worst" in
    0) echo "check-secret-not-logged: no copy of the MUNGE key in any log on any host" ;;
    1) echo "check-secret-not-logged: a copy of the MUNGE key was found, see the counts above" >&2 ;;
    *) echo "check-secret-not-logged: a log could not be read, so the check is incomplete" >&2 ;;
esac
exit "$worst"
