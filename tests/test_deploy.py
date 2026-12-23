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


@pytest.mark.parametrize(
    ("target", "host"),
    [
        ("tunnel", "orbit-01"),
        ("server-deploy", "orbit-01"),
        ("server-token", "orbit-01"),
        ("agent-deploy", "slurm-controller"),
    ],
)
def test_lab_ssh_checks_the_host_key_by_name_so_a_new_address_is_not_trusted(target, host):
    text = (ROOT / "Makefile").read_text()
    recipe = re.search(rf"^{target}:.*?\n((?:\t.*\n?)+)", text, re.M)
    assert recipe, target
    assert f"$(call lab_ssh,{host})" in recipe.group(1)
    assert not re.search(r"(?m)^\t[^#]*\bssh -", recipe.group(1)), "a bare ssh skips the pinned key"
    definition = re.search(r"^lab_ssh\s*=\s*(.*)$", text, re.M)
    assert definition
    assert "HostKeyAlias=$(1)" in definition.group(1)
    assert "UserKnownHostsFile=$(KNOWN_HOSTS)" in definition.group(1)


def add_token_check(entry: str, token_file: Path) -> subprocess.CompletedProcess[str]:
    """Run the check that add-token.sh runs on orbit-01, the same file, with the entry on
    standard input as the Makefile sends it, against a local token file."""
    return subprocess.run(
        [shutil.which("python3") or "python3", "-I", str(COMPOSE / "add-token.py"), str(token_file)],
        input=entry,
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_add_token_hands_its_standard_input_to_the_check():
    """A heredoc that feeds the program to python3 takes standard input, and the entry then
    never arrives. That broke the first real server-token run."""
    text = (COMPOSE / "add-token.sh").read_text()
    calls = [line for line in text.splitlines() if "python3" in line and not line.lstrip().startswith("#")]
    assert calls == ['python3 -I "$COMPOSE_DIR/add-token.py" "$TOKENS"']
    assert "<<" not in text


GOOD_AGENT = (
    '[[token]]\nsha256 = "' + "a" * 64 + '"\nrole = "agent"\ncell = "slurm-lab"\nname = "controller"\n'
)


def test_add_token_takes_one_hash_entry_and_the_server_can_load_the_result(tmp_path):
    pytest.importorskip("fastapi")
    from orbit.server.auth import TokenBook

    token_file = tmp_path / "tokens.toml"
    result = add_token_check(GOOD_AGENT, token_file)
    assert result.returncode == 0, result.stderr
    operator = '[[token]]\nsha256 = "' + "b" * 64 + '"\nrole = "operator"\n'
    assert add_token_check(operator, token_file).returncode == 0
    TokenBook.load(token_file)
    assert token_file.read_text().count("[[token]]") == 2
    assert "already" in add_token_check(GOOD_AGENT, token_file).stdout


@pytest.mark.parametrize(
    "entry",
    [
        "orbit_0123456789abcdefghijklmnopqrstuvwxyzABCDEFG\n",
        '[[token]]\ntoken = "orbit_abc"\nrole = "agent"\n',
        '[[token]]\nsha256 = "abc"\nrole = "agent"\ncell = "slurm-lab"\n',
        '[[token]]\nsha256 = "' + "a" * 64 + '"\nrole = "root"\n',
        '[[token]]\nsha256 = "' + "a" * 64 + '"\nrole = "agent"\n',
        '[[token]]\nsha256 = "' + "a" * 64 + '"\nrole = "agent"\ncell = "Slurm Lab"\n',
        '[[token]]\nsha256 = "' + "a" * 64 + '"\nrole = "viewer"\ncell = "slurm-lab"\n',
        '[[token]]\nsha256 = "' + "a" * 64 + '"\nrole = "viewer"\nname = \'x\\\\\'\n',
        '[[token]]\nsha256 = "'
        + "a" * 64
        + '"\nrole = "viewer"\nname = "orbit_0123456789abcdefghijklmnopqrstuvwxyzABCDEFG"\n',
        '[[token]]\nsha256 = "' + "a" * 64 + '"\nrole = "viewer"\ncell = 5\n',
        '[[token]]\nsha256 = "'
        + "a" * 64
        + '"\nrole = "viewer"\n[[token]]\nsha256 = "'
        + "b" * 64
        + '"\nrole = "viewer"\n',
    ],
    ids=[
        "a-bare-token",
        "token-field",
        "short-hash",
        "unknown-role",
        "agent-without-cell",
        "bad-cell",
        "viewer-with-cell",
        "backslash-name",
        "token-in-name",
        "number-cell",
        "two-entries",
    ],
)
def test_add_token_refuses_anything_else_and_leaves_the_file_alone(tmp_path, entry):
    token_file = tmp_path / "tokens.toml"
    assert add_token_check(GOOD_AGENT, token_file).returncode == 0
    before = token_file.read_text()
    assert add_token_check(entry, token_file).returncode != 0
    assert token_file.read_text() == before
    assert not (tmp_path / "tokens.toml.new").exists()


@pytest.mark.skipif(shutil.which("shellcheck") is None, reason="shellcheck is not installed")
@pytest.mark.parametrize("script", SCRIPTS, ids=lambda path: path.name)
def test_deploy_scripts_pass_shellcheck(script):
    result = subprocess.run(
        [shutil.which("shellcheck"), str(script)], capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, result.stdout
