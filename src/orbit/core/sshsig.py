"""Sign and verify approval documents with OpenSSH signatures.

ORBIT implements no cryptography. It calls ``ssh-keygen -Y``, the tool people already trust
with their keys. This module is the only place under src/ that builds those command lines.

An approval is the canonical bytes of an approval document plus a signature over those
bytes, made in the namespace ``orbit-approval``. The namespace matters: a signature made for
anything else, such as a git commit, does not verify as an approval, and a key listed in
allowed_signers with ``namespaces="orbit-approval"`` cannot approve anything in another
namespace.

Who calls what:

- the ``orbit`` CLI calls sign() on the operator's laptop,
- the executor calls verify() so it can refuse early with a clear reason,
- the root-owned wrapper in sbin/ verifies again with its own copy of this logic, because
  it must not import from src/ and must not trust the executor.

Checked on 2026-11-22 against ssh-keygen from OpenSSH 9.9p2. See the scheduler-facts skill
for the exact commands and outputs.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

NAMESPACE = "orbit-approval"
SIGNATURE_HEADER = "-----BEGIN SSH SIGNATURE-----"
SIGNATURE_FOOTER = "-----END SSH SIGNATURE-----"
_PRINCIPAL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@+-]{0,63}$")
_PUBLIC_KEY = re.compile(
    r"^(ssh-ed25519|ecdsa-sha2-nistp(256|384|521)|ssh-rsa|sk-[a-z0-9@.-]+) [A-Za-z0-9+/=]+( .*)?$"
)
_GOOD = re.compile(r'^Good "([^"]+)" signature for (\S+) with (\S+) key (\S+)\s*$', re.MULTILINE)


class SshSigError(RuntimeError):
    """ssh-keygen is missing, timed out, or did something this module does not expect."""


@dataclass(frozen=True)
class VerifyResult:
    ok: bool
    principal: str | None
    key_type: str | None
    key_fingerprint: str | None
    detail: str


def find_keygen() -> str:
    """Absolute path of ssh-keygen, or SshSigError when it is not installed."""
    path = shutil.which("ssh-keygen")
    if path is None:
        raise SshSigError("ssh-keygen was not found on PATH")
    return path


def check_principal(principal: str) -> str:
    """Return ``principal`` if it is a plain name. Raise ValueError otherwise.

    A principal is matched against patterns in allowed_signers, so it must not carry
    commas, spaces or wildcard characters of its own.
    """
    if not isinstance(principal, str) or not _PRINCIPAL.match(principal):
        raise ValueError(f"not a valid approver name: {principal!r}")
    return principal


def allowed_signers_line(principal: str, public_key: str) -> str:
    """One line for /etc/orbit/allowed_signers that lets ``principal`` approve, and only that.

    ``public_key`` is the single line from a ``.pub`` file.
    """
    check_principal(principal)
    key = public_key.strip()
    if "\n" in key or not _PUBLIC_KEY.match(key):
        raise ValueError("public_key must be the one line from an OpenSSH .pub file")
    return f'{principal} namespaces="{NAMESPACE}" {key}'


def sign(document: bytes, key_path: Path | str, *, keygen: str | None = None, timeout: float = 120.0) -> str:
    """Sign ``document`` with the private key at ``key_path`` and return the armored signature.

    The document is written to a new private directory first. ssh-keygen refuses to replace
    an existing signature file and still exits 0, so it must never be pointed at a path
    that may already hold one.

    Expected, not yet confirmed: if the key has a passphrase, ssh-keygen asks for it on the
    terminal by itself, and a key held by ssh-agent works when ``key_path`` is its public key.
    Both are confirmed on Day 6 and recorded in the scheduler-facts skill.
    """
    if not isinstance(document, (bytes, bytearray)) or not document:
        raise ValueError("document must be non-empty bytes")
    key = Path(key_path).expanduser()
    if not key.is_file():
        raise SshSigError(f"signing key not found: {key}")
    program = keygen or find_keygen()
    with tempfile.TemporaryDirectory(prefix="orbit-sign-") as tmp:
        doc_file = Path(tmp) / "approval.json"
        doc_file.write_bytes(bytes(document))
        doc_file.chmod(0o600)
        try:
            result = subprocess.run(
                [program, "-Y", "sign", "-f", str(key), "-n", NAMESPACE, str(doc_file)],
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as error:
            raise SshSigError("ssh-keygen did not finish signing in time") from error
        sig_file = Path(f"{doc_file}.sig")
        if result.returncode != 0 or not sig_file.is_file():
            raise SshSigError(f"signing failed: {_last_line(result.stderr) or 'no signature was written'}")
        signature = sig_file.read_text(encoding="ascii")
    if not signature.startswith(SIGNATURE_HEADER) or SIGNATURE_FOOTER not in signature:
        raise SshSigError("ssh-keygen wrote something that is not an SSH signature")
    return signature


def verify(
    document: bytes,
    signature: str,
    allowed_signers: Path | str,
    principal: str,
    *,
    keygen: str | None = None,
    timeout: float = 20.0,
) -> VerifyResult:
    """Check that ``signature`` is ``principal``'s approval signature over ``document``.

    Returns a result with ``ok`` False for every kind of mismatch: changed bytes, a key that
    is not listed, a key listed for another name, or a signature from another namespace.
    Raises SshSigError only when ssh-keygen cannot be run at all, so a caller can tell
    "not approved" from "could not check". Both must lead to a refusal.
    """
    check_principal(principal)
    if not isinstance(document, (bytes, bytearray)):
        raise ValueError("document must be bytes")
    signers = Path(allowed_signers)
    if not signers.is_file():
        raise SshSigError(f"allowed signers file not found: {signers}")
    if not isinstance(signature, str) or not signature.startswith(SIGNATURE_HEADER):
        return VerifyResult(False, None, None, None, "not an SSH signature")
    try:
        signature_bytes = signature.encode("ascii")
    except UnicodeEncodeError:
        return VerifyResult(False, None, None, None, "not an SSH signature")
    program = keygen or find_keygen()
    with tempfile.TemporaryDirectory(prefix="orbit-verify-") as tmp:
        sig_file = Path(tmp) / "approval.json.sig"
        sig_file.write_bytes(signature_bytes)
        try:
            result = subprocess.run(
                [
                    program,
                    "-Y",
                    "verify",
                    "-f",
                    str(signers),
                    "-I",
                    principal,
                    "-n",
                    NAMESPACE,
                    "-s",
                    str(sig_file),
                ],
                input=bytes(document),
                capture_output=True,
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as error:
            raise SshSigError("ssh-keygen did not finish verifying in time") from error
    stdout = result.stdout.decode("utf-8", "replace")
    stderr = result.stderr.decode("utf-8", "replace")
    if result.returncode != 0:
        return VerifyResult(False, None, None, None, _last_line(stderr) or "signature did not verify")
    match = _GOOD.search(stdout)
    if match is None or match.group(1) != NAMESPACE or match.group(2) != principal:
        return VerifyResult(
            False, None, None, None, "ssh-keygen exited 0 without the expected confirmation line"
        )
    return VerifyResult(True, match.group(2), match.group(3), match.group(4), "good signature")


def _last_line(text: str) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[-1] if lines else ""
