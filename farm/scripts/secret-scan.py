"""Count copies of a secret in log files, without printing the secret.

Runs on a farm node as root, sent there on standard input by
farm/scripts/check-secret-not-logged.sh:

    python3 -I - KEY_FILE [LOG ...] [--journal]

For each log, and for the whole journal with --journal, it prints one line:
"<source> raw=N base64=N hex=N". Base64 is matched with line breaks removed, so a wrapped
copy counts. Hex is matched in either case. It never prints the key or any part of it.

Exit 0: no copy found. 1: a copy was found. 2: the key, a log or the journal could not be
read, and nothing was found.
"""

from __future__ import annotations

import base64
import subprocess
import sys
from pathlib import Path

JOURNALCTL = "/usr/bin/journalctl"


def count_copies(key: bytes, data: bytes) -> tuple[int, int, int]:
    unwrapped = data.replace(b"\r", b"").replace(b"\n", b"")
    return (
        data.count(key),
        unwrapped.count(base64.b64encode(key)),
        data.lower().count(key.hex().encode()),
    )


def read_journal() -> bytes:
    result = subprocess.run(
        [JOURNALCTL, "--no-pager", "--quiet", "--output=cat"], capture_output=True, timeout=300, check=True
    )
    return result.stdout


def main(arguments: list[str]) -> int:
    if not arguments:
        print("usage: secret-scan.py KEY_FILE [LOG ...] [--journal]", file=sys.stderr)
        return 2
    key_path, *sources = arguments
    try:
        key = Path(key_path).read_bytes()
    except OSError:
        key = b""
    if not key:
        print(f"secret-scan: cannot read the key at {key_path}", file=sys.stderr)
        return 2
    found = unreadable = False
    for source in sources:
        try:
            data = read_journal() if source == "--journal" else Path(source).read_bytes()
        except (OSError, subprocess.SubprocessError):
            print(f"{'journal' if source == '--journal' else source} unreadable")
            unreadable = True
            continue
        raw, encoded, hexed = count_copies(key, data)
        name = "journal" if source == "--journal" else source
        print(f"{name} raw={raw} base64={encoded} hex={hexed}")
        found = found or raw + encoded + hexed > 0
    if found:
        return 1
    return 2 if unreadable else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
