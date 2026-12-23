"""The evidence path end to end, with no cluster and no socket: the real agent polls
recorded scontrol output, ships through its spool to the real server app, which stores it,
and the timeline reads it back. Then the server goes away for a while and comes back."""

from __future__ import annotations

import io
import json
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
