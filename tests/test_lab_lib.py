"""The shell helpers every fault script will rely on."""

import json
import shutil
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
LIB = ROOT / "lab" / "faults" / "lib.sh"
TEMPLATE = ROOT / "lab" / "faults" / "_template"
BASH = shutil.which("bash")
pytestmark = pytest.mark.skipif(BASH is None, reason="bash is not installed")


def run(script: str, **env: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [BASH, "-c", f'source "{LIB}"\n{script}'],
        capture_output=True,
        text=True,
        timeout=30,
        env={"PATH": "/usr/local/bin:/usr/bin:/bin", **env},
        check=False,
    )


def test_log_and_die_write_to_stderr_only():
    result = run('log "starting"; die "nope"; echo unreachable')
    assert result.returncode == 1
    assert result.stdout == ""
    assert "starting" in result.stderr and "FAIL: nope" in result.stderr


def test_require_env_names_the_missing_variable():
    assert run("require_env LAB_HOST", LAB_HOST="controller").returncode == 0
    missing = run("require_env LAB_HOST")
    assert missing.returncode == 1
    assert "LAB_HOST" in missing.stderr


def test_retry_until_returns_as_soon_as_the_command_succeeds():
    started = time.monotonic()
    assert run("retry_until 10 1 true").returncode == 0
    assert time.monotonic() - started < 5


def test_retry_until_gives_up_after_the_limit():
    started = time.monotonic()
    result = run('retry_until 2 1 false || echo "timed out"')
    assert "timed out" in result.stdout
    assert 1.5 < time.monotonic() - started < 10


@pytest.mark.parametrize("start_cs", [9900, 9950, 9999])
def test_retry_until_never_gives_up_before_its_limit(start_cs):
    """A fake clock in hundredths of a second drives date and sleep, so the test does not
    depend on when in a second it starts. The deadline once came from whole seconds, and a
    run that started at x.99 gave up after about one second of a two second limit."""
    fake_clock = (
        f"clock={start_cs}\n"
        "date() { echo $((clock / 100)); }\n"
        "sleep() { clock=$((clock + $1 * 100)); }\n"
        "attempt() { clock=$((clock + 2)); return 1; }\n"
    )
    result = run(
        fake_clock + 'retry_until 2 1 attempt || true; echo "waited $((clock - ' + str(start_cs) + '))"'
    )
    waited = int(result.stdout.split()[-1])
    assert waited >= 200, f"gave up after {waited / 100} s of a 2 s limit"
    assert waited <= 400


def test_retry_until_keeps_trying_until_the_state_arrives(tmp_path):
    flag = tmp_path / "ready"
    result = run(f'(sleep 1; touch "{flag}") & retry_until 10 1 test -e "{flag}" && echo arrived')
    assert "arrived" in result.stdout


def test_emit_bindings_prints_one_json_object():
    result = run("emit_bindings pinned_job 1234 note 'has \"quotes\" and a space'")
    assert result.returncode == 0
    assert json.loads(result.stdout) == {"pinned_job": "1234", "note": 'has "quotes" and a space'}
    assert result.stdout.count("\n") == 1


def test_emit_bindings_needs_pairs():
    assert run("emit_bindings only_a_key").returncode == 1


@pytest.mark.parametrize(
    "helper", ["on_host controller true", "wait_node_state compute-01 DRAIN 5", "cluster_is_clean"]
)
def test_lab_helpers_say_they_are_not_built_yet(helper):
    result = run(helper)
    assert result.returncode == 1
    assert "Day 3" in result.stderr


@pytest.mark.parametrize("name", ["inject.sh", "clear.sh", "cleanup.sh"])
def test_template_scripts_refuse_to_run_as_they_are(name):
    result = subprocess.run(
        [BASH, str(TEMPLATE / name)], capture_output=True, text=True, timeout=30, check=False
    )
    assert result.returncode == 1
    assert result.stdout == ""
    assert "this is the template" in result.stderr


@pytest.mark.skipif(shutil.which("shellcheck") is None, reason="shellcheck is not installed")
def test_lab_shell_files_pass_shellcheck():
    files = [str(LIB), *(str(path) for path in sorted(TEMPLATE.glob("*.sh")))]
    result = subprocess.run(
        ["shellcheck", "--external-sources", *files],
        capture_output=True,
        text=True,
        timeout=120,
        cwd=ROOT,
        check=False,
    )
    assert result.returncode == 0, result.stdout
