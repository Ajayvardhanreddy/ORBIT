"""The farm's log scan for the MUNGE key, farm/scripts/secret-scan.py, run on stand-in files.

The scan runs on a node as root. It must find the key in raw, base64 or hex form and print
only counts, never the key in any form.
"""

from __future__ import annotations

import base64
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
SCAN = ROOT / "farm" / "scripts" / "secret-scan.py"
WRAPPER = ROOT / "farm" / "scripts" / "check-secret-not-logged.sh"


def run_scan(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-I", str(SCAN), *arguments], capture_output=True, text=True, timeout=30, check=False
    )


@pytest.fixture
def key(tmp_path: Path) -> bytes:
    value = os.urandom(128)
    (tmp_path / "key").write_bytes(value)
    return value


def every_form(value: bytes) -> list[str]:
    return [
        base64.b64encode(value).decode(),
        base64.b64encode(value).decode()[:32],
        value.hex(),
        value.hex()[:32],
        value.hex().upper(),
    ]


def test_clean_logs_give_zero_counts_and_exit_0(tmp_path, key):
    log = tmp_path / "clean.log"
    log.write_text("cloud-init finished\nfarm-bootstrap: starting slurmctld\n", encoding="utf-8")
    result = run_scan(str(tmp_path / "key"), str(log))
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [f"{log} raw=0 base64=0 hex=0"]


def test_each_form_of_the_key_is_counted_and_exit_is_1(tmp_path, key):
    raw = tmp_path / "raw.log"
    raw.write_bytes(b"before " + key + b" after\n")
    encoded = tmp_path / "base64.log"
    encoded.write_text("a " + base64.b64encode(key).decode() + "\n", encoding="utf-8")
    wrapped = tmp_path / "wrapped.log"
    wrapped.write_text(base64.encodebytes(key).decode(), encoding="utf-8")
    hexed = tmp_path / "hex.log"
    hexed.write_text(key.hex().upper() + "\n" + key.hex() + "\n", encoding="utf-8")
    result = run_scan(str(tmp_path / "key"), str(raw), str(encoded), str(wrapped), str(hexed))
    assert result.returncode == 1
    lines = result.stdout.splitlines()
    assert lines[0] == f"{raw} raw=1 base64=0 hex=0"
    assert lines[1] == f"{encoded} raw=0 base64=1 hex=0"
    assert lines[2] == f"{wrapped} raw=0 base64=1 hex=0"
    assert lines[3] == f"{hexed} raw=0 base64=0 hex=2"


def test_the_key_is_never_printed_in_any_form(tmp_path, key):
    log = tmp_path / "leak.log"
    log.write_text(base64.b64encode(key).decode() + key.hex(), encoding="utf-8")
    result = run_scan(str(tmp_path / "key"), str(log), str(tmp_path / "missing.log"))
    for form in every_form(key):
        assert form not in result.stdout
        assert form not in result.stderr


def test_a_missing_log_is_reported_not_skipped(tmp_path, key):
    result = run_scan(str(tmp_path / "key"), str(tmp_path / "missing.log"))
    assert result.returncode == 2
    assert result.stdout.splitlines() == [f"{tmp_path / 'missing.log'} unreadable"]


def test_an_unreadable_key_is_an_error_with_no_counts(tmp_path):
    result = run_scan(str(tmp_path / "no-key"), str(tmp_path))
    assert result.returncode == 2
    assert result.stdout == ""
    assert "cannot read the key" in result.stderr


@pytest.mark.skipif(shutil.which("shellcheck") is None, reason="shellcheck is not installed")
def test_the_wrapper_passes_shellcheck_with_no_warnings():
    result = subprocess.run(
        [shutil.which("shellcheck"), str(WRAPPER)], capture_output=True, text=True, check=False, timeout=60
    )
    assert result.returncode == 0, result.stdout


def test_the_wrapper_sends_the_scan_on_standard_input_and_never_traces():
    text = WRAPPER.read_text(encoding="utf-8")
    assert "set -x" not in text
    assert "python3 -I -" in text
    assert '< "$SCAN"' in text
