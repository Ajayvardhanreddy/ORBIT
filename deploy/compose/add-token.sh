#!/usr/bin/env bash
# Runs on orbit-01 as root. Reads one token entry, as `orbit token new` printed it, on
# standard input, checks it, appends it to the server's token file and restarts the server.
#
# The entry holds a SHA-256 hash, a role and maybe a cell. It never holds a token (D-29), and
# this script refuses input that does not look like an entry, so a token pasted by mistake
# is not stored.
set -euo pipefail

TOKENS=/etc/orbit-server/tokens.toml
COMPOSE_DIR=/opt/orbit-src/deploy/compose

[ "$(id -u)" -eq 0 ] || { echo "add-token: run as root" >&2; exit 2; }

entry="$(python3 -I -c '
import re, sys, tomllib
text = sys.stdin.read()
data = tomllib.loads(text)
tokens = data.get("token")
if set(data) != {"token"} or not isinstance(tokens, list) or len(tokens) != 1:
    sys.exit("add-token: give exactly one [[token]] entry")
entry = tokens[0]
if set(entry) - {"sha256", "role", "cell", "name"}:
    sys.exit("add-token: only sha256, role, cell and name are allowed")
if not re.fullmatch(r"[0-9a-f]{64}", str(entry.get("sha256", ""))):
    sys.exit("add-token: sha256 must be 64 lower-case hex characters")
if entry.get("role") not in ("agent", "exec", "operator", "viewer"):
    sys.exit("add-token: role must be agent, exec, operator or viewer")
lines = ["[[token]]"] + [f"{key} = \"{entry[key]}\"" for key in ("sha256", "role", "cell", "name") if key in entry]
for line in lines[1:]:
    if "\n" in line or line.count("\"") != 2:
        sys.exit("add-token: values must be plain text")
print("\n".join(lines))
')"

digest="$(sed -n 's/^sha256 = "\(.*\)"$/\1/p' <<<"$entry")"
if grep -q "\"$digest\"" "$TOKENS" 2>/dev/null; then
    echo "add-token: this hash is already in $TOKENS"
    exit 0
fi
printf '\n%s\n' "$entry" >>"$TOKENS"
echo "add-token: added a $(sed -n 's/^role = "\(.*\)"$/\1/p' <<<"$entry") token entry"
cd "$COMPOSE_DIR"
docker compose restart orbit-server >/dev/null
echo "add-token: orbit-server restarted to read it"
