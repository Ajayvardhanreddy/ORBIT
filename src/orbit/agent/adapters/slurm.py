"""The Slurm adapter: read-only client commands and their JSON output.

Every query passes ``-a`` (``--all``). On the lab the agent's user is not in the group the
partitions admit, and without ``-a`` Slurm hides those partitions and their nodes from it
(tests/fixtures/slurm-23.11/sinfo-json.without-all.as-orbit.json, docs/DECISIONS.md D-28).

Node states, as Slurm 23.11.4 printed them on the lab: ``state`` is a list such as
``["IDLE", "DRAIN"]`` or ``["DOWN", "NOT_RESPONDING"]``, the first item the base state and the
rest flags. Times are objects ``{"set", "infinite", "number"}``, where 0 means not set.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from collections.abc import Callable
from typing import Any

from orbit.agent.adapters.base import AdapterError, NodeState

__all__ = ["AdapterError", "NodeState", "SlurmAdapter", "parse_nodes", "run_command"]

BUSY_BASES = {"ALLOCATED", "MIXED"}
BUSY_FLAGS = {"COMPLETING"}


def load_json(text: str, command: str) -> dict[str, Any]:
    """Parse a ``--json`` reply and refuse it when Slurm reported errors in it."""
    try:
        data = json.loads(text)
    except ValueError:
        raise AdapterError(f"{command}: output is not JSON") from None
    if not isinstance(data, dict):
        raise AdapterError(f"{command}: output is not a JSON object")
    errors = data.get("errors") or []
    if errors:
        described = "; ".join(str(item.get("description") or item) for item in errors if item)
        raise AdapterError(f"{command}: Slurm reported errors: {described}")
    return data


def slurm_time(value: object) -> int | None:
    """``{"set": true, "infinite": false, "number": N}`` to N, or None when unset or zero."""
    if isinstance(value, dict) and value.get("set") and not value.get("infinite"):
        number = value.get("number")
        if isinstance(number, int) and not isinstance(number, bool) and number > 0:
            return number
    return None


def node_mode(base: str, flags: set[str]) -> str | None:
    """docs/DATA_CONTRACTS.md 2.3, with its precedence: rejected, then lost, then closed."""
    if base == "INVAL" or "INVALID_REG" in flags:
        return "rejected"
    if base == "DOWN" and "NOT_RESPONDING" in flags:
        return "lost"
    if "DRAIN" in flags or base in ("DOWN", "DRAINED", "FAIL") or "FAIL" in flags:
        return "closed"
    return None


def parse_nodes(text: str) -> list[NodeState]:
    """Read ``scontrol -a show node --json``."""
    data = load_json(text, "scontrol show node")
    nodes = data.get("nodes")
    if not isinstance(nodes, list):
        raise AdapterError("scontrol show node: no nodes list in the output")
    states = []
    for item in nodes:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str):
            raise AdapterError("scontrol show node: a node has no name")
        state = item.get("state")
        if not isinstance(state, list) or not state or not all(isinstance(part, str) for part in state):
            raise AdapterError(f"scontrol show node: {item['name']} has no state list")
        base, flags = state[0], set(state[1:])
        reason = item.get("reason") or None
        states.append(
            NodeState(
                name=item["name"],
                native_state="+".join(state),
                mode=node_mode(base, flags),
                busy=base in BUSY_BASES or bool(flags & BUSY_FLAGS),
                note=reason if isinstance(reason, str) else None,
                set_by=(item.get("reason_set_by_user") or None) if reason else None,
                since=slurm_time(item.get("reason_changed_at")) if reason else None,
                raw=json.dumps(item, sort_keys=True, separators=(",", ":")),
            )
        )
    return states


def run_command(argv: list[str], timeout: float) -> str:
    """Run one read-only client command with an argument list, never a shell. Every
    failure, including a missing program, becomes an AdapterError naming the command."""
    shown = " ".join(argv)
    try:
        result = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)
    except FileNotFoundError:
        raise AdapterError(f"{shown}: program not found") from None
    except subprocess.TimeoutExpired:
        raise AdapterError(f"{shown}: timed out after {timeout} s") from None
    except OSError as error:
        raise AdapterError(f"{shown}: {error.strerror}") from None
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()[:500]
        raise AdapterError(f"{shown}: exit {result.returncode}: {detail}")
    return result.stdout


class SlurmAdapter:
    """Read-only queries against one Slurm cluster. ``run`` is the command runner, so tests
    can replay recorded output. There is no method that writes."""

    def __init__(
        self,
        run: Callable[[list[str], float], str] = run_command,
        scontrol: str | None = None,
        timeout: float = 30.0,
    ) -> None:
        self._run = run
        self._scontrol = scontrol or shutil.which("scontrol") or "/usr/bin/scontrol"
        self._timeout = timeout

    def node_command(self) -> list[str]:
        return [self._scontrol, "-a", "show", "node", "--json"]

    def nodes(self) -> list[NodeState]:
        return parse_nodes(self._run(self.node_command(), self._timeout))
