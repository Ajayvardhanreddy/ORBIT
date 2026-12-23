#!/usr/bin/env bash
# Run from the laptop after `terraform apply`. `make farm-up` runs it for you.
#
# The controller makes the farm's secrets at first boot (docs/DECISIONS.md D-22). This
# script carries what the compute nodes need from it, over SSH:
#
#   1. waits for cloud-init to finish on every host,
#   2. copies the MUNGE key from the controller to each compute node whose key differs,
#      on standard input from one SSH session into the other,
#   3. installs the controller's probe public key for orbit-probe, behind its forced command,
#   4. gives the orbit user on the controller the compute nodes' host keys,
#   5. starts munge and slurmd on the compute nodes, restarting them after a new key.
#
# The key never touches the laptop's disk, a shell variable, a command line or the screen.
# Only SHA-256 hashes are compared and printed. Running it again changes nothing that is
# already right, and a rebuilt controller (a new key) leads to a fresh copy everywhere.
#
#   farm/scripts/distribute-secrets.sh                 the normal run
#   farm/scripts/distribute-secrets.sh --forget-hosts  after a rebuild reused an address
#
# Known limit: the first connection to a new address trusts the host key it is shown
# (StrictHostKeyChecking=accept-new), and the MUNGE key then travels over that connection.
# On this lab the path is the public internet to AWS. A real site pins host keys first.
#
# SSH_KEY names the login key. The default is the farm's, ~/.ssh/slurm-lab.
set -euo pipefail

cd "$(dirname "$0")/.."
TERRAFORM_DIR=infra/terraform
SSH_KEY="${SSH_KEY:-$HOME/.ssh/slurm-lab}"
KNOWN_HOSTS="${XDG_STATE_HOME:-$HOME/.local/state}/orbit/farm_known_hosts"
MUNGE_KEY=/etc/munge/munge.key
PROBE_PUBLIC_KEY=/etc/orbit/probe_key.pub
PROBE_AUTHORIZED_KEYS=/home/orbit-probe/.ssh/authorized_keys
ORBIT_KNOWN_HOSTS=/var/lib/orbit-agent/known_hosts
PROBE_OPTIONS='restrict,command="/usr/local/sbin/orbit-probe"'
CLOUD_INIT_WAIT_S=900
# A new instance refuses SSH until it has booted. The relay retries for this long.
SSH_WAIT_S="${SSH_WAIT_S:-300}"
SSH_RETRY_INTERVAL_S="${SSH_RETRY_INTERVAL_S:-5}"

forget_hosts=no
case "${1:-}" in
    "") ;;
    --forget-hosts) forget_hosts=yes ;;
    *)
        echo "usage: distribute-secrets.sh [--forget-hosts]" >&2
        exit 2
        ;;
esac

say() { echo "distribute-secrets: $*"; }
fail() {
    echo "distribute-secrets: $*" >&2
    exit 1
}

# The remote commands below are fixed text built from the constants above, so they are
# meant to expand on this side.
# shellcheck disable=SC2029

ssh_to() {
    ssh -i "$SSH_KEY" -o BatchMode=yes -o ConnectTimeout=10 \
        -o StrictHostKeyChecking=accept-new -o UserKnownHostsFile="$KNOWN_HOSTS" "$@"
}

# on HOST COMMAND: run a fixed command on a farm host as ubuntu, with no standard input.
on() {
    local host="$1"
    shift
    ssh_to -n "ubuntu@$host" "$@"
}

# feed HOST COMMAND: the same, with this script's standard input passed through.
feed() {
    local host="$1"
    shift
    ssh_to "ubuntu@$host" "$@"
}

say "reading host addresses from terraform output"
controller="$(terraform -chdir="$TERRAFORM_DIR" output -raw controller_public_ip)"
compute_lines="$(terraform -chdir="$TERRAFORM_DIR" output -json compute_public_ips |
    python3 -c 'import json, sys; [print(name, ip) for name, ip in sorted(json.load(sys.stdin).items())]')"
[ -n "$controller" ] && [ -n "$compute_lines" ] || fail "terraform output has no farm addresses"

mkdir -p "$(dirname "$KNOWN_HOSTS")"
touch "$KNOWN_HOSTS"
if [ "$forget_hosts" = yes ]; then
    while read -r _ ip; do ssh-keygen -q -R "$ip" -f "$KNOWN_HOSTS" >/dev/null 2>&1 || true; done \
        <<<"controller $controller
$compute_lines"
    rm -f "$KNOWN_HOSTS.old"
fi

# wait_for_ssh NAME HOST: retry until the host answers over SSH. A changed host key is not
# fixed by waiting, so that stops the script at once.
wait_for_ssh() {
    local name="$1" host="$2" error status deadline=$((SECONDS + SSH_WAIT_S))
    while :; do
        status=0
        error="$(on "$host" true 2>&1 >/dev/null)" || status=$?
        # 255 is ssh's own failure. Any other status means the host answered.
        [ "$status" -ne 255 ] && return 0
        case "$error" in
            *"Host key verification failed"* | *"REMOTE HOST IDENTIFICATION HAS CHANGED"*)
                fail "$name: SSH failed. If the host was rebuilt on a reused address, run with --forget-hosts."
                ;;
        esac
        ((SECONDS < deadline)) || fail "$name: no SSH after $SSH_WAIT_S s: $error"
        sleep "$SSH_RETRY_INTERVAL_S"
    done
}

say "waiting for cloud-init on every host (up to $CLOUD_INIT_WAIT_S s each)"
while read -r name ip; do
    wait_for_ssh "$name" "$ip"
    status=0
    on "$ip" sudo timeout "$CLOUD_INIT_WAIT_S" cloud-init status --wait >/dev/null || status=$?
    case "$status" in
        0) say "$name: cloud-init done" ;;
        2) say "$name: cloud-init done with recoverable errors, see /var/log/cloud-init.log" ;;
        255) fail "$name: SSH failed. If the host was rebuilt on a reused address, run with --forget-hosts." ;;
        *) fail "$name: cloud-init failed (status $status). Read /var/log/cloud-init-output.log on it." ;;
    esac
done <<<"controller $controller
$compute_lines"

key_hash() {
    on "$1" "sudo sha256sum $MUNGE_KEY 2>/dev/null | cut -d' ' -f1" || true
}

controller_hash="$(key_hash "$controller")"
[ ${#controller_hash} -eq 64 ] || fail "controller: no MUNGE key at $MUNGE_KEY"
say "controller: MUNGE key sha256 $controller_hash"

# Exactly one ed25519 key and nothing else. A second line would become a second key in
# authorized_keys, with no forced command. The comment is dropped.
probe_key="$(on "$controller" sudo cat "$PROBE_PUBLIC_KEY")"
probe_key_pattern='^(ssh-ed25519 [A-Za-z0-9+/]+={0,2})( [ -~]*)?$'
if [[ "$probe_key" == *$'\n'* ]] || ! [[ "$probe_key" =~ $probe_key_pattern ]]; then
    fail "controller: $PROBE_PUBLIC_KEY is not exactly one ed25519 public key"
fi
probe_line="$PROBE_OPTIONS ${BASH_REMATCH[1]}"

orbit_known_hosts=""
while read -r name ip; do
    if [ "$(key_hash "$ip")" != "$controller_hash" ]; then
        say "$name: copying the MUNGE key"
        on "$controller" sudo cat "$MUNGE_KEY" |
            feed "$ip" "sudo sh -c 'umask 077; cat > $MUNGE_KEY.new && chown munge:munge $MUNGE_KEY.new && chmod 0400 $MUNGE_KEY.new && mv $MUNGE_KEY.new $MUNGE_KEY'"
        [ "$(key_hash "$ip")" = "$controller_hash" ] || fail "$name: the MUNGE key hash does not match after the copy"
        on "$ip" sudo systemctl restart munge
        on "$ip" sudo systemctl restart slurmd
    else
        on "$ip" sudo systemctl start munge slurmd
    fi
    say "$name: MUNGE key sha256 matches the controller"

    printf '%s\n' "$probe_line" |
        feed "$ip" "sudo sh -c 'cat > $PROBE_AUTHORIZED_KEYS.new && chown root:root $PROBE_AUTHORIZED_KEYS.new && chmod 0644 $PROBE_AUTHORIZED_KEYS.new && mv $PROBE_AUTHORIZED_KEYS.new $PROBE_AUTHORIZED_KEYS'"
    say "$name: probe key installed for orbit-probe"

    host_key="$(on "$ip" cat /etc/ssh/ssh_host_ed25519_key.pub | cut -d' ' -f1-2)"
    [[ "$host_key" == ssh-ed25519\ * ]] || fail "$name: no ed25519 host key"
    private_ip="$(on "$ip" hostname -I | cut -d' ' -f1)"
    orbit_known_hosts+="$name,$private_ip $host_key"$'\n'
done <<<"$compute_lines"

printf '%s' "$orbit_known_hosts" |
    feed "$controller" "sudo sh -c 'cat > $ORBIT_KNOWN_HOSTS.new && chown orbit:orbit $ORBIT_KNOWN_HOSTS.new && chmod 0644 $ORBIT_KNOWN_HOSTS.new && mv $ORBIT_KNOWN_HOSTS.new $ORBIT_KNOWN_HOSTS'"
say "controller: compute host keys installed for orbit"

say "done"
