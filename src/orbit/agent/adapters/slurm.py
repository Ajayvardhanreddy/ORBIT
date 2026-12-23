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
import re
import shutil
import subprocess
from collections.abc import Callable
from typing import Any

from orbit.agent.adapters.base import AdapterError, JobState, NodeState, PartitionState

__all__ = [
    "AdapterError",
    "JobState",
    "NodeState",
    "PartitionState",
    "SlurmAdapter",
    "parse_jobs",
    "parse_nodes",
    "parse_partitions",
    "reason_class",
    "run_command",
]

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


# docs/DATA_CONTRACTS.md 2.4. Exact strings first, then the prefixes.
_REASON_CLASSES = {
    "Resources": "resources",
    "Priority": "resources",
    "JobArrayTaskLimit": "array_limit",
    "Dependency": "dependency",
    "DependencyNeverSatisfied": "dependency_never",
    "ReqNodeNotAvail": "required_nodes_unavailable",
    "PartitionTimeLimit": "partition_or_qos_limit",
    "PartitionNodeLimit": "partition_or_qos_limit",
    "PartitionDown": "partition_or_qos_limit",
    "JobHeldUser": "held",
    "JobHeldAdmin": "held",
    "BeginTime": "begin_time",
}
_REASON_PREFIXES = (
    ("Nodes required for job are DOWN, DRAINED", "required_nodes_unavailable"),
    ("ReqNodeNotAvail", "required_nodes_unavailable"),
    ("QOS", "partition_or_qos_limit"),
    ("Assoc", "partition_or_qos_limit"),
)
_MEMORY = re.compile(r"(?:^|,)mem=(\d+(?:\.\d+)?)([KMGT]?)(?:,|$)")
_MEMORY_MB = {"K": 1 / 1024, "": 1, "M": 1, "G": 1024, "T": 1024 * 1024}


def reason_class(reason: str) -> str:
    """The contract's class for a Slurm pending reason. An unknown reason is ``other``."""
    if reason in _REASON_CLASSES:
        return _REASON_CLASSES[reason]
    for prefix, name in _REASON_PREFIXES:
        if reason.startswith(prefix):
            return name
    return "other"


def _number(value: object) -> int | None:
    """A Slurm number object, or a plain int, to an int. None when unset or infinite."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, dict) and value.get("set") and not value.get("infinite"):
        number = value.get("number")
        if isinstance(number, int) and not isinstance(number, bool):
            return number
    return None


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _memory_mb(job: dict[str, Any]) -> int | None:
    """What the job asked for in MB. squeue on 23.11 left ``memory_per_node`` at 0 for a job
    that asked for nothing and got the default, and showed the real figure only in
    ``tres_req_str`` (``mem=800M``), so that string is read first."""
    found = _MEMORY.search(job.get("tres_req_str") or "")
    if found:
        return round(float(found.group(1)) * _MEMORY_MB[found.group(2)])
    per_node = _number(job.get("memory_per_node"))
    if per_node:
        return per_node
    per_cpu, cpus = _number(job.get("memory_per_cpu")), _number(job.get("cpus"))
    if per_cpu and cpus:
        return per_cpu * cpus
    return None


def _job_id(job: dict[str, Any]) -> tuple[str, dict[str, object] | None]:
    """``1234``, or ``1234_7`` for an array task. Array fields follow the 23.11 manual and
    are not yet seen on the lab (scheduler-facts section 3)."""
    array_job = _number(job.get("array_job_id"))
    if not array_job:
        return str(job["job_id"]), None
    task = _number(job.get("array_task_id"))
    most = _number(job.get("array_max_tasks")) or None
    array = {"job_id": str(array_job), "task_id": task, "max_running": most}
    if task is not None:
        return f"{array_job}_{task}", array
    tasks = _text(job.get("array_task_string"))
    return (f"{array_job}_[{tasks}]" if tasks else str(job["job_id"])), array


def parse_jobs(text: str) -> list[JobState]:
    """Read ``squeue --json -a``."""
    data = load_json(text, "squeue")
    items = data.get("jobs")
    if not isinstance(items, list):
        raise AdapterError("squeue: no jobs list in the output")
    jobs = []
    for job in items:
        if not isinstance(job, dict) or not isinstance(job.get("job_id"), int):
            raise AdapterError("squeue: a job has no numeric job_id")
        state = job.get("job_state")
        if not isinstance(state, list) or not state or not all(isinstance(part, str) for part in state):
            raise AdapterError(f"squeue: job {job['job_id']} has no state list")
        job_id, array = _job_id(job)
        pending = state[0] == "PENDING"
        reason = _text(job.get("state_reason")) if pending else None
        if reason == "None":
            reason = None
        limit = _number(job.get("time_limit"))
        jobs.append(
            JobState(
                id=job_id,
                name=str(job.get("name") or ""),
                user=str(job.get("user_name") or ""),
                partition=str(job.get("partition") or ""),
                submit_time=slurm_time(job.get("submit_time")),
                start_time=slurm_time(job.get("start_time")),
                end_time=slurm_time(job.get("end_time")),
                request={
                    "cpus": _number(job.get("cpus")),
                    "mem_mb": _memory_mb(job),
                    "nodes": _number(job.get("node_count")),
                    "time_limit_s": limit * 60 if limit is not None else None,
                    "required_nodes": _text(job.get("required_nodes")),
                    "features": _text(job.get("features")),
                    "exclusive": bool(job.get("exclusive")),
                },
                array=array,
                dependency=_text(job.get("dependency")),
                state="+".join(state),
                reason=reason,
                reason_class=reason_class(reason) if reason else None,
                nodes=_text(job.get("nodes")),
                raw=json.dumps(job, sort_keys=True, separators=(",", ":")),
            )
        )
    return jobs


def parse_partitions(text: str) -> list[PartitionState]:
    """Read ``scontrol -a show partition --json``. A limit of ``infinite`` is None."""
    data = load_json(text, "scontrol show partition")
    items = data.get("partitions")
    if not isinstance(items, list):
        raise AdapterError("scontrol show partition: no partitions list in the output")
    partitions = []
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str):
            raise AdapterError("scontrol show partition: a partition has no name")
        state = (item.get("partition") or {}).get("state")
        if not isinstance(state, list) or not all(isinstance(part, str) for part in state):
            raise AdapterError(f"scontrol show partition: {item['name']} has no state list")
        maximums = item.get("maximums") or {}
        minutes = _number(maximums.get("time"))
        partitions.append(
            PartitionState(
                name=item["name"],
                state="+".join(state),
                nodes=str((item.get("nodes") or {}).get("configured") or ""),
                max_time_s=minutes * 60 if minutes is not None else None,
                max_nodes=_number(maximums.get("nodes")),
                raw=json.dumps(item, sort_keys=True, separators=(",", ":")),
            )
        )
    return partitions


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
        squeue: str | None = None,
    ) -> None:
        self._run = run
        self._scontrol = scontrol or shutil.which("scontrol") or "/usr/bin/scontrol"
        self._squeue = squeue or shutil.which("squeue") or "/usr/bin/squeue"
        self._timeout = timeout

    def node_command(self) -> list[str]:
        return [self._scontrol, "-a", "show", "node", "--json"]

    def nodes(self) -> list[NodeState]:
        return parse_nodes(self._run(self.node_command(), self._timeout))

    def job_command(self) -> list[str]:
        return [self._squeue, "--json", "-a"]

    def jobs(self) -> list[JobState]:
        return parse_jobs(self._run(self.job_command(), self._timeout))

    def partition_command(self) -> list[str]:
        return [self._scontrol, "-a", "show", "partition", "--json"]

    def partitions(self) -> list[PartitionState]:
        return parse_partitions(self._run(self.partition_command(), self._timeout))
