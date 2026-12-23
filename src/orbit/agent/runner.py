"""The agent's loop: every ``poll_seconds`` each collector whose turn it is reads its source
once, the records go through the spool to the server, the collectors' places are saved, and
a heartbeat says how each collector is doing.

When a collector's source fails, it writes one ``collector.gap`` record when the outage
starts, not one per poll, and its heartbeat says "failing" until the source works again.
A heartbeat that cannot reach the server is skipped: the next one says the same thing.
"""

from __future__ import annotations

import contextlib
import sys
import time
from collections.abc import Sequence
from typing import Any, Protocol

import orbit
from orbit.agent.adapters.base import AdapterError
from orbit.agent.client import ServerUnavailable
from orbit.agent.collectors.base import Collector
from orbit.agent.config import AgentConfig
from orbit.agent.shipper import Shipper
from orbit.agent.spool import Spool
from orbit.agent.state import StateFile
from orbit.core.evidence import make_record


class Server(Protocol):
    def post_evidence(self, cell: str, records: list[dict[str, Any]]) -> tuple[int, int]: ...
    def post_heartbeat(self, cell: str, body: dict[str, Any]) -> None: ...


class Agent:
    def __init__(
        self,
        config: AgentConfig,
        server: Server,
        collectors: Sequence[Collector],
        state: StateFile | None = None,
    ) -> None:
        names = [collector.name for collector in collectors]
        if len(names) != len(set(names)):
            raise ValueError(f"two collectors share a name: {names}")
        self._config = config
        self._server = server
        self._collectors = list(collectors)
        self._shipper = Shipper(Spool(config.spool_dir), server, cell=config.cell, commit=config.commit)
        self._state = state
        self._status: dict[str, str] = {}
        if state is not None:
            saved = state.load()
            if state.problem:
                print(f"orbit-agent: {state.problem}", file=sys.stderr)
            for collector in self._collectors:
                collector.restore(saved.get(collector.name, {}))

    def _gap(self, collector: Collector, error: str, now: float) -> dict[str, Any]:
        return make_record(
            cell=self._config.cell,
            source=collector.source,
            kind="collector.gap",
            subject=("cell", self._config.cell),
            payload={
                "collector": collector.name,
                "command": collector.command(),
                "error": error[:2000],
                "since": now,
            },
            collector=f"{collector.label}@{self._config.commit}",
            observed_at=now,
        )

    def _poll(self, collector: Collector, now: float) -> list[dict[str, Any]]:
        try:
            records = collector.poll(now)
        except AdapterError as error:
            first = not self._status.get(collector.name, "").startswith("failing")
            self._status[collector.name] = f"failing: {error}"[:300]
            return [self._gap(collector, str(error), now)] if first else []
        self._status[collector.name] = "ok"
        return records

    def tick(self, now: float | None = None) -> None:
        moment = time.time() if now is None else now
        records: list[dict[str, Any]] = []
        for collector in self._collectors:
            collector.notice(records)
            if collector.take_turn(moment):
                records += self._poll(collector, moment)
        self._shipper.ship(records)
        if self._state is not None:
            self._state.save({collector.name: collector.save() for collector in self._collectors})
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
