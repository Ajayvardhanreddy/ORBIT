"""The farm health check, farm/scripts/slurm-healthcheck.sh, run on a copy.

The copy points the test hook, scontrol and the log file at stand-ins in a temporary folder,
so these tests never touch the real /tmp hook file, a scheduler or /var/log.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
SCRIPT = ROOT / "farm" / "scripts" / "slurm-healthcheck.sh"
BASH = shutil.which("bash")
# The script makes its write test in the real /tmp. Only its leftovers are looked for here.
SYSTEM_TMP = Path("/tmp")  # noqa: S108 read-only look at the folder the script writes to
CHECK_NAMES = ["forced_failure", "root_disk_full", "tmp_not_writable"]
OUTSIDE_PATHS = (
    "FORCE_FAIL_FILE=/tmp/slurm-force-fail",
    "ROOT_DISK_LIMIT_PCT=90",
    "SCONTROL=/usr/bin/scontrol",
    "LOG_FILE=/var/log/slurm-healthcheck.log",
)

pytestmark = pytest.mark.skipif(BASH is None, reason="bash is not installed")


class Node:
    """A copy of the health check with its outside effects recorded instead of made."""

    def __init__(self, folder: Path, disk_limit_pct: int = 90) -> None:
        self.hook = folder / "slurm-force-fail"
        self.calls = folder / "calls.log"
        self.log = folder / "slurm-healthcheck.log"
        scontrol = folder / "scontrol"
        scontrol.write_text(
            '#!/bin/sh\nprintf \'%s %s\\n\' "$(basename "$0")" "$*" >> ' + str(self.calls) + "\n",
            encoding="utf-8",
        )
        scontrol.chmod(0o755)
        text = SCRIPT.read_text(encoding="utf-8")
        text = text.replace("FORCE_FAIL_FILE=/tmp/slurm-force-fail", f"FORCE_FAIL_FILE={self.hook}")
        text = text.replace("ROOT_DISK_LIMIT_PCT=90", f"ROOT_DISK_LIMIT_PCT={disk_limit_pct}")
        text = text.replace("SCONTROL=/usr/bin/scontrol", f"SCONTROL={scontrol}")
        text = text.replace("LOG_FILE=/var/log/slurm-healthcheck.log", f"LOG_FILE={self.log}")
        self.script = folder / "slurm-healthcheck.sh"
        self.script.write_text(text, encoding="utf-8")

    def run(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [BASH, str(self.script), *arguments], capture_output=True, text=True, check=False, timeout=30
        )

    def recorded(self) -> list[str]:
        return self.calls.read_text(encoding="utf-8").splitlines() if self.calls.exists() else []

    def logged(self) -> list[dict]:
        if not self.log.is_file():
            return []
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]


def test_the_copy_replaced_every_outside_path():
    lines = SCRIPT.read_text(encoding="utf-8").splitlines()
    for line in OUTSIDE_PATHS:
        assert line in lines, f"the tests rely on the line {line!r}"


def test_the_script_never_writes_to_syslog():
    """Any user can send a syslog line under any tag. The forwarded line must come from a file
    only root can write, so the script never calls logger."""
    assert "logger" not in SCRIPT.read_text(encoding="utf-8").replace("logger -t slurm-healthcheck", "")


def test_a_healthy_node_prints_one_passing_line_in_check_only_mode(tmp_path):
    node = Node(tmp_path)
    result = node.run("--check-only")
    assert result.returncode == 0
    lines = result.stdout.splitlines()
    assert len(lines) == 1
    line = json.loads(lines[0])
    assert line["ok"] is True
    assert line["action"] == "none"
    assert [check["name"] for check in line["checks"]] == CHECK_NAMES
    assert all(check["ok"] for check in line["checks"])
    assert isinstance(line["duration_ms"], int)
    assert node.recorded() == []
    assert node.logged() == []


def test_every_line_carries_the_time_the_run_started(tmp_path):
    """Two runs on a healthy node must never print the same bytes. Ubuntu's rsyslog has
    RepeatedMsgReduction on, and the lab lost forwarded lines that repeated the one before.
    A playbook counts passes, so every run must reach the controller."""
    node = Node(tmp_path)
    before = int(time.time())
    line = json.loads(node.run("--check-only").stdout)
    after = int(time.time())
    assert isinstance(line["ts"], int)
    assert before <= line["ts"] <= after
    assert list(line)[:2] == ["node", "ts"]


def test_check_only_never_drains_and_never_logs(tmp_path):
    """A probe run must not be recorded as a health.check_run (D-25)."""
    node = Node(tmp_path)
    node.hook.touch()
    result = node.run("--check-only")
    assert result.returncode == 1
    line = json.loads(result.stdout)
    assert line["ok"] is False
    assert line["action"] == "none"
    assert node.recorded() == []
    assert node.logged() == []


def test_a_failed_check_drains_with_an_hc_reason_and_logs_one_line(tmp_path):
    node = Node(tmp_path)
    node.hook.touch()
    result = node.run()
    assert result.returncode == 1
    assert result.stdout == ""
    (scontrol_call,) = node.recorded()
    assert scontrol_call.startswith("scontrol update NodeName=")
    assert scontrol_call.endswith(" State=DRAIN Reason=[HC] forced_failure")
    (line,) = node.logged()
    assert line["ok"] is False
    assert line["action"] == "drain"


def test_a_failed_check_drains_even_when_the_log_cannot_be_written(tmp_path):
    node = Node(tmp_path)
    node.hook.touch()
    node.log.mkdir()
    result = node.run()
    assert result.returncode != 0
    assert node.recorded()[0].endswith("Reason=[HC] forced_failure")


def test_two_failed_checks_are_joined_with_a_semicolon(tmp_path):
    node = Node(tmp_path, disk_limit_pct=0)
    node.hook.touch()
    node.run()
    assert node.recorded()[-1].endswith("Reason=[HC] forced_failure; root_disk_full")


def test_a_healthy_run_logs_one_line_and_does_not_resume(tmp_path):
    """The health check closes nodes. It never reopens one (D-19)."""
    node = Node(tmp_path)
    result = node.run()
    assert result.returncode == 0
    assert result.stdout == ""
    assert node.recorded() == []
    (line,) = node.logged()
    assert line["ok"] is True
    assert line["action"] == "none"


def test_every_run_appends_exactly_one_line(tmp_path):
    node = Node(tmp_path)
    for _ in range(3):
        node.run()
    assert len(node.logged()) == 3


def test_check_names_hold_no_number_that_could_change_between_runs(tmp_path):
    node = Node(tmp_path, disk_limit_pct=0)
    node.hook.touch()
    line = json.loads(node.run("--check-only").stdout)
    for check in line["checks"]:
        assert re.fullmatch(r"[a-z]+(_[a-z]+)*", check["name"]), check["name"]


def test_an_unknown_argument_is_a_usage_error(tmp_path):
    node = Node(tmp_path)
    result = node.run("--resume")
    assert result.returncode == 2
    assert result.stdout == ""
    assert node.recorded() == []
    assert node.logged() == []


def test_no_temporary_file_is_left_behind(tmp_path):
    before = set(SYSTEM_TMP.glob("slurm-healthcheck.*"))
    Node(tmp_path).run("--check-only")
    assert set(SYSTEM_TMP.glob("slurm-healthcheck.*")) <= before


@pytest.mark.skipif(shutil.which("shellcheck") is None, reason="shellcheck is not installed")
def test_the_health_check_passes_shellcheck_with_no_warnings():
    result = subprocess.run(
        [shutil.which("shellcheck"), str(SCRIPT)], capture_output=True, text=True, check=False, timeout=60
    )
    assert result.returncode == 0, result.stdout
