"""The agent's loop: every ``poll_seconds`` each collector whose turn it is reads its source
once, the records go through the spool to the server, the collectors' places are saved, and
a heartbeat says how each collector is doing.

When a collector's source fails, it writes one ``collector.gap`` record when the outage
starts, not one per poll, and its heartbeat says "failing" until the source works again.
Every record is checked against the contract before it goes into the spool. One that fails
is replaced by a ``collector.gap`` naming the problem, because the server takes a batch whole
or not at all and one bad record would cost the whole tick.
A heartbeat that cannot reach the server is skipped: the next one says the same thing.
"""

from __future__ import annotations

import contextlib
import json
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
from orbit.core.evidence import RAW_LIMIT, check_record, make_record


class Server(Protocol):
    def post_evidence(self, cell: str, records: list[dict[str, Any]]) -> tuple[int, int]: ...
    def post_heartbeat(self, cell: str, body: dict[str, Any]) -> None: ...


MAX_RECORD_CHARS = 256 * 1024


def _problems(record: dict[str, Any]) -> list[str]:
    """What breaks the contract in one record, including a size the server would refuse."""
    try:
        problems = check_record(record)
        size = len(json.dumps(record))
    except (OverflowError, TypeError, ValueError) as error:
        return [f"cannot be checked: {type(error).__name__}: {error}"]
    if size > MAX_RECORD_CHARS:
        problems.append(f"record is larger than {MAX_RECORD_CHARS} characters")
    return problems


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
        self._pending: list[str] = []
        if state is not None:
            saved = state.load()
            if state.problem:
                print(f"orbit-agent: {state.problem}", file=sys.stderr)
                self._pending.append(state.problem)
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
        # Broad on purpose: one collector's bug or bad input must not stop the others. The
        # failure is recorded as that collector's gap, never swallowed.
        except Exception as error:
            text = str(error) if isinstance(error, AdapterError) else f"{type(error).__name__}: {error}"
            first = not self._status.get(collector.name, "").startswith("failing")
            self._status[collector.name] = f"failing: {text}"[:300]
            return [self._gap(collector, text, now)] if first else []
        checked = [(record, _problems(record)) for record in records]
        good = [record for record, problems in checked if not problems]
        if len(good) == len(records):
            self._status[collector.name] = "ok"
            return records
        # The server takes a batch whole or not at all, so one record that breaks the contract
        # would cost every collector's records in this tick. It is replaced by a gap instead.
        bad = [record for record, problems in checked if problems]
        problems = sorted({problem for _, found in checked for problem in found})
        error = f"dropped {len(bad)} record(s) that break the contract: " + "; ".join(problems)
        self._status[collector.name] = error[:300]
        gap = self._gap(collector, error, now)
        gap["raw"] = json.dumps(bad[0], sort_keys=True)[:RAW_LIMIT]
        return [*good, gap]

    def tick(self, now: float | None = None) -> None:
        moment = time.time() if now is None else now
        records: list[dict[str, Any]] = []
        for problem in self._pending:
            # Collectors that lost their place start fresh, so records may be missing or repeated.
            records.append(
                make_record(
                    cell=self._config.cell,
                    source="orbit.agent",
                    kind="collector.gap",
                    subject=("cell", self._config.cell),
                    payload={"collector": "state", "command": "read the state file", "error": problem,
                             "since": moment},
                    collector=f"agent@{self._config.commit}",
                    observed_at=moment,
                )
            )  # fmt: skip
        self._pending = []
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
