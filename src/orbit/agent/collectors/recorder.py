"""The recorder: scheduler state, polled in one batch, recorded when it changes.

Nodes so far. Jobs and partitions are not built yet: they wait for recorded ``squeue`` and
``scontrol show partition`` output from the lab.

What counts as a change for a node:

- Out of service: its mode, note, who set it, when, its flags, or whether jobs still run on
  it. A draining node that goes idle is recorded, because "drained" is when a playbook may
  act on it.
- In service: its flags, such as ``NOT_RESPONDING``. Jobs starting and ending on it are not
  recorded here; the job records carry that.

The first poll after a start records every node once, with ``before`` null. A node missing
from a poll is not recorded as anything: the recorder does not invent a state.
"""

from __future__ import annotations

from typing import Any

from orbit.agent.adapters.base import NodeState
from orbit.core.evidence import make_record

_BUSY_WORDS = {"ALLOCATED", "MIXED", "IDLE", "COMPLETING"}


def _node_key(node: NodeState) -> tuple[Any, ...]:
    flags = frozenset(part for part in node.native_state.split("+") if part not in _BUSY_WORDS)
    if node.mode is None:
        return ("in", flags)
    return ("out", node.mode, node.note, node.set_by, node.since, flags, node.busy)


class NodeRecorder:
    """Remembers the last state of each node and turns changes into records."""

    def __init__(self, cell: str, collector: str) -> None:
        self._cell = cell
        self._collector = collector
        self._last: dict[str, NodeState] = {}

    def observe(self, nodes: list[NodeState], observed_at: float) -> list[dict[str, Any]]:
        records = []
        for node in nodes:
            previous = self._last.get(node.name)
            if previous is not None and _node_key(previous) == _node_key(node):
                continue
            self._last[node.name] = node
            before = None
            if previous is not None:
                before = {"mode": previous.mode, "native_state": previous.native_state, "note": previous.note}
            if node.mode is None:
                payload: dict[str, Any] = {"native_state": node.native_state, "before": before}
                kind, ts = "node.in_service", None
            else:
                payload = {
                    "mode": node.mode,
                    "busy": node.busy,
                    "note": node.note,
                    "set_by": node.set_by,
                    "since": node.since,
                    "native_state": node.native_state,
                    "before": before,
                }
                kind, ts = "node.out_of_service", node.since
            records.append(
                make_record(
                    cell=self._cell,
                    source="slurm.scontrol",
                    kind=kind,
                    subject=("node", node.name),
                    payload=payload,
                    collector=self._collector,
                    observed_at=observed_at,
                    ts=ts,
                    raw=node.raw,
                )
            )
        return records
