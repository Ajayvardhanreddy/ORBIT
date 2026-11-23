#!/usr/bin/env python3
"""Render every Mermaid block in docs/*.md to docs/diagrams/<doc>-<n>-<slug>.png.

The Markdown files are the source of truth. GitHub draws the blocks by itself, so the PNG
files exist only for reading the docs offline and for checking that each block still parses.

Needs the Mermaid CLI:
    npm install -g @mermaid-js/mermaid-cli
Set MMDC to its path if it is not on PATH. Set MMDC_PUPPETEER_CONFIG to a puppeteer config
file when the bundled browser cannot start (for example to point at a system Chrome).
Fonts and label wrapping for the PNG files come from scripts/mermaid.config.json.

Usage:
    python3 scripts/render_diagrams.py            render everything
    python3 scripts/render_diagrams.py --check    render to a temp dir, write nothing, fail on error
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
CONFIG = Path(__file__).resolve().parent / "mermaid.config.json"
OUT = DOCS / "diagrams"
BLOCK = re.compile(r"^```mermaid\n(.*?)^```", re.DOTALL | re.MULTILINE)
HEADING = re.compile(r"^#{1,6}\s+(.*)$", re.MULTILINE)


def slugify(text: str) -> str:
    text = re.sub(r"^[0-9.]+\s*", "", text.strip().lower())
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    return text[:48] or "diagram"


def blocks(md_path: Path):
    """Yield (index, slug, source) for each Mermaid block, named after the nearest heading above it."""
    text = md_path.read_text(encoding="utf-8")
    headings = [(m.start(), m.group(1)) for m in HEADING.finditer(text)]
    for i, match in enumerate(BLOCK.finditer(text), start=1):
        above = [title for pos, title in headings if pos < match.start()]
        yield i, slugify(above[-1] if above else md_path.stem), match.group(1)


def main() -> int:
    check_only = "--check" in sys.argv
    mmdc = os.environ.get("MMDC") or shutil.which("mmdc")
    if not mmdc:
        print("mmdc not found. Install @mermaid-js/mermaid-cli or set MMDC.", file=sys.stderr)
        return 2
    extra = []
    if os.environ.get("MMDC_PUPPETEER_CONFIG"):
        extra += ["-p", os.environ["MMDC_PUPPETEER_CONFIG"]]
    if CONFIG.exists():
        extra += ["-c", str(CONFIG)]

    out_dir = Path(tempfile.mkdtemp()) if check_only else OUT
    out_dir.mkdir(parents=True, exist_ok=True)
    failures = 0
    count = 0
    for md in sorted(DOCS.glob("*.md")):
        for index, slug, source in blocks(md):
            count += 1
            name = f"{md.stem.lower()}-{index:02d}-{slug}"
            src = out_dir / f"{name}.mmd"
            png = out_dir / f"{name}.png"
            src.write_text(source, encoding="utf-8")
            result = subprocess.run(
                [mmdc, *extra, "-i", str(src), "-o", str(png), "-s", "2", "-b", "white"],
                capture_output=True,
                text=True,
            )
            src.unlink()
            if result.returncode != 0 or not png.exists():
                failures += 1
                print(
                    f"FAIL {md.name} block {index} ({slug})\n{result.stderr.strip()[:600]}", file=sys.stderr
                )
            else:
                print(f"ok   {png.relative_to(out_dir.parent) if not check_only else name}")
    print(f"{count} diagrams, {failures} failed")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
