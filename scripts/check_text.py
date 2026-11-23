#!/usr/bin/env python3
"""House style and secret check for the text files of this repository.

It fails when it finds:

1. An em dash in a text file. Files copied from the original lab had some when they were
   copied. They are listed in scripts/text_allowlist.tsv with that count, and may hold that
   many or fewer, never more.
2. A private key block or an AWS access key id.

Run it with no arguments from anywhere inside the repository. `make check` and CI run it.

    python scripts/check_text.py            check, print findings, exit 1 if there are any
    python scripts/check_text.py --count    also print how many files were read
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ALLOWLIST = Path(__file__).resolve().parent / "text_allowlist.tsv"

# Written as code points, so this file itself holds no em dash.
EM_DASHES = (chr(0x2014), chr(0x2015))
PRIVATE_KEY = re.compile("-----BEGIN " + r"(?:OPENSSH |RSA |EC |DSA |ENCRYPTED )?PRIVATE KEY-----")
AWS_KEY_ID = re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")

SKIP_DIRS = {
    ".git", ".venv", "venv", "node_modules", "__pycache__", ".pytest_cache", ".ruff_cache",
    ".terraform", "dist", "build", "site", "orbit_farm.egg-info",
}  # fmt: skip
SKIP_SUFFIXES = {
    ".png", ".jpg", ".jpeg", ".gif", ".ico", ".pdf", ".woff", ".woff2", ".ttf", ".zip", ".gz",
    ".db", ".sqlite", ".pyc", ".lock",
}  # fmt: skip
ALWAYS = ["CLAUDE.md", "START_HERE.md", ".claude"]  # checked even when git ignores them


def walk(root: Path) -> list[Path]:
    found = []
    for path in sorted(root.rglob("*")):
        if path.is_file() and not SKIP_DIRS.intersection(part for part in path.relative_to(ROOT).parts):
            found.append(path)
    return found


def files() -> list[Path]:
    """Tracked and untracked-but-not-ignored files when this is a git checkout, else every file."""
    chosen: set[Path] = set()
    git = shutil.which("git")
    if git and (ROOT / ".git").exists():
        listed = subprocess.run(
            [git, "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
            cwd=ROOT,
            capture_output=True,
            timeout=60,
            check=False,
        )
        if listed.returncode == 0:
            chosen.update(
                ROOT / name for name in listed.stdout.decode("utf-8", "replace").split("\0") if name
            )
    if not chosen:
        chosen.update(walk(ROOT))
    for name in ALWAYS:
        extra = ROOT / name
        if extra.is_file():
            chosen.add(extra)
        elif extra.is_dir():
            chosen.update(walk(extra))
    return sorted(path for path in chosen if path.is_file() and path.suffix.lower() not in SKIP_SUFFIXES)


def allowlist() -> dict[str, int]:
    allowed: dict[str, int] = {}
    if not ALLOWLIST.exists():
        return allowed
    for line in ALLOWLIST.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        count, _, name = line.partition("\t")
        allowed[name.strip()] = int(count)
    return allowed


def check() -> tuple[list[str], int]:
    findings: list[str] = []
    allowed = allowlist()
    read = 0
    for path in files():
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        read += 1
        name = path.relative_to(ROOT).as_posix()
        lines = text.splitlines()
        dash_lines = [
            number for number, line in enumerate(lines, start=1) if any(dash in line for dash in EM_DASHES)
        ]
        dash_count = sum(text.count(dash) for dash in EM_DASHES)
        if dash_count > allowed.get(name, 0):
            if name in allowed:
                findings.append(
                    f"{name}: {dash_count} em dashes, but it had {allowed[name]} when it was copied. "
                    "New text must not add any."
                )
            else:
                for number in dash_lines[:20]:
                    findings.append(f"{name}:{number}: em dash. Use a period, a comma or a colon.")
        for number, line in enumerate(lines, start=1):
            if PRIVATE_KEY.search(line):
                findings.append(f"{name}:{number}: a private key block. Remove it and rotate the key.")
            if AWS_KEY_ID.search(line):
                findings.append(
                    f"{name}:{number}: looks like an AWS access key id. Remove it and rotate the key."
                )
    return findings, read


def main(argv: list[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    findings, read = check()
    for finding in findings:
        print(finding)
    if "--count" in arguments:
        print(f"{read} text files read")
    if findings:
        print(f"{len(findings)} finding(s).", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
