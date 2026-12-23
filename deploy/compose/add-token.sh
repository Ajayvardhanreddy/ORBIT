#!/usr/bin/env bash
# Runs on orbit-01 as root. Reads one token entry, as `orbit token new` printed it, on
# standard input, and hands it to add-token.py, which checks it and adds it to the server's
# token file. Then it restarts the server.
#
# The entry holds a SHA-256 hash, a role and maybe a cell and a name. It never holds a token
# (D-29). Anything that looks like a token is refused, so one pasted by mistake is not stored.
# The new file is written beside the old one, checked whole by the same rules the server
# loads it with, and only then renamed into place, so a bad entry can never leave the server
# unable to start.
set -euo pipefail

TOKENS=/etc/orbit-server/tokens.toml
COMPOSE_DIR=/opt/orbit-src/deploy/compose

[ "$(id -u)" -eq 0 ] || { echo "add-token: run as root" >&2; exit 2; }

python3 -I "$COMPOSE_DIR/add-token.py" "$TOKENS"

cd "$COMPOSE_DIR"
docker compose restart orbit-server >/dev/null
echo "add-token: orbit-server restarted to read it"
