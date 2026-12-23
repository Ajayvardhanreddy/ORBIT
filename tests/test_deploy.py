"""Promises the deploy files make: the agent runs as orbit with no way to gain privileges, the
server runs unprivileged with a read-only token file, and only committed files are shipped."""

from __future__ import annotations

import re
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
SITE = ROOT / "deploy" / "site"
COMPOSE = ROOT / "deploy" / "compose"
SCRIPTS = [COMPOSE / "deploy-on-host.sh", COMPOSE / "add-token.sh", SITE / "install-agent.sh"]


def unit_settings() -> dict[str, list[str]]:
    settings: dict[str, list[str]] = {}
    for line in (SITE / "orbit-agent.service").read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            key, _, value = line.partition("=")
            settings.setdefault(key.strip(), []).append(value.strip())
    return settings


def test_the_agent_runs_as_orbit_and_can_never_gain_privileges():
    unit = unit_settings()
    assert unit["User"] == ["orbit"]
    assert unit["Group"] == ["orbit"]
    assert unit["NoNewPrivileges"] == ["yes"]
    assert unit["CapabilityBoundingSet"] == [""]
    assert unit["AmbientCapabilities"] == [""]
    assert unit["ProtectSystem"] == ["strict"]
    assert unit["ReadWritePaths"] == ["/var/lib/orbit-agent"]


def test_the_agent_launcher_runs_python_isolated_from_the_root_owned_copy():
    text = (SITE / "orbit-agent").read_text()
    assert text.splitlines()[0] == "#!/usr/bin/python3 -I"
    assert 'sys.path.insert(0, "/opt/orbit/lib")' in text


def test_the_installer_never_writes_a_sudo_rule_or_prints_a_token():
    text = (SITE / "install-agent.sh").read_text()
    assert "sudoers" not in text
    assert "set -x" not in text
    assert 'cat "$TOKEN_FILE"' not in text and "cat $TOKEN_FILE" not in text
    assert 'chmod 0600 "$TOKEN_FILE"' in text


def test_the_sample_agent_config_has_every_field_of_the_contract():
    sample = tomllib.loads((SITE / "agent.toml.example").read_text())
    contract = (ROOT / "docs" / "DATA_CONTRACTS.md").read_text()
    block = re.search(r"`/etc/orbit/agent.toml`, read by the agent:\n\n```toml\n(.*?)```", contract, re.S)
    assert block
    documented = tomllib.loads(block.group(1))
    assert set(documented) <= set(sample)
    assert sample["journal"] == documented["journal"]
    assert sample["probe"] == documented["probe"]


def test_the_server_image_runs_as_an_unprivileged_user():
    lines = (COMPOSE / "Dockerfile").read_text().splitlines()
    users = [line.split()[1] for line in lines if line.startswith("USER ")]
    assert users == ["orbit"]
    assert not any(line.startswith("COPY") and ("token" in line or ".env" in line) for line in lines)


def test_the_server_container_is_locked_down_and_reads_tokens_read_only():
    text = (COMPOSE / "compose.yaml").read_text()
    assert "privileged" not in text
    assert "no-new-privileges:true" in text
    assert re.search(r"cap_drop:\n\s+- ALL", text)
    assert "read_only: true" in text
    assert "/etc/orbit-server/tokens.toml:/etc/orbit-server/tokens.toml:ro" in text
    assert text.count("orbit-server:\n") == 1


def test_deploys_ship_only_committed_files():
    text = (ROOT / "Makefile").read_text()
    for target in ("server-deploy", "agent-deploy"):
        recipe = re.search(rf"^{target}:.*?\n((?:\t.*\n?)+)", text, re.M)
        assert recipe, target
        assert "git archive --format=tar HEAD" in recipe.group(1)
        assert not re.search(r"(?<![\w-])rm\s", recipe.group(1))


def add_token_check(entry: str) -> subprocess.CompletedProcess[str]:
    """Run the entry check that add-token.sh runs on orbit-01, on one input."""
    text = (COMPOSE / "add-token.sh").read_text()
    code = re.search(r"python3 -I -c '\n(.*?)\n'\)", text, re.S)
    assert code, "the check moved"
    return subprocess.run(
        [shutil.which("python3") or "python3", "-I", "-c", code.group(1)],
        input=entry,
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_add_token_takes_one_hash_entry():
    entry = '[[token]]\nsha256 = "' + "a" * 64 + '"\nrole = "agent"\ncell = "slurm-lab"\n'
    result = add_token_check(entry)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0] == "[[token]]"


@pytest.mark.parametrize(
    "entry",
    [
        "orbit_0123456789abcdefghijklmnopqrstuvwxyzABCDEFG\n",
        '[[token]]\ntoken = "orbit_abc"\nrole = "agent"\n',
        '[[token]]\nsha256 = "abc"\nrole = "agent"\n',
        '[[token]]\nsha256 = "' + "a" * 64 + '"\nrole = "root"\n',
        '[[token]]\nsha256 = "'
        + "a" * 64
        + '"\nrole = "viewer"\n[[token]]\nsha256 = "'
        + "b" * 64
        + '"\nrole = "viewer"\n',
    ],
)
def test_add_token_refuses_anything_else_so_a_pasted_token_is_never_stored(entry):
    assert add_token_check(entry).returncode != 0


@pytest.mark.skipif(shutil.which("shellcheck") is None, reason="shellcheck is not installed")
@pytest.mark.parametrize("script", SCRIPTS, ids=lambda path: path.name)
def test_deploy_scripts_pass_shellcheck(script):
    result = subprocess.run(
        [shutil.which("shellcheck"), str(script)], capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, result.stdout
