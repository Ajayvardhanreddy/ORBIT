"""The agent's loop, config and command runner, with a fake adapter and a fake server."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from orbit.agent.adapters.base import AdapterError
from orbit.agent.adapters.slurm import SlurmAdapter, run_command
from orbit.agent.client import ServerUnavailable
from orbit.agent.collectors.base import Collector
from orbit.agent.collectors.recorder import NodeCollector
from orbit.agent.config import AgentConfig, ConfigError, load_config
from orbit.agent.runner import Agent
from orbit.agent.state import StateFile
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
    nodes = NodeCollector(SlurmAdapter(run=commands, scontrol="/usr/bin/scontrol"), "slurm-lab", "3f2c1ab")
    return Agent(config(tmp_path), server, [nodes])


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
    assert beat["collectors"] == {"recorder.nodes": "ok"}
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
    assert gap["payload"]["collector"] == "recorder.nodes"
    assert gap["collector"] == "recorder@3f2c1ab"
    assert gap["payload"]["command"] == "scontrol -a show node --json"
    assert "Unable to contact" in gap["payload"]["error"]
    assert gap["payload"]["since"] == 1005.0
    assert check_record(gap) == []
    assert server.records[-1]["kind"] == "node.out_of_service"
    assert server.heartbeats[1]["collectors"]["recorder.nodes"].startswith("failing")
    assert server.heartbeats[-1]["collectors"]["recorder.nodes"] == "ok"


def test_a_server_outage_keeps_the_records_for_later(tmp_path):
    commands, server = ScriptedCommands(IDLE, DRAINED), FakeServer()
    runner = agent(tmp_path, commands, server)
    server.down = True
    runner.tick(now=1000.0)
    assert server.records == []
    server.down = False
    runner.tick(now=1005.0)
    assert [record["kind"] for record in server.records] == ["node.in_service"] * 4 + ["node.out_of_service"]


class Counting(Collector):
    """Writes nothing, counts its polls, and keeps the count as its place."""

    name = "counting"
    label = "counting"
    every = 60.0

    def __init__(self) -> None:
        super().__init__()
        self.count = 0
        self.seen: list[int] = []

    def command(self) -> str:
        return "count"

    def poll(self, now: float) -> list[dict]:
        self.count += 1
        return []

    def notice(self, records: list[dict]) -> None:
        self.seen.append(len(records))

    def save(self) -> dict:
        return {"count": self.count}

    def restore(self, saved: dict) -> None:
        self.count = saved.get("count", 0)


def test_a_collector_polls_only_when_its_turn_comes(tmp_path):
    counting = Counting()
    runner = Agent(config(tmp_path), FakeServer(), [counting])
    for second in (0, 30, 59, 60, 61, 125):
        runner.tick(now=1000.0 + second)
    assert counting.count == 3


def test_a_later_collector_sees_the_records_of_the_earlier_ones_in_the_same_tick(tmp_path):
    counting = Counting()
    nodes = NodeCollector(SlurmAdapter(run=ScriptedCommands(IDLE), scontrol="scontrol"), "slurm-lab", "x1y2")
    Agent(config(tmp_path), FakeServer(), [nodes, counting]).tick(now=1000.0)
    assert counting.seen == [4]


def test_places_are_saved_after_each_tick_and_restored_by_the_next_agent(tmp_path):
    state = StateFile(tmp_path / "state" / "collectors.json")
    first = Counting()
    runner = Agent(config(tmp_path), FakeServer(), [first], state=state)
    runner.tick(now=1000.0)
    runner.tick(now=1100.0)
    assert json.loads(state.path.read_text()) == {"counting": {"count": 2}}
    second = Counting()
    Agent(config(tmp_path), FakeServer(), [second], state=StateFile(state.path))
    assert second.count == 2


def test_an_unreadable_state_file_is_set_aside_and_the_agent_starts_fresh(tmp_path, capsys):
    path = tmp_path / "collectors.json"
    path.write_text("not json")
    fresh = Counting()
    Agent(config(tmp_path), FakeServer(), [fresh], state=StateFile(path))
    assert fresh.count == 0
    assert (tmp_path / "collectors.unreadable").read_text() == "not json"
    assert "set aside" in capsys.readouterr().err


def test_two_collectors_with_one_name_are_refused(tmp_path):
    with pytest.raises(ValueError, match="share a name"):
        Agent(config(tmp_path), FakeServer(), [Counting(), Counting()])


class Malformed(Collector):
    """Writes one record that breaks the contract: a subject id longer than 128 characters."""

    name = "malformed"
    label = "malformed"
    source = "slurm.conf"

    def command(self) -> str:
        return "read /" + "x" * 140

    def poll(self, now: float) -> list[dict]:
        from orbit.core.evidence import make_record

        return [
            make_record(
                cell="slurm-lab", source="slurm.conf", kind="config.revision",
                subject=("config", "/" + "x" * 140),
                payload={"path": "/x", "sha256": "0" * 64, "previous_sha256": None, "diff": None,
                         "changed_keys": []},
                collector="malformed@3f2c1ab", observed_at=now,
            )
        ]  # fmt: skip


def test_a_record_that_breaks_the_contract_becomes_a_gap_and_costs_no_other_record(tmp_path):
    """The server takes a batch whole or not at all. One bad record from one collector once
    had a whole tick of every collector's records set aside as rejected."""
    server = FakeServer()
    nodes = NodeCollector(
        SlurmAdapter(run=ScriptedCommands(IDLE), scontrol="scontrol"), "slurm-lab", "3f2c1ab"
    )
    Agent(config(tmp_path), server, [nodes, Malformed()]).tick(now=1000.0)
    kinds = [record["kind"] for record in server.records]
    assert kinds == ["node.in_service"] * 4 + ["collector.gap"]
    gap = server.records[-1]
    assert gap["payload"]["collector"] == "malformed"
    assert "subject: id must be 1 to 128 characters" in gap["payload"]["error"]
    assert all(check_record(record) == [] for record in server.records)
    assert server.heartbeats[-1]["collectors"]["malformed"].startswith("dropped 1 record")


def test_run_command_returns_output_and_turns_every_failure_into_an_adapter_error():
    assert run_command([sys.executable, "-c", "print('hi')"], timeout=10) == "hi\n"
    with pytest.raises(AdapterError, match="exit 3"):
        run_command([sys.executable, "-c", "import sys; sys.stderr.write('bad'); sys.exit(3)"], timeout=10)
    with pytest.raises(AdapterError, match="not found"):
        run_command(["/nonexistent/scontrol", "show"], timeout=10)
    with pytest.raises(AdapterError, match="timed out"):
        run_command([sys.executable, "-c", "import time; time.sleep(5)"], timeout=0.2)


def test_the_agent_builds_every_collector_from_the_contract_config(tmp_path):
    from orbit.agent.collectors import build_collectors

    collectors = build_collectors(load_config(write_config(tmp_path)), SlurmAdapter())
    assert [collector.name for collector in collectors] == [
        "recorder.nodes",
        "recorder.jobs",
        "recorder.partitions",
        "journal.health",
        "journal.slurmctld",
        "confwatch",
        "accounting.jobs",
        "accounting.events",
        "nodeprobe",
    ]
    assert len({collector.name for collector in collectors}) == len(collectors)


def test_commands_run_in_utc_so_slurm_times_mean_one_thing():
    output = run_command([sys.executable, "-c", "import os; print(os.environ['TZ'])"], timeout=10)
    assert output.strip() == "UTC"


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
    assert loaded.health_logs == ("/var/log/remote/*/slurm-healthcheck.log",)
    assert loaded.journal_units == ("slurmctld",)
    assert str(loaded.state_dir) == "/var/lib/orbit-agent/state"


@pytest.mark.parametrize(
    ("changes", "problem"),
    [
        ({"cell": '"Slurm Lab"'}, "cell"),
        ({"scheduler": '"pbs"'}, "scheduler"),
        ({"server_url": '"file:///x"'}, "server_url"),
        ({"poll_seconds": "0"}, "poll_seconds"),
        ({"commit": '"not a commit!"'}, "commit"),
        ({"journal.health_logs": '["relative/*.log"]'}, "journal.health_logs"),
        ({"journal.units": '["slurmctld; id"]'}, "journal.units"),
        ({"journal.units": '"slurmctld"'}, "journal.units"),
        ({"confwatch.paths": '["slurm.conf"]'}, "confwatch.paths"),
        ({"probe": '"orbit-probe"'}, "probe"),
        ({"probe.user": '"-oProxyCommand=id"'}, "probe.user"),
        ({"probe.known_hosts": '"/var/lib/orbit agent/known_hosts"'}, "probe.known_hosts"),
        ({"probe.ssh_key": '"/var/lib/%u/key"'}, "probe.ssh_key"),
        ({"confwatch.paths": json.dumps(["/" + "x" * 128])}, "confwatch.paths"),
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


class Broken(Collector):
    """A collector with a bug: it raises something that is not an AdapterError."""

    name = "broken"
    label = "broken"

    def command(self) -> str:
        return "broken"

    def poll(self, now: float) -> list[dict]:
        raise OverflowError("int too large to convert to float")


def test_a_collector_that_crashes_is_a_gap_and_the_agent_keeps_going(tmp_path):
    server = FakeServer()
    nodes = NodeCollector(
        SlurmAdapter(run=ScriptedCommands(IDLE), scontrol="scontrol"), "slurm-lab", "3f2c1ab"
    )
    runner = Agent(config(tmp_path), server, [Broken(), nodes])
    runner.tick(now=1000.0)
    runner.tick(now=1005.0)
    gaps = [record for record in server.records if record["kind"] == "collector.gap"]
    assert len(gaps) == 1
    assert gaps[0]["payload"]["collector"] == "broken"
    assert "OverflowError" in gaps[0]["payload"]["error"]
    assert [record["kind"] for record in server.records].count("node.in_service") == 4
    assert server.heartbeats[-1]["collectors"]["broken"].startswith("failing")


class Huge(Malformed):
    name = "huge"

    def poll(self, now: float) -> list[dict]:
        from orbit.core.evidence import make_record

        return [
            make_record(
                cell="slurm-lab", source="slurm.conf", kind="config.revision",
                subject=("config", "/etc/x.conf"),
                payload={"path": "/etc/x.conf", "sha256": "0" * 64, "previous_sha256": None,
                         "diff": "x" * 600_000, "changed_keys": []},
                collector="huge@3f2c1ab", observed_at=now,
            )
        ]  # fmt: skip


def test_a_record_too_large_for_the_server_becomes_a_gap(tmp_path):
    server = FakeServer()
    Agent(config(tmp_path), server, [Huge()]).tick(now=1000.0)
    (gap,) = server.records
    assert gap["kind"] == "collector.gap"
    assert "larger than" in gap["payload"]["error"]


def test_a_state_file_that_was_set_aside_is_written_down_as_a_gap(tmp_path):
    path = tmp_path / "collectors.json"
    path.write_text("not json")
    server = FakeServer()
    Agent(config(tmp_path), server, [Counting()], state=StateFile(path)).tick(now=1000.0)
    (gap,) = server.records
    assert gap["kind"] == "collector.gap"
    assert gap["source"] == "orbit.agent"
    assert gap["payload"]["collector"] == "state"
    assert "set aside" in gap["payload"]["error"]
    assert check_record(gap) == []


def test_command_output_that_is_not_utf8_is_read_not_fatal():
    output = run_command(
        [sys.executable, "-c", "import sys; sys.stdout.buffer.write(b'job\\xffname')"], timeout=10
    )
    assert output == "job\ufffdname"


def test_a_failed_command_keeps_its_exit_code_and_whole_stderr():
    from orbit.agent.adapters.base import CommandError

    script = "import sys; sys.stderr.write('x' * 900 + ' Permission denied'); sys.exit(255)"
    with pytest.raises(CommandError) as caught:
        run_command([sys.executable, "-c", script], timeout=10)
    assert caught.value.returncode == 255
    assert caught.value.stderr.endswith("Permission denied")
