"""These tests need a real ssh-keygen. They are skipped when it is not installed."""

import shutil
import subprocess
from pathlib import Path

import pytest

from orbit.core import canonical, sshsig

KEYGEN = shutil.which("ssh-keygen")
pytestmark = pytest.mark.skipif(KEYGEN is None, reason="ssh-keygen is not installed")

DOCUMENT = canonical.dumps(
    {
        "schema": "orbit.approval/1",
        "plan": "PLAN-0118",
        "plan_sha256": "0" * 64,
        "cell": "slurm-lab",
        "action": "slurm-resume",
        "nodes": ["compute-01"],
        "approver": "aj",
        "issued_at": 1795300000,
        "expires_at": 1795300900,
        "nonce": "5f2b8c0e9a714d3fb6a1c2d3e4f50617",
    }
)


def make_key(directory: Path, name: str) -> Path:
    key = directory / name
    subprocess.run(
        [KEYGEN, "-q", "-t", "ed25519", "-N", "", "-C", f"test {name}", "-f", str(key)],
        check=True,
        capture_output=True,
    )
    return key


@pytest.fixture()
def keys(tmp_path):
    approver = make_key(tmp_path, "approver")
    stranger = make_key(tmp_path, "stranger")
    signers = tmp_path / "allowed_signers"
    line = sshsig.allowed_signers_line("aj", Path(f"{approver}.pub").read_text(encoding="ascii"))
    signers.write_text(line + "\n", encoding="ascii")
    return approver, stranger, signers


def test_a_good_approval_verifies(keys):
    approver, _, signers = keys
    signature = sshsig.sign(DOCUMENT, approver)
    assert signature.startswith(sshsig.SIGNATURE_HEADER)
    result = sshsig.verify(DOCUMENT, signature, signers, "aj")
    assert result.ok
    assert result.principal == "aj"
    assert result.key_type == "ED25519"
    assert result.key_fingerprint.startswith("SHA256:")


def test_one_changed_byte_fails(keys):
    approver, _, signers = keys
    signature = sshsig.sign(DOCUMENT, approver)
    changed = DOCUMENT.replace(b"compute-01", b"compute-02")
    assert not sshsig.verify(changed, signature, signers, "aj").ok


def test_a_key_that_is_not_listed_fails(keys):
    _, stranger, signers = keys
    signature = sshsig.sign(DOCUMENT, stranger)
    assert not sshsig.verify(DOCUMENT, signature, signers, "aj").ok


def test_the_wrong_name_fails(keys):
    approver, _, signers = keys
    signature = sshsig.sign(DOCUMENT, approver)
    assert not sshsig.verify(DOCUMENT, signature, signers, "sam").ok


def test_a_signature_from_another_namespace_is_not_an_approval(keys, tmp_path):
    approver, _, signers = keys
    doc_file = tmp_path / "doc.json"
    doc_file.write_bytes(DOCUMENT)
    subprocess.run(
        [KEYGEN, "-Y", "sign", "-f", str(approver), "-n", "git", str(doc_file)],
        check=True,
        capture_output=True,
    )
    git_signature = Path(f"{doc_file}.sig").read_text(encoding="ascii")
    assert not sshsig.verify(DOCUMENT, git_signature, signers, "aj").ok


def test_signing_twice_gives_two_valid_signatures(keys):
    """Each call signs in a new directory, so an older signature file can never be reused by mistake."""
    approver, _, signers = keys
    first = sshsig.sign(DOCUMENT, approver)
    second = sshsig.sign(DOCUMENT + b" ", approver)
    assert sshsig.verify(DOCUMENT, first, signers, "aj").ok
    assert sshsig.verify(DOCUMENT + b" ", second, signers, "aj").ok
    assert not sshsig.verify(DOCUMENT, second, signers, "aj").ok


@pytest.mark.parametrize(
    "garbage",
    ["", "not a signature", "-----BEGIN SSH SIGNATURE-----\nAAAA\n-----END SSH SIGNATURE-----\n", "café"],
)
def test_garbage_signatures_do_not_verify(keys, garbage):
    _, _, signers = keys
    assert not sshsig.verify(DOCUMENT, garbage, signers, "aj").ok


@pytest.mark.parametrize("name", ["", "a b", "aj,sam", "*", "aj*", "-aj", "a" * 65, None])
def test_names_with_pattern_characters_are_rejected(keys, name):
    _, _, signers = keys
    with pytest.raises(ValueError):
        sshsig.verify(DOCUMENT, "x", signers, name)
    with pytest.raises(ValueError):
        sshsig.allowed_signers_line(name, "ssh-ed25519 AAAA")


def test_allowed_signers_line_limits_the_key_to_approvals(keys):
    approver, _, _ = keys
    line = sshsig.allowed_signers_line("aj", Path(f"{approver}.pub").read_text(encoding="ascii"))
    assert line.startswith('aj namespaces="orbit-approval" ssh-ed25519 ')


def test_a_private_key_is_never_accepted_as_a_public_key(keys):
    approver, _, _ = keys
    with pytest.raises(ValueError):
        sshsig.allowed_signers_line("aj", approver.read_text(encoding="ascii"))


def test_missing_files_are_errors_not_refusals(keys, tmp_path):
    approver, _, _ = keys
    with pytest.raises(sshsig.SshSigError):
        sshsig.sign(DOCUMENT, tmp_path / "no-such-key")
    signature = sshsig.sign(DOCUMENT, approver)
    with pytest.raises(sshsig.SshSigError):
        sshsig.verify(DOCUMENT, signature, tmp_path / "no-such-file", "aj")
