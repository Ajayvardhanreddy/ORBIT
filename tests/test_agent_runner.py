"""The agent's loop, config and command runner, with a fake adapter and a fake server."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from orbit.agent.adapters.base import AdapterError
from orbit.agent.adapters.slurm import SlurmAdapter, run_command
from orbit.agent.client import ServerUnavailable
from orbit.agent.config import AgentConfig, ConfigError, load_config
from orbit.agent.runner import Agent
from orbit.core import tokens
from orbit.core.evidence import check_record

FIXTURES = Path(__file__).parent / "fixtures" / "slurm-23.11"
IDLE = (FIXTURES / "scontrol-show-node-json.all-idle.as-orbit.json").read_text()
DRAINED = (FIXTURES / "scontrol-show-node-json.drained-by-hc.json").read_text()


class FakeServer:
    def __init__(self) -> None:
        self.records: list[dict] = []
        self.heartbeats: list[dict] = []
        self.down = False

    def post_evidence(self, cell, records):
        if self.down:
            raise ServerUnavailable("down")
        self.records += records
        return len(records), 0

    def post_heartbeat(self, cell, body):
        if self.down:
            raise ServerUnavailable("down")
        self.heartbeats.append(body)


class ScriptedCommands:
    """Answers scontrol with the next scripted output, or raises AdapterError."""

    def __init__(self, *outputs: str | Exception) -> None:
        self.outputs = list(outputs)
        self.calls: list[list[str]] = []

    def __call__(self, argv: list[str], timeout: float) -> str:
        self.calls.append(argv)
        output = self.outputs.pop(0) if len(self.outputs) > 1 else self.outputs[0]
        if isinstance(output, Exception):
            raise output
        return output


def config(tmp_path: Path) -> AgentConfig:
    return AgentConfig(
        cell="slurm-lab",
        scheduler="slurm",
        server_url="http://10.20.1.20:8080",
        token="orbit_x",
        spool_dir=tmp_path / "spool",
        poll_seconds=5,
        commit="3f2c1ab",
    )


def agent(tmp_path: Path, commands: ScriptedCommands, server: FakeServer) -> Agent:
    return Agent(config(tmp_path), SlurmAdapter(run=commands, scontrol="/usr/bin/scontrol"), server)


def test_one_poll_runs_one_batched_command_with_all_and_ships_the_records(tmp_path):
    commands, server = ScriptedCommands(IDLE), FakeServer()
    agent(tmp_path, commands, server).tick(now=1000.0)
    assert commands.calls == [["/usr/bin/scontrol", "-a", "show", "node", "--json"]]
    assert [record["kind"] for record in server.records] == ["node.in_service"] * 4
    assert all(check_record(record) == [] for record in server.records)
    assert all(record["collector"] == "recorder@3f2c1ab" for record in server.records)


def test_the_heartbeat_says_how_each_collector_is_doing(tmp_path):
    server = FakeServer()
    agent(tmp_path, ScriptedCommands(IDLE), server).tick(now=1000.0)
    (beat,) = server.heartbeats
    assert beat["commit"] == "3f2c1ab"
    assert beat["collectors"] == {"recorder": "ok"}
    assert beat["spool_pending"] == 0


def test_a_failing_command_is_one_gap_record_per_outage_not_one_per_poll(tmp_path):
    failure = AdapterError("scontrol show node: Unable to contact slurm controller")
    commands, server = ScriptedCommands(IDLE, failure, failure, failure, DRAINED), FakeServer()
    runner = agent(tmp_path, commands, server)
    for second in range(5):
        runner.tick(now=1000.0 + 5 * second)
    gaps = [record for record in server.records if record["kind"] == "collector.gap"]
    (gap,) = gaps
    assert gap["source"] == "slurm.scontrol"
    assert gap["subject"] == {"type": "cell", "id": "slurm-lab"}
    assert gap["payload"]["collector"] == "recorder"
    assert gap["payload"]["command"] == "scontrol -a show node --json"
    assert "Unable to contact" in gap["payload"]["error"]
    assert gap["payload"]["since"] == 1005.0
    assert check_record(gap) == []
    assert server.records[-1]["kind"] == "node.out_of_service"
    assert server.heartbeats[1]["collectors"]["recorder"].startswith("failing")
    assert server.heartbeats[-1]["collectors"]["recorder"] == "ok"


def test_a_server_outage_keeps_the_records_for_later(tmp_path):
    commands, server = ScriptedCommands(IDLE, DRAINED), FakeServer()
    runner = agent(tmp_path, commands, server)
    server.down = True
    runner.tick(now=1000.0)
    assert server.records == []
    server.down = False
    runner.tick(now=1005.0)
    assert [record["kind"] for record in server.records] == ["node.in_service"] * 4 + ["node.out_of_service"]


def test_run_command_returns_output_and_turns_every_failure_into_an_adapter_error():
    assert run_command([sys.executable, "-c", "print('hi')"], timeout=10) == "hi\n"
    with pytest.raises(AdapterError, match="exit 3"):
        run_command([sys.executable, "-c", "import sys; sys.stderr.write('bad'); sys.exit(3)"], timeout=10)
    with pytest.raises(AdapterError, match="not found"):
        run_command(["/nonexistent/scontrol", "show"], timeout=10)
    with pytest.raises(AdapterError, match="timed out"):
        run_command([sys.executable, "-c", "import time; time.sleep(5)"], timeout=0.2)


def write_config(tmp_path: Path, token_mode: int = 0o600, **changes: str) -> Path:
    token_path = tmp_path / "agent.token"
    token_path.write_text(tokens.new_token() + "\n")
    token_path.chmod(token_mode)
    values = {
        "cell": '"slurm-lab"',
        "scheduler": '"slurm"',
        "server_url": '"http://10.20.1.20:8080"',
        "token_file": json.dumps(str(token_path)),
        "spool_dir": json.dumps(str(tmp_path / "spool")),
        "poll_seconds": "5",
    }
    values.update(changes)
    path = tmp_path / "agent.toml"
    path.write_text("".join(f"{key} = {value}\n" for key, value in values.items() if value is not None))
    return path


def test_the_config_from_the_contract_loads(tmp_path):
    loaded = load_config(write_config(tmp_path))
    assert loaded.cell == "slurm-lab"
    assert loaded.poll_seconds == 5
    assert tokens.looks_like_token(loaded.token)
    assert loaded.commit == "unknown"


@pytest.mark.parametrize(
    ("changes", "problem"),
    [
        ({"cell": '"Slurm Lab"'}, "cell"),
        ({"scheduler": '"pbs"'}, "scheduler"),
        ({"server_url": '"file:///x"'}, "server_url"),
        ({"poll_seconds": "0"}, "poll_seconds"),
        ({"commit": '"not a commit!"'}, "commit"),
    ],
)
def test_a_bad_config_is_refused_with_the_field_named(tmp_path, changes, problem):
    with pytest.raises(ConfigError, match=problem):
        load_config(write_config(tmp_path, **changes))


def test_a_token_file_others_can_read_is_refused(tmp_path):
    with pytest.raises(ConfigError, match="others"):
        load_config(write_config(tmp_path, token_mode=0o640))


def test_the_entry_point_stops_at_once_on_a_bad_config(tmp_path, capsys):
    from orbit.agent.__main__ import main

    assert main([str(tmp_path / "missing.toml")]) == 2
    assert "cannot read" in capsys.readouterr().err
