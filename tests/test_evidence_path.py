"""The evidence path end to end, with no cluster and no socket: the real agent polls
recorded scontrol output, ships through its spool to the real server app, which stores it,
and the timeline reads it back. Then the server goes away for a while and comes back."""

from __future__ import annotations

import io
import json
import os
import tempfile
import urllib.error
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient

from orbit.agent.adapters.slurm import SlurmAdapter
from orbit.agent.client import Client
from orbit.agent.collectors.recorder import NodeCollector
from orbit.agent.config import AgentConfig
from orbit.agent.runner import Agent
from orbit.core import tokens
from orbit.server.app import create_app
from orbit.server.auth import TokenBook
from orbit.store import Store

FIXTURES = Path(__file__).parent / "fixtures" / "slurm-23.11"
IDLE = (FIXTURES / "scontrol-show-node-json.all-idle.as-orbit.json").read_text()
DRAINED = (FIXTURES / "scontrol-show-node-json.drained-by-hc.json").read_text()


class Reply(io.BytesIO):
    def __enter__(self) -> Reply:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


class InProcessServer:
    """Hands the agent's urllib requests to the FastAPI app. While ``down``, it refuses the
    connection like a stopped server."""

    def __init__(self, test_client: TestClient) -> None:
        self.client = test_client
        self.down = False

    def __call__(self, request, timeout):
        if self.down:
            raise urllib.error.URLError(ConnectionRefusedError(111, "Connection refused"))
        path = request.full_url.split("8080", 1)[1]
        response = self.client.post(path, content=request.data, headers=dict(request.header_items()))
        if response.status_code >= 400:
            raise urllib.error.HTTPError(
                request.full_url, response.status_code, "", {}, io.BytesIO(response.content)
            )
        return Reply(response.content)


class Scripted:
    def __init__(self, *outputs: str) -> None:
        self.outputs = list(outputs)

    def __call__(self, argv, timeout):
        return self.outputs.pop(0) if len(self.outputs) > 1 else self.outputs[0]


@pytest.fixture
def world(tmp_path):
    token = tokens.new_token()
    (tmp_path / "tokens.toml").write_text(
        f'[[token]]\nsha256 = "{tokens.token_hash(token)}"\nrole = "agent"\ncell = "slurm-lab"\n'
    )
    with Store(tmp_path / "evidence.db") as store:
        app = create_app(store, TokenBook.load(tmp_path / "tokens.toml"))
        with TestClient(app) as test_client:
            server = InProcessServer(test_client)
            config = AgentConfig(
                cell="slurm-lab",
                scheduler="slurm",
                server_url="http://10.20.1.20:8080",
                token=token,
                spool_dir=tmp_path / "spool",
                poll_seconds=5,
                commit="3f2c1ab",
            )
            yield store, server, config


def test_a_drain_seen_by_the_agent_is_in_the_server_timeline(world):
    store, server, config = world
    agent = Agent(
        config,
        Client(config.server_url, config.token, opener=server),
        [
            NodeCollector(
                SlurmAdapter(run=Scripted(IDLE, DRAINED), scontrol="scontrol"), "slurm-lab", "3f2c1ab"
            )
        ],
    )
    agent.tick(now=1797981990.0)
    agent.tick(now=1797982000.0)
    timeline = store.timeline("slurm-lab", ("node", "compute-01"))
    assert [record["kind"] for record in timeline] == ["node.in_service", "node.out_of_service"]
    assert timeline[1]["payload"]["note"] == "[HC] forced_failure"
    (cell,) = store.cells()
    assert cell["heartbeats"]["agent"]["body"]["collectors"] == {"recorder.nodes": "ok"}


def test_the_server_away_for_two_minutes_loses_nothing_and_duplicates_nothing(world):
    store, server, config = world
    outputs = [IDLE] * 10 + [DRAINED] * 20
    agent = Agent(
        config,
        Client(config.server_url, config.token, opener=server),
        [NodeCollector(SlurmAdapter(run=Scripted(*outputs), scontrol="scontrol"), "slurm-lab", "3f2c1ab")],
    )
    agent.tick(now=1797981000.0)
    server.down = True
    for poll in range(1, 25):
        agent.tick(now=1797981000.0 + 5 * poll)
    assert store.count() == 4
    server.down = False
    agent.tick(now=1797981200.0)
    exported = [json.loads(line) for line in store.export("slurm-lab")]
    ids = [record["id"] for record in exported]
    assert len(ids) == len(set(ids))
    assert [record["kind"] for record in exported if record["subject"]["id"] == "compute-01"] == [
        "node.in_service",
        "node.out_of_service",
    ]
    assert list(config.spool_dir.glob("*.jsonl")) == []


class LabCommands:
    """Answers every read-only command the collectors run with output recorded on the lab."""

    def __init__(self) -> None:
        self.health = (FIXTURES / "orbit-probe-health.root-disk-full.compute-02.json").read_text()

    def __call__(self, argv, timeout):
        program = Path(argv[0]).name
        if program == "scontrol":
            name = "scontrol-show-partition-json.all-idle.as-orbit.json" if "partition" in argv else None
            return (FIXTURES / name).read_text() if name else DRAINED
        if program == "squeue":
            return (FIXTURES / "squeue-json.job-pinned-to-drained-node.as-orbit.json").read_text()
        if program == "sacct":
            return (FIXTURES / "sacct-json.day1-drill-jobs.as-orbit.json").read_text()
        if program == "sacctmgr":
            return (FIXTURES / "sacctmgr-show-event.hc-drain-and-down-by-person.as-orbit.txt").read_text()
        if program == "journalctl":
            return (FIXTURES / "journalctl-slurmctld-json.day1-drills.as-orbit.jsonl").read_text()
        if program == "ssh" and argv[-1] == "node":
            return (FIXTURES / "orbit-probe-node.running.compute-01.json").read_text()
        if program == "ssh" and argv[-1] == "health":
            return self.health.replace("compute-02", "compute-01")
        raise AssertionError(f"unexpected command {argv}")


def test_one_tick_of_every_collector_is_stored_and_none_is_refused(world, tmp_path):
    from orbit.agent.collectors.accounting import EndedJobCollector, NodeEventCollector
    from orbit.agent.collectors.confwatch import ConfigCollector
    from orbit.agent.collectors.journal import HealthLogCollector, JournalCollector
    from orbit.agent.collectors.nodeprobe import NodeProbeCollector
    from orbit.agent.collectors.recorder import JobCollector, PartitionCollector

    store, server, config = world
    run = LabCommands()
    adapter = SlurmAdapter(run=run, scontrol="scontrol", squeue="squeue", sacct="sacct", sacctmgr="sacctmgr")
    logs = tmp_path / "remote" / "compute-02"
    logs.mkdir(parents=True)
    (logs / "slurm-healthcheck.log").write_text("")
    # A config's subject id is its path, at most 128 characters; pytest's folders are longer.
    short = tempfile.TemporaryDirectory(prefix="orbit-e2e-", dir="/tmp")
    conf = Path(short.name) / "slurm.conf"
    conf.write_text((Path(__file__).parent.parent / "farm" / "config" / "slurm.conf").read_text())
    (tmp_path / "probe_key").write_text("not a real key\n")
    journal = JournalCollector("slurmctld", run, "journalctl", "slurm-lab", "3f2c1ab")
    first_line = (
        (FIXTURES / "journalctl-slurmctld-json.day1-drills.as-orbit.jsonl").read_text().splitlines()[0]
    )
    journal.restore({"cursor": json.loads(first_line)["__CURSOR"]})
    health = HealthLogCollector(
        (str(tmp_path / "remote" / "*" / "slurm-healthcheck.log"),),
        "slurm-lab",
        "3f2c1ab",
        owners={os.getuid()},
    )
    collectors = [
        NodeCollector(adapter, "slurm-lab", "3f2c1ab"),
        JobCollector(adapter, "slurm-lab", "3f2c1ab"),
        PartitionCollector(adapter, "slurm-lab", "3f2c1ab"),
        health,
        journal,
        ConfigCollector((str(conf),), tmp_path / "state", "slurm-lab", "3f2c1ab"),
        EndedJobCollector(adapter, "slurm-lab", "3f2c1ab"),
        NodeEventCollector(adapter, "slurm-lab", "3f2c1ab"),
        NodeProbeCollector(
            run, "ssh", "orbit-probe", tmp_path / "probe_key", tmp_path / "known_hosts",
            "slurm-lab", "3f2c1ab",
            connect=lambda host, port, timeout: False,
        ),
    ]  # fmt: skip
    agent = Agent(config, Client(config.server_url, config.token, opener=server), collectors)
    agent.tick(now=1798059500.0)
    drain_line = (FIXTURES / "remote-slurm-healthcheck.drain-lines.day1.log").read_text().splitlines()[0]
    (logs / "slurm-healthcheck.log").write_text(drain_line + "\n")
    agent.tick(now=1798059505.0)
    kinds = {json.loads(line)["kind"] for line in store.export("slurm-lab")}
    assert kinds == {
        "node.out_of_service",
        "job.seen",
        "partition.changed",
        "log.match",
        "config.revision",
        "job.ended",
        "accounting.node_event",
        "probe.node",
        "probe.health_check",
        "health.check_run",
    }
    assert list((config.spool_dir / "rejected").glob("*")) == []
    assert list(config.spool_dir.glob("*.jsonl")) == []
    (cell,) = store.cells()
    assert set(cell["heartbeats"]["agent"]["body"]["collectors"].values()) == {"ok"}
    short.cleanup()
