"""Check one token entry from standard input and add it to orbit-server's token file.

Run by add-token.sh on orbit-01 as root: python3 -I add-token.py /etc/orbit-server/tokens.toml

The entry holds a SHA-256 hash, a role and maybe a cell and a name, never a token (D-29). It
applies the same rules the server loads the file with, refuses anything that looks like a
token, and writes the new file beside the old one, checks it whole, then renames it into
place. It must never print or store a token, and never leave a file the server cannot load.
"""

from __future__ import annotations

import os
import re
import sys
import tomllib
from pathlib import Path

ROLES = ("agent", "exec", "operator", "viewer")
CELL_ROLES = ("agent", "exec")
HASH = re.compile(r"[0-9a-f]{64}")
CELL = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
NAME = re.compile(r"[A-Za-z0-9 ._-]{1,64}")


def fail(message):
    sys.exit("add-token: " + message)


def check(entry, where):
    if not isinstance(entry, dict):
        fail(f"{where}: not a table")
    if set(entry) - {"sha256", "role", "cell", "name"}:
        fail(f"{where}: only sha256, role, cell and name are allowed")
    for key, value in entry.items():
        if not isinstance(value, str):
            fail(f"{where}: {key} must be text")
        if "orbit_" in value:
            fail(f"{where}: {key} looks like a token; give the hash entry, never the token")
    if not HASH.fullmatch(entry.get("sha256", "")):
        fail(f"{where}: sha256 must be 64 lower-case hex characters")
    if entry.get("role") not in ROLES:
        fail(f"{where}: role must be one of {', '.join(ROLES)}")
    if entry["role"] in CELL_ROLES and not CELL.fullmatch(entry.get("cell", "")):
        fail(f"{where}: an {entry['role']} token needs a cell of a-z, 0-9 and -")
    if entry["role"] not in CELL_ROLES and "cell" in entry:
        fail(f"{where}: a {entry['role']} token has no cell")
    if "name" in entry and not NAME.fullmatch(entry["name"]):
        fail(f"{where}: name may hold letters, digits, spaces, dot, dash and underscore")


def entries(text, where):
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        fail(f"{where} is not valid TOML: {error}")
    if set(data) - {"token"} or not isinstance(data.get("token", []), list):
        fail(f"{where}: only [[token]] entries are allowed")
    return data.get("token", [])


path = sys.argv[1]
new = entries(sys.stdin.read(), "the input")
if len(new) != 1:
    fail("give exactly one [[token]] entry")
check(new[0], "the input")
entry = new[0]
existing_text = Path(path).read_text(encoding="utf-8") if os.path.exists(path) else ""
existing = entries(existing_text, path)
if any(item.get("sha256") == entry["sha256"] for item in existing):
    print("add-token: this hash is already in the token file")
    sys.exit(0)
lines = ["[[token]]"] + [
    f'{key} = "{entry[key]}"' for key in ("sha256", "role", "cell", "name") if key in entry
]
combined = existing_text.rstrip("\n") + ("\n\n" if existing_text.strip() else "") + "\n".join(lines) + "\n"
seen = set()
for number, item in enumerate(entries(combined, "the new file")):
    check(item, f"entry {number} of the new file")
    if item["sha256"] in seen:
        fail(f"entry {number} of the new file repeats a hash")
    seen.add(item["sha256"])
temporary = path + ".new"
with open(temporary, "w", encoding="utf-8") as handle:
    handle.write(combined)
    handle.flush()
    os.fsync(handle.fileno())
os.chmod(temporary, 0o644)
os.replace(temporary, path)
print(f"add-token: added a {entry['role']} token entry")
