#!/usr/bin/env bash
# Runs on orbit-01 as root: deploy-on-host.sh /opt/orbit-src.XXXXXX
# make server-deploy unpacks a copy of the repository (git archive of HEAD) into a new
# temporary folder and calls this script with it.
#
# It swaps the copy into /opt/orbit-src, makes sure the token file and orbit.env exist,
# and rebuilds and restarts the one orbit-server container. It never prints a token: the
# token file holds hashes only (D-29).
set -euo pipefail

NEW="${1:?usage: deploy-on-host.sh /opt/orbit-src.XXXXXX}"
CURRENT=/opt/orbit-src
TOKENS=/etc/orbit-server/tokens.toml

[ "$(id -u)" -eq 0 ] || { echo "deploy-on-host: run as root" >&2; exit 2; }
[[ "$NEW" =~ ^/opt/orbit-src\.[A-Za-z0-9]{6}$ ]] || { echo "deploy-on-host: $NEW is not a deploy folder" >&2; exit 2; }
[ -f "$NEW/deploy/compose/compose.yaml" ] || { echo "deploy-on-host: no repository copy at $NEW" >&2; exit 2; }

rm -rf "$CURRENT.old"
if [ -d "$CURRENT" ]; then
    # Keep the host's own settings across deploys.
    if [ -f "$CURRENT/deploy/compose/orbit.env" ]; then
        cp -p "$CURRENT/deploy/compose/orbit.env" "$NEW/deploy/compose/orbit.env"
    fi
    mv "$CURRENT" "$CURRENT.old"
fi
mv "$NEW" "$CURRENT"

if [ ! -f "$CURRENT/deploy/compose/orbit.env" ]; then
    install -o root -g root -m 0640 "$CURRENT/deploy/compose/orbit.env.example" "$CURRENT/deploy/compose/orbit.env"
fi

# A bind mount of a missing file would create a folder, so the token file must exist.
install -d -o root -g root -m 0755 "$(dirname "$TOKENS")"
if [ ! -f "$TOKENS" ]; then
    install -o root -g root -m 0644 /dev/null "$TOKENS"
fi

cd "$CURRENT/deploy/compose"
docker compose up -d --build
for _ in $(seq 1 30); do
    if curl -fsS --max-time 2 http://127.0.0.1:8080/healthz >/dev/null 2>&1; then
        echo "deploy-on-host: orbit-server answers /healthz"
        exit 0
    fi
    sleep 2
done
echo "deploy-on-host: orbit-server did not answer /healthz within 60 s" >&2
docker compose logs --tail 40 orbit-server >&2
exit 1
