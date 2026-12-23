"""The agent's loop: one batched poll every ``poll_seconds``, records shipped through the
spool, and a heartbeat.

When a command fails, the collector writes one ``collector.gap`` record when the outage
starts, not one per poll, and its heartbeat says "failing" until the command works again.
A heartbeat that cannot reach the server is skipped: the next one says the same thing.
"""

from __future__ import annotations

import contextlib
import time
from typing import Any, Protocol

import orbit
from orbit.agent.adapters.base import AdapterError
from orbit.agent.adapters.slurm import SlurmAdapter
from orbit.agent.client import ServerUnavailable
from orbit.agent.collectors.recorder import NodeRecorder
from orbit.agent.config import AgentConfig
from orbit.agent.shipper import Shipper
from orbit.agent.spool import Spool
from orbit.core.evidence import make_record


class Server(Protocol):
    def post_evidence(self, cell: str, records: list[dict[str, Any]]) -> tuple[int, int]: ...
    def post_heartbeat(self, cell: str, body: dict[str, Any]) -> None: ...


class Agent:
    def __init__(self, config: AgentConfig, adapter: SlurmAdapter, server: Server) -> None:
        self._config = config
        self._adapter = adapter
        self._server = server
        self._shipper = Shipper(Spool(config.spool_dir), server, cell=config.cell, commit=config.commit)
        self._nodes = NodeRecorder(cell=config.cell, collector=f"recorder@{config.commit}")
        self._status: dict[str, str] = {}

    def _gap(self, collector: str, source: str, command: str, error: str, now: float) -> dict[str, Any]:
        return make_record(
            cell=self._config.cell,
            source=source,
            kind="collector.gap",
            subject=("cell", self._config.cell),
            payload={"collector": collector, "command": command, "error": error[:2000], "since": now},
            collector=f"{collector}@{self._config.commit}",
            observed_at=now,
        )

    def _poll_nodes(self, now: float) -> list[dict[str, Any]]:
        try:
            nodes = self._adapter.nodes()
        except AdapterError as error:
            first = not self._status.get("recorder", "").startswith("failing")
            self._status["recorder"] = f"failing: {error}"[:300]
            if not first:
                return []
            command = " ".join(["scontrol", *self._adapter.node_command()[1:]])
            return [self._gap("recorder", "slurm.scontrol", command, str(error), now)]
        self._status["recorder"] = "ok"
        return self._nodes.observe(nodes, observed_at=now)

    def tick(self, now: float | None = None) -> None:
        moment = time.time() if now is None else now
        self._shipper.ship(self._poll_nodes(moment))
        beat = {
            "version": orbit.__version__,
            "commit": self._config.commit,
            "collectors": dict(self._status),
            "spool_pending": len(self._shipper.spool.pending()),
            "dropped": self._shipper.dropped,
            "rejected_pruned": self._shipper.spool.pruned,
        }
        # A missed heartbeat is not kept: the next one says the same thing.
        with contextlib.suppress(ServerUnavailable):
            self._server.post_heartbeat(self._config.cell, beat)
