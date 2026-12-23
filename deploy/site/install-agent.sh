#!/usr/bin/env bash
# Installs or updates orbit-agent on a scheduler admin host. Runs as root, from a copy of
# the repository. make agent-deploy sends that copy (git archive of HEAD) and calls:
#
#   install-agent.sh COMMIT [CELL] [SERVER_URL]
#
# What it does:
#   - copies the package to /opt/orbit/lib (root-owned) and the launcher to /opt/orbit/bin,
#   - writes /etc/orbit/agent.toml (root, 0644),
#   - makes the agent's token on this host if there is none: /etc/orbit/agent.token, owned
#     by orbit, 0600. It prints only the token's hash entry, for the server (D-29),
#   - installs the systemd unit and restarts the agent as the user orbit.
#
# The agent gets no sudo rule. Nothing here gives orbit any right to change the scheduler.
set -euo pipefail

COMMIT="${1:?usage: install-agent.sh COMMIT [CELL] [SERVER_URL]}"
CELL="${2:-slurm-lab}"
SERVER_URL="${3:-http://10.20.1.20:8080}"
SOURCE="$(cd "$(dirname "$0")/../.." && pwd)"
TOKEN_FILE=/etc/orbit/agent.token

[ "$(id -u)" -eq 0 ] || { echo "install-agent: run as root" >&2; exit 2; }
id orbit >/dev/null 2>&1 || { echo "install-agent: the user orbit does not exist; the farm bootstrap makes it" >&2; exit 2; }
[[ "$COMMIT" =~ ^[0-9a-z]{4,40}$ ]] || { echo "install-agent: COMMIT must be a short git hash" >&2; exit 2; }
[[ "$CELL" =~ ^[a-z0-9][a-z0-9-]{0,31}$ ]] || { echo "install-agent: bad cell name" >&2; exit 2; }
[[ "$SERVER_URL" =~ ^https?://[A-Za-z0-9.:-]+$ ]] || { echo "install-agent: bad server URL" >&2; exit 2; }

install -d -o root -g root -m 0755 /opt/orbit /opt/orbit/bin /opt/orbit/lib /etc/orbit
rm -rf /opt/orbit/lib/orbit.new
cp -R "$SOURCE/src/orbit" /opt/orbit/lib/orbit.new
find /opt/orbit/lib/orbit.new -name __pycache__ -prune -exec rm -rf {} +
chown -R root:root /opt/orbit/lib/orbit.new
chmod -R u=rwX,go=rX /opt/orbit/lib/orbit.new
rm -rf /opt/orbit/lib/orbit
mv /opt/orbit/lib/orbit.new /opt/orbit/lib/orbit
install -o root -g root -m 0755 "$SOURCE/deploy/site/orbit-agent" /opt/orbit/bin/orbit-agent

sed -e "s|^cell = .*|cell = \"$CELL\"|" \
    -e "s|^server_url = .*|server_url = \"$SERVER_URL\"|" \
    -e "s|^commit = .*|commit = \"$COMMIT\"|" \
    "$SOURCE/deploy/site/agent.toml.example" >/etc/orbit/agent.toml.new
chown root:root /etc/orbit/agent.toml.new
chmod 0644 /etc/orbit/agent.toml.new
mv /etc/orbit/agent.toml.new /etc/orbit/agent.toml

install -d -o orbit -g orbit -m 0750 /var/lib/orbit-agent /var/lib/orbit-agent/spool

if [ ! -f "$TOKEN_FILE" ]; then
    # The token is written straight to a new 0600 file by the CLI and never printed.
    (umask 077 && /usr/bin/python3 -I -c '
import sys
sys.path.insert(0, "/opt/orbit/lib")
from orbit.cli.main import main
sys.exit(main(sys.argv[1:]))
' token new --role agent --cell "$CELL" --out "$TOKEN_FILE")
    chown orbit:orbit "$TOKEN_FILE"
    chmod 0600 "$TOKEN_FILE"
    echo "install-agent: made a new agent token. Give the entry above to the server: make server-token"
else
    echo "install-agent: kept the existing agent token"
fi

install -o root -g root -m 0644 "$SOURCE/deploy/site/orbit-agent.service" /etc/systemd/system/orbit-agent.service
systemctl daemon-reload
systemctl enable orbit-agent.service >/dev/null
systemctl restart orbit-agent.service

# make agent-deploy unpacks the copy into /opt/orbit-src.XXXXXX. Remove it only then.
if [[ "$SOURCE" =~ ^/opt/orbit-src\.[A-Za-z0-9]{6}$ ]]; then
    rm -rf -- "$SOURCE"
fi
sleep 2
systemctl is-active orbit-agent.service
