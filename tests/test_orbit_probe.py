"""sbin/orbit-probe, the read-only node probe. The contract is in sbin/README.md.

The probe reads /proc and asks systemctl. Here /proc is a temporary folder and systemctl
is a stand-in, so no test needs a node.
"""

from __future__ import annotations

import ast
import io
import json
import subprocess
import sys
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).parent.parent
PROBE = ROOT / "sbin" / "orbit-probe"

LISTEN = "0A"
ESTABLISHED = "01"
TCP_HEADER = (
    "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n"
)


def load_probe() -> ModuleType:
    loader = SourceFileLoader("orbit_probe", str(PROBE))
    spec = spec_from_loader("orbit_probe", loader)
    assert spec is not None
    module = module_from_spec(spec)
    loader.exec_module(module)
    return module


@pytest.fixture
def probe() -> ModuleType:
    return load_probe()


def tcp_row(port: int, state: str) -> str:
    return f"   0: 00000000:{port:04X} 00000000:0000 {state} 00000000:00000000 00:00000000 00000000 0 0 1\n"


def fake_proc(
    folder: Path, *, rows: str = "", stat: str = "812 (slurmd) S 1 812 812 0", uptime: str = "86400.42 1"
):
    (folder / "net").mkdir(parents=True)
    (folder / "net" / "tcp").write_text(TCP_HEADER + rows, encoding="utf-8")
    (folder / "812").mkdir()
    (folder / "812" / "stat").write_text(stat, encoding="utf-8")
    (folder / "uptime").write_text(uptime, encoding="utf-8")
    return folder


def fake_systemctl(probe: ModuleType, monkeypatch, *, active: bool, pid: str = "812"):
    def run(argv, timeout):
        assert argv[0] == probe.SYSTEMCTL
        if argv[1] == "is-active":
            return subprocess.CompletedProcess(argv, 0 if active else 3, "", "")
        return subprocess.CompletedProcess(argv, 0, pid + "\n", "")

    monkeypatch.setattr(probe, "run", run)


def test_the_state_letter_is_read_after_the_last_parenthesis(probe, tmp_path):
    (tmp_path / "7").mkdir()
    (tmp_path / "7" / "stat").write_text("7 (odd) name)) T 1 7 7 0", encoding="utf-8")
    assert probe.process_state(7, tmp_path) == "T"


def test_a_missing_process_has_no_state(probe, tmp_path):
    assert probe.process_state(99999, tmp_path) is None


def test_a_listening_daemon_port_is_found(probe, tmp_path):
    proc = fake_proc(tmp_path, rows=tcp_row(22, LISTEN) + tcp_row(6818, LISTEN))
    assert probe.port_is_listening(6818, proc) is True


def test_an_established_connection_on_the_port_is_not_listening(probe, tmp_path):
    proc = fake_proc(tmp_path, rows=tcp_row(6818, ESTABLISHED))
    assert probe.port_is_listening(6818, proc) is False


def test_a_port_listening_on_ipv6_only_is_found(probe, tmp_path):
    proc = fake_proc(tmp_path)
    (proc / "net" / "tcp6").write_text(
        TCP_HEADER
        + f"   0: 00000000000000000000000000000000:1AA2 00000000000000000000000000000000:0000 {LISTEN}\n",
        encoding="utf-8",
    )
    assert probe.port_is_listening(6818, proc) is True


def test_a_healthy_node_probe_has_every_field(probe, tmp_path, monkeypatch):
    proc = fake_proc(tmp_path, rows=tcp_row(6818, LISTEN))
    fake_systemctl(probe, monkeypatch, active=True)
    body = probe.node_probe(proc)
    assert set(body) == {
        "node",
        "daemon_unit",
        "daemon_active",
        "daemon_pid",
        "daemon_process_state",
        "port",
        "port_listening",
        "uptime_s",
        "probe_version",
    }
    assert body["daemon_active"] is True
    assert body["daemon_pid"] == 812
    assert body["daemon_process_state"] == "S"
    assert body["port"] == 6818
    assert body["port_listening"] is True
    assert body["uptime_s"] == 86400
    assert body["probe_version"] == 1


def test_a_stopped_daemon_reports_no_pid_and_no_state(probe, tmp_path, monkeypatch):
    proc = fake_proc(tmp_path)
    fake_systemctl(probe, monkeypatch, active=False, pid="0")
    body = probe.node_probe(proc)
    assert body["daemon_active"] is False
    assert body["daemon_pid"] is None
    assert body["daemon_process_state"] is None
    assert body["port_listening"] is False


def test_a_hung_daemon_shows_state_t(probe, tmp_path, monkeypatch):
    proc = fake_proc(tmp_path, rows=tcp_row(6818, LISTEN), stat="812 (slurmd) T 1 812 812 0")
    fake_systemctl(probe, monkeypatch, active=True)
    assert probe.node_probe(proc)["daemon_process_state"] == "T"


def write_health_check(folder: Path, body: str) -> str:
    script = folder / "slurm-healthcheck.sh"
    script.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    script.chmod(0o755)
    return str(script)


def test_the_health_request_returns_the_check_line_even_when_a_check_fails(probe, tmp_path):
    line = {"node": "compute-01", "ok": False, "checks": [], "action": "none", "duration_ms": 3}
    script = write_health_check(tmp_path, f"echo '{json.dumps(line)}'\nexit 1\n")
    assert probe.health_probe(script) == line


def test_the_health_check_is_asked_for_check_only_mode(probe, tmp_path):
    script = write_health_check(tmp_path, 'echo "{\\"args\\": \\"$*\\"}"\n')
    assert probe.health_probe(script) == {"args": "--check-only"}


@pytest.mark.parametrize(
    "body",
    ["echo not json\n", "echo '{}'\necho '{}'\n", "echo '[1]'\n", "echo '{}'\nexit 3\n", "exit 0\n"],
)
def test_a_health_check_with_no_clean_result_is_an_error(probe, tmp_path, body):
    script = write_health_check(tmp_path, body)
    with pytest.raises(probe.ProbeError):
        probe.health_probe(script)


@pytest.mark.parametrize("request_text", ["id", "node; id", "health --resume", "../../bin/sh", "NODE"])
def test_any_other_request_is_refused(probe, request_text):
    assert probe.answer(request_text) == ({"error": "unknown request"}, 2)


def run_main(probe: ModuleType, monkeypatch, request: str | None) -> tuple[int, str]:
    if request is None:
        monkeypatch.delenv("SSH_ORIGINAL_COMMAND", raising=False)
    else:
        monkeypatch.setenv("SSH_ORIGINAL_COMMAND", request)
    out = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    status = probe.main()
    return status, out.getvalue()


def test_main_prints_exactly_one_json_object(probe, monkeypatch):
    status, printed = run_main(probe, monkeypatch, "rm -rf /")
    assert status == 2
    assert printed.count("\n") == 1
    assert json.loads(printed) == {"error": "unknown request"}


def test_a_failure_inside_the_probe_prints_fixed_text(probe, monkeypatch):
    def broken(request):
        raise OSError("/proc/secret/path: permission denied")

    monkeypatch.setattr(probe, "answer", broken)
    status, printed = run_main(probe, monkeypatch, None)
    assert status == 1
    assert json.loads(printed) == {"error": "probe failed"}


def test_the_probe_imports_only_the_standard_library():
    tree = ast.parse(PROBE.read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert imported <= set(sys.stdlib_module_names) | {"__future__"}


def test_the_probe_only_asks_systemctl_to_read():
    """Every argument list the probe builds is fixed text. systemctl is only asked to read."""
    tree = ast.parse(PROBE.read_text(encoding="utf-8"))
    words = {
        element.value
        for node in ast.walk(tree)
        if isinstance(node, ast.List)
        for element in node.elts
        if isinstance(element, ast.Constant) and isinstance(element.value, str)
    }
    assert words <= {"is-active", "--quiet", "show", "--property=MainPID", "--value", "--check-only"}
