"""Count copies of a secret in logs, whole or in part, without printing the secret.

Runs on a farm node as root, sent there on standard input by
farm/scripts/check-secret-not-logged.sh:

    python3 -I - KEY_FILE [PATH ...] [--journal]

A PATH may be a file or a folder, which is walked. Rotated `.gz` logs are unpacked.
`--journal` reads the whole journal with every field (`--output=export`), so a key on a
command line, kept in `_CMDLINE`, is seen too.

Each source with a finding prints "<source> raw=N base64=N hex=N partial=N", and each source
that cannot be read prints "<source> unreadable". The last line is always
"scanned=N found_in=N unreadable=N". Nothing else is printed, and never the key or any part.

What counts:
- raw, hex: whole copies. Raw is also matched after undoing backslash escapes, so a Python
  repr counts. Hex is matched after dropping case, spaces, line breaks, colons and
  "\\x", so spaced, wrapped and Python-repr hex count.
- base64: whole copies at any of the three byte alignments, in the standard and URL-safe
  alphabets, with line breaks removed.
- partial: distinct pieces of the key found anywhere: 16-byte raw windows, 32-character hex
  windows and 32-character base64 windows. A cut-short or line-prefixed copy shows here.
  For a random key a chance match of a piece is negligible.

Exit 0: nothing found and every source read. 3: something found. 2: nothing found, but the
key or a source could not be read, so the check is incomplete. Any other exit is a failure of
the scan itself and is also incomplete.
"""

from __future__ import annotations

import base64
import gzip
import os
import re
import subprocess
import sys
from pathlib import Path

JOURNALCTL = "/usr/bin/journalctl"
FOUND = 3
INCOMPLETE = 2
RAW_WINDOW = 16
TEXT_WINDOW = 32
SKIP_FOLDERS = {"/var/log/journal"}
# Backslash escapes as Python's repr and many loggers write them: \xNN, \n, \r, \t, \\.
ESCAPE = re.compile(rb"\\(x[0-9a-fA-F]{2}|[nrt\\'\"])")
SIMPLE_ESCAPES = {b"n": b"\n", b"r": b"\r", b"t": b"\t"}


def unescape(data: bytes) -> bytes:
    def replace(match: re.Match[bytes]) -> bytes:
        code = match.group(1)
        if code[:1] == b"x":
            return bytes([int(code[1:], 16)])
        return SIMPLE_ESCAPES.get(code, code)

    return ESCAPE.sub(replace, data)


def aligned_base64(key: bytes, alphabet_urlsafe: bool) -> list[bytes]:
    """The base64 characters that depend on the key alone, for each of the three alignments."""
    encode = base64.urlsafe_b64encode if alphabet_urlsafe else base64.b64encode
    pieces = []
    for offset in range(3):
        encoded = encode(b"\0" * offset + key)
        start = -(-8 * offset // 6)
        end = (8 * (offset + len(key))) // 6
        pieces.append(encoded[start:end])
    return pieces


def windows(text: bytes, size: int) -> set[bytes]:
    return {text[i : i + size] for i in range(0, max(len(text) - size, 0) + 1, size // 2)}


class Needles:
    """Everything to look for, built once from the key."""

    def __init__(self, key: bytes) -> None:
        self.key = key
        self.hex = key.hex().encode()
        self.base64 = set(aligned_base64(key, False) + aligned_base64(key, True))
        self.raw_windows = windows(key, RAW_WINDOW)
        self.hex_windows = windows(self.hex, TEXT_WINDOW)
        self.base64_windows = set().union(*(windows(piece, TEXT_WINDOW) for piece in self.base64))

    def count(self, data: bytes) -> tuple[int, int, int, int]:
        unescaped = unescape(data)
        unwrapped = data.replace(b"\r", b"").replace(b"\n", b"")
        flat_hex = data.lower()
        for separator in (b"\\x", b" ", b"\t", b"\r", b"\n", b":"):
            flat_hex = flat_hex.replace(separator, b"")
        raw = data.count(self.key) or unescaped.count(self.key)
        encoded = sum(unwrapped.count(piece) for piece in self.base64)
        hexed = flat_hex.count(self.hex)
        partial = (
            sum(window in data or window in unescaped for window in self.raw_windows)
            + sum(window in flat_hex for window in self.hex_windows)
            + sum(window in data or window in unwrapped for window in self.base64_windows)
        )
        return raw, encoded, hexed, partial


def read_journal() -> bytes:
    result = subprocess.run(
        [JOURNALCTL, "--no-pager", "--quiet", "--output=export"], capture_output=True, timeout=600, check=True
    )
    return result.stdout


def read_file(path: Path) -> bytes:
    if path.suffix == ".gz":
        with gzip.open(path, "rb") as handle:
            return handle.read()
    return path.read_bytes()


def sources(arguments: list[str]) -> list[str]:
    """Expand folders into the files under them, in a stable order."""
    expanded = []
    for argument in arguments:
        if argument != "--journal" and os.path.isdir(argument):
            for folder, subfolders, files in os.walk(argument):
                subfolders[:] = sorted(d for d in subfolders if os.path.join(folder, d) not in SKIP_FOLDERS)
                expanded.extend(os.path.join(folder, name) for name in sorted(files))
        else:
            expanded.append(argument)
    return expanded


def main(arguments: list[str]) -> int:
    if not arguments:
        print("usage: secret-scan.py KEY_FILE [PATH ...] [--journal]", file=sys.stderr)
        return INCOMPLETE
    key_path, *paths = arguments
    try:
        key = Path(key_path).read_bytes()
    except OSError:
        key = b""
    if len(key) < RAW_WINDOW:
        print(f"secret-scan: cannot read the key at {key_path}", file=sys.stderr)
        return INCOMPLETE
    needles = Needles(key)
    scanned = found_in = unreadable = 0
    for source in sources(paths):
        name = "journal" if source == "--journal" else source
        try:
            data = read_journal() if source == "--journal" else read_file(Path(source))
            counts = needles.count(data)
        except (OSError, EOFError, MemoryError, subprocess.SubprocessError):
            print(f"{name} unreadable")
            unreadable += 1
            continue
        scanned += 1
        if any(counts):
            found_in += 1
            raw, encoded, hexed, partial = counts
            print(f"{name} raw={raw} base64={encoded} hex={hexed} partial={partial}")
    print(f"scanned={scanned} found_in={found_in} unreadable={unreadable}")
    if found_in:
        return FOUND
    return INCOMPLETE if unreadable else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
