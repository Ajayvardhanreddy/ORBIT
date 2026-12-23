"""The farm's log scan for the MUNGE key, farm/scripts/secret-scan.py, run on stand-in files.

The scan runs on a node as root. It must find the key in raw, base64 or hex form, whole or in
part, and print only counts, never the key in any form.
"""

from __future__ import annotations

import base64
import gzip
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
SCAN = ROOT / "farm" / "scripts" / "secret-scan.py"
WRAPPER = ROOT / "farm" / "scripts" / "check-secret-not-logged.sh"
FOUND = 3
INCOMPLETE = 2


def scan_copy(folder: Path, journal_text: bytes | None = None) -> Path:
    """A copy of the scan whose journalctl is a stand-in that prints journal_text."""
    journalctl = folder / "journalctl"
    if journal_text is None:
        journalctl.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    else:
        (folder / "journal.bin").write_bytes(journal_text)
        journalctl.write_text(f'#!/bin/sh\necho "$*" > "{folder}/journal-args"\ncat "{folder}/journal.bin"\n')
    journalctl.chmod(0o755)
    text = SCAN.read_text(encoding="utf-8")
    assert 'JOURNALCTL = "/usr/bin/journalctl"' in text
    copy = folder / "secret-scan.py"
    copy.write_text(text.replace('JOURNALCTL = "/usr/bin/journalctl"', f'JOURNALCTL = "{journalctl}"'))
    return copy


def run_scan(script: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-I", str(script), *arguments],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


@pytest.fixture
def key(tmp_path: Path) -> bytes:
    value = os.urandom(128)
    (tmp_path / "key").write_bytes(value)
    return value


@pytest.fixture
def logs(tmp_path: Path) -> Path:
    folder = tmp_path / "log"
    folder.mkdir()
    (folder / "clean.log").write_text("cloud-init finished\nfarm-bootstrap: starting slurmctld\n")
    return folder


def every_form(value: bytes) -> list[str]:
    encoded = base64.b64encode(value).decode()
    return [encoded, encoded[:24], value.hex(), value.hex()[:24], value.hex().upper()]


def last_line(result: subprocess.CompletedProcess[str]) -> str:
    return result.stdout.splitlines()[-1]


def test_clean_logs_print_only_the_summary_and_exit_0(tmp_path, key, logs):
    result = run_scan(scan_copy(tmp_path, b"MESSAGE=hello\n"), str(tmp_path / "key"), str(logs), "--journal")
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.splitlines() == ["scanned=2 found_in=0 unreadable=0"]


@pytest.mark.parametrize(
    "content",
    [
        pytest.param(lambda k: b"before " + k + b" after", id="raw"),
        pytest.param(lambda k: base64.b64encode(k), id="base64"),
        pytest.param(lambda k: base64.encodebytes(k), id="base64-wrapped"),
        pytest.param(lambda k: base64.b64encode(b"KEY=" + k + b"\n"), id="base64-at-an-offset"),
        pytest.param(lambda k: base64.urlsafe_b64encode(b"x" + k), id="base64-url-safe"),
        pytest.param(lambda k: k.hex().upper().encode(), id="hex"),
        pytest.param(lambda k: " ".join(f"{b:02x}" for b in k).encode(), id="hex-spaced"),
        pytest.param(lambda k: repr(k).encode(), id="python-repr"),
        pytest.param(lambda k: k[:40], id="raw-cut-short"),
        pytest.param(lambda k: k.hex()[:80].encode(), id="hex-cut-short"),
        pytest.param(
            lambda k: b"\n".join(b"Dec 22 host app: " + line for line in base64.encodebytes(k).splitlines()),
            id="base64-wrapped-with-line-prefixes",
        ),
    ],
)
def test_a_copy_of_the_key_in_a_log_is_found(tmp_path, key, logs, content):
    (logs / "leak.log").write_bytes(content(key))
    result = run_scan(scan_copy(tmp_path), str(tmp_path / "key"), str(logs))
    assert result.returncode == FOUND, result.stdout
    assert last_line(result) == "scanned=2 found_in=1 unreadable=0"
    assert result.stdout.splitlines()[0].startswith(f"{logs / 'leak.log'} ")


def test_a_copy_in_a_rotated_gzip_log_is_found(tmp_path, key, logs):
    with gzip.open(logs / "syslog.2.gz", "wb") as handle:
        handle.write(b"x " + key.hex().encode())
    result = run_scan(scan_copy(tmp_path), str(tmp_path / "key"), str(logs))
    assert result.returncode == FOUND
    assert result.stdout.splitlines()[0].startswith(f"{logs / 'syslog.2.gz'} ")


def test_the_journal_is_read_with_every_field_so_a_command_line_counts(tmp_path, key, logs):
    exported = b"MESSAGE=started\n_CMDLINE=tool --key " + base64.b64encode(key) + b"\n"
    result = run_scan(scan_copy(tmp_path, exported), str(tmp_path / "key"), "--journal")
    assert result.returncode == FOUND
    assert result.stdout.splitlines()[0].startswith("journal ")
    assert "--output=export" in (tmp_path / "journal-args").read_text()


def test_the_key_is_never_printed_in_any_form(tmp_path, key, logs):
    (logs / "leak.log").write_bytes(base64.b64encode(key) + key.hex().encode() + key)
    result = run_scan(scan_copy(tmp_path, key), str(tmp_path / "key"), str(logs), "--journal")
    for form in every_form(key):
        assert form not in result.stdout
        assert form not in result.stderr


def test_an_unreadable_source_makes_the_check_incomplete(tmp_path, key, logs):
    result = run_scan(scan_copy(tmp_path), str(tmp_path / "key"), str(logs), str(tmp_path / "missing.log"))
    assert result.returncode == INCOMPLETE
    assert f"{tmp_path / 'missing.log'} unreadable" in result.stdout.splitlines()
    assert last_line(result) == "scanned=1 found_in=0 unreadable=1"


def test_a_failing_journal_makes_the_check_incomplete(tmp_path, key):
    result = run_scan(scan_copy(tmp_path, None), str(tmp_path / "key"), "--journal")
    assert result.returncode == INCOMPLETE
    assert result.stdout.splitlines()[0] == "journal unreadable"


def test_found_wins_over_unreadable(tmp_path, key, logs):
    (logs / "leak.log").write_bytes(key)
    result = run_scan(scan_copy(tmp_path), str(tmp_path / "key"), str(logs), str(tmp_path / "missing.log"))
    assert result.returncode == FOUND


def test_an_unreadable_key_is_an_error_with_no_counts(tmp_path):
    result = run_scan(scan_copy(tmp_path), str(tmp_path / "no-key"), str(tmp_path))
    assert result.returncode == INCOMPLETE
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
    assert "sudo -n python3 -I -" in text
    assert '< "$SCAN"' in text


FAKE_TERRAFORM = """#!/bin/sh
case "$*" in
  *controller_public_ip*) echo 192.0.2.10 ;;
  *compute_public_ips*) echo '{"compute-01": "192.0.2.11"}' ;;
esac
"""


def run_wrapper(
    tmp_path: Path, controller_exit: int, compute_exit: int, *arguments: str
) -> subprocess.CompletedProcess[str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "terraform").write_text(FAKE_TERRAFORM)
    (bin_dir / "ssh").write_text(
        "#!/bin/sh\ncat > /dev/null\necho scanned=1\n"
        f'case "$*" in *192.0.2.10*) exit {controller_exit} ;; *) exit {compute_exit} ;; esac\n'
    )
    for tool in bin_dir.iterdir():
        tool.chmod(0o755)
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": str(tmp_path), "XDG_STATE_HOME": str(tmp_path / "s")}
    return subprocess.run(
        [shutil.which("bash") or "bash", str(WRAPPER), *arguments],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash is not installed")
@pytest.mark.parametrize(
    ("controller_exit", "compute_exit", "expected"),
    [(0, 0, 0), (3, 0, 1), (0, 2, 2), (1, 0, 2), (255, 0, 2), (2, 3, 1)],
)
def test_the_wrapper_reports_found_only_for_a_found_exit(tmp_path, controller_exit, compute_exit, expected):
    """1 from sudo, a crash or 255 from ssh is an incomplete check, never a found key."""
    result = run_wrapper(tmp_path, controller_exit, compute_exit)
    assert result.returncode == expected, result.stdout + result.stderr
    assert "controller: scanned=1" in result.stdout


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash is not installed")
@pytest.mark.parametrize(
    ("controller_exit", "compute_exit", "expected"), [(3, 3, 0), (3, 0, 2), (0, 3, 2), (3, 255, 2)]
)
def test_the_self_test_passes_only_when_every_host_finds_its_key(
    tmp_path, controller_exit, compute_exit, expected
):
    result = run_wrapper(tmp_path, controller_exit, compute_exit, "--self-test")
    assert result.returncode == expected, result.stdout + result.stderr


def test_the_self_test_scans_the_key_folder_not_the_logs(tmp_path):
    text = WRAPPER.read_text(encoding="utf-8")
    assert 'TARGETS="$(dirname "$MUNGE_KEY")"' in text
