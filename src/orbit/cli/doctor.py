"""``orbit doctor``: check that this machine can take part in the build.

Two checks are required because approvals depend on them: a supported Python, and a working
SSH signature round trip made with a throwaway key. The rest are tools the lab needs later.
A missing optional tool is reported, not treated as a failure.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from orbit.core import canonical, sshsig

# tool -> the first build day that needs it
OPTIONAL_TOOLS: dict[str, str] = {
    "git": "Day 0",
    "make": "Day 0",
    "terraform": "Day 1",
    "aws": "Day 1",
    "shellcheck": "Day 1",
    "docker": "Day 2",
}


@dataclass(frozen=True)
class Check:
    name: str
    required: bool
    ok: bool
    detail: str


def check_python() -> Check:
    version = ".".join(str(part) for part in sys.version_info[:3])
    ok = sys.version_info >= (3, 12)
    return Check("python", True, ok, version if ok else f"{version}, need 3.12 or newer")


def check_signature_round_trip() -> Check:
    """Make a throwaway key, sign a document, verify it, and confirm a changed copy fails."""
    name = "approval signature round trip"
    try:
        keygen = sshsig.find_keygen()
    except sshsig.SshSigError as error:
        return Check(name, True, False, str(error))
    document = canonical.dumps({"schema": "orbit.doctor/1", "nodes": ["compute-01"], "nonce": "0" * 32})
    changed = document.replace(b"compute-01", b"compute-02")
    try:
        with tempfile.TemporaryDirectory(prefix="orbit-doctor-") as tmp:
            key = Path(tmp) / "key"
            made = subprocess.run(
                [keygen, "-q", "-t", "ed25519", "-N", "", "-C", "orbit doctor", "-f", str(key)],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            if made.returncode != 0:
                return Check(name, True, False, f"could not make a test key: {made.stderr.strip()}")
            public_key = Path(f"{key}.pub").read_text(encoding="ascii")
            signers = Path(tmp) / "allowed_signers"
            signers.write_text(sshsig.allowed_signers_line("doctor", public_key) + "\n", encoding="ascii")
            signature = sshsig.sign(document, key, keygen=keygen)
            good = sshsig.verify(document, signature, signers, "doctor", keygen=keygen)
            bad = sshsig.verify(changed, signature, signers, "doctor", keygen=keygen)
            other = sshsig.verify(document, signature, signers, "someone-else", keygen=keygen)
    except (sshsig.SshSigError, OSError, subprocess.TimeoutExpired) as error:
        return Check(name, True, False, str(error))
    if not good.ok:
        return Check(name, True, False, f"a good signature did not verify: {good.detail}")
    if bad.ok or other.ok:
        return Check(
            name, True, False, "a wrong document or a wrong name verified. Do not use this ssh-keygen."
        )
    return Check(name, True, True, f"{keygen}, {good.key_type} key")


def check_tool(tool: str, needed_from: str) -> Check:
    path = shutil.which(tool)
    if path is None:
        return Check(tool, False, False, f"not found, needed from {needed_from}")
    return Check(tool, False, True, path)


def run_checks() -> list[Check]:
    checks = [check_python(), check_signature_round_trip()]
    checks.extend(check_tool(tool, day) for tool, day in OPTIONAL_TOOLS.items())
    return checks


def main() -> int:
    checks = run_checks()
    print("orbit doctor")
    for check in checks:
        mark = "ok  " if check.ok else ("FAIL" if check.required else "--  ")
        print(f"  {mark}  {check.name}: {check.detail}")
    failed = [check for check in checks if check.required and not check.ok]
    if failed:
        print(f"{len(failed)} required check(s) failed.")
        return 1
    print("Required checks passed.")
    return 0
