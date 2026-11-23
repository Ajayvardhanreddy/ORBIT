#!/usr/bin/env python3
"""Keep examples/approval.f1v1.json in step with examples/plan.f1v1.json.

An approval names the SHA-256 of the plan it approves. When the plan sample changes, the
approval sample must change with it. This script rewrites that one field.

    python scripts/refresh_examples.py           rewrite the approval sample
    python scripts/refresh_examples.py --check   change nothing, exit 1 if it is out of date

The sample files are indented so people can read them. What gets hashed and signed is always
the canonical form (docs/DATA_CONTRACTS.md, section 1.4), never the bytes of these files.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from orbit.core import canonical  # noqa: E402

PLAN = ROOT / "examples" / "plan.f1v1.json"
APPROVAL = ROOT / "examples" / "approval.f1v1.json"


def expected_approval() -> dict:
    plan = json.loads(PLAN.read_text(encoding="utf-8"))
    return {
        "schema": "orbit.approval/1",
        "plan": plan["id"],
        "plan_sha256": canonical.sha256_hex(plan),
        "cell": plan["cell"],
        "action": plan["action"]["name"],
        "nodes": sorted(plan["action"]["nodes"]),
        "approver": "aj",
        "issued_at": plan["created_at"] + 40,
        "expires_at": plan["created_at"] + 40 + 900,
        "nonce": "5f2b8c0e9a714d3fb6a1c2d3e4f50617",
    }


def main() -> int:
    wanted = expected_approval()
    canonical.dumps(wanted)  # raises if the sample could not be signed as written
    text = json.dumps(wanted, indent=2) + "\n"
    if "--check" in sys.argv:
        if not APPROVAL.exists() or APPROVAL.read_text(encoding="utf-8") != text:
            print(
                "examples/approval.f1v1.json is out of date. Run scripts/refresh_examples.py.",
                file=sys.stderr,
            )
            return 1
        return 0
    APPROVAL.write_text(text, encoding="utf-8")
    print(f"wrote {APPROVAL.relative_to(ROOT)} with plan_sha256 {wanted['plan_sha256']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
