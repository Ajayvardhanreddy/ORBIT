"""The Slurm adapter: read-only client commands and their JSON output.

Every query passes ``-a`` (``--all``). On the lab the agent's user is not in the group the
partitions admit, and without ``-a`` Slurm hides those partitions and their nodes from it
(tests/fixtures/slurm-23.11/sinfo-json.without-all.as-orbit.json, docs/DECISIONS.md D-28).

Node states, as Slurm 23.11.4 printed them on the lab: ``state`` is a list such as
``["IDLE", "DRAIN"]`` or ``["DOWN", "NOT_RESPONDING"]``, the first item the base state and the
rest flags. Times are objects ``{"set", "infinite", "number"}``, where 0 means not set.
"""

from __future__ import annotations

import calendar
import json
import os
import re
import shutil
import subprocess
import time
from collections.abc import Callable
from typing import Any

from orbit.agent.adapters.base import AdapterError, CommandError, JobState, NodeState, PartitionState

MAX_OUTPUT = 64 * 1024 * 1024

__all__ = [
    "AdapterError",
    "JobState",
    "NodeState",
    "PartitionState",
    "SlurmAdapter",
    "parse_ended_jobs",
    "parse_jobs",
    "parse_node_events",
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


_EVENT_HEADER = ["Cluster", "NodeName", "TimeStart", "TimeEnd", "State", "Reason", "User"]
_MIB = 1024 * 1024


def utc_text(epoch: float) -> str:
    """Epoch seconds as the local time Slurm's clients read and print. The agent runs its
    commands with TZ=UTC, so this is UTC on any host."""
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(epoch))


def _utc_epoch(text: str) -> int | None:
    if text in ("", "Unknown", "None"):
        return None
    try:
        return calendar.timegm(time.strptime(text, "%Y-%m-%dT%H:%M:%S"))
    except ValueError:
        raise AdapterError(f"sacctmgr show event: {text!r} is not a time") from None


def _tres_count(items: object, kind: str) -> int | None:
    if isinstance(items, list):
        for item in items:
            if isinstance(item, dict) and item.get("type") == kind and isinstance(item.get("count"), int):
                return item["count"]
    return None


def parse_ended_jobs(text: str) -> list[dict[str, Any]]:
    """Read ``sacct --json -a``: the jobs that have ended, as job.ended payloads with ``id``
    and ``raw``. Memory requested is ``tres.requested`` in MB. Peak memory is the largest
    ``steps[].tres.requested.max`` mem count, in bytes (TRESUsageInMax), shown in MB."""
    data = load_json(text, "sacct")
    items = data.get("jobs")
    if not isinstance(items, list):
        raise AdapterError("sacct: no jobs list in the output")
    ended = []
    for job in items:
        if not isinstance(job, dict) or not isinstance(job.get("job_id"), int):
            raise AdapterError("sacct: a job has no numeric job_id")
        times = job.get("time") or {}
        end = times.get("end") if isinstance(times.get("end"), int) else 0
        states = (job.get("state") or {}).get("current")
        if not end or not isinstance(states, list) or not states:
            continue
        array = job.get("array") or {}
        array_job, task = array.get("job_id"), _number(array.get("task_id"))
        job_id = (
            f"{array_job}_{task}"
            if isinstance(array_job, int) and array_job and task is not None
            else str(job["job_id"])
        )
        exit_code = job.get("exit_code") or {}
        peaks = [
            _tres_count(((step.get("tres") or {}).get("requested") or {}).get("max"), "mem")
            for step in job.get("steps") or []
            if isinstance(step, dict)
        ]
        peak = max((value for value in peaks if value is not None), default=None)
        start = times.get("start") if isinstance(times.get("start"), int) and times.get("start") else None
        ended.append(
            {
                "id": job_id,
                "state": "+".join(str(state) for state in states),
                "exit_code": _number(exit_code.get("return_code")),
                "signal": _number((exit_code.get("signal") or {}).get("id")),
                "nodes": _text(job.get("nodes")),
                "start": start,
                "end": end,
                "req_mem_mb": _tres_count((job.get("tres") or {}).get("requested"), "mem"),
                "max_rss_mb": round(peak / _MIB, 2) if peak is not None else None,
                "oom_killed": "OUT_OF_MEMORY" in states,
                "raw": json.dumps(job, sort_keys=True, separators=(",", ":")),
            }
        )
    return ended


def parse_node_events(text: str) -> tuple[list[dict[str, Any]], list[str]]:
    """Read ``sacctmgr show event Start=... End=... -P``: node events, cluster events left
    out, and the rows that could not be read. Times are UTC because the agent runs its
    commands with TZ=UTC. ``-P`` does not escape ``|`` inside a reason, so the five fields
    before the reason are taken from the left and the user from the right."""
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines or lines[0].split("|") != _EVENT_HEADER:
        raise AdapterError("sacctmgr show event: the header is not " + "|".join(_EVENT_HEADER))
    events, problems = [], []
    for line in lines[1:]:
        fields = line.split("|")
        if len(fields) < len(_EVENT_HEADER):
            problems.append(f"a row has {len(fields)} fields, not {len(_EVENT_HEADER)}: {line[:200]}")
            continue
        node, start, end, state = fields[1:5]
        reason, user = "|".join(fields[5:-1]), fields[-1]
        if not node:
            continue
        try:
            events.append(
                {
                    "node": node,
                    "state": state,
                    "reason": reason or None,
                    "start": _utc_epoch(start),
                    "end": _utc_epoch(end),
                    "user": user or None,
                }
            )
        except AdapterError as error:
            problems.append(f"{error}: {line[:200]}")
    return events, problems


def run_command(argv: list[str], timeout: float) -> str:
    """Run one read-only client command with an argument list, never a shell. Every
    failure, including a missing program, becomes an AdapterError naming the command.

    The command runs with TZ=UTC. Slurm's clients read and print wall-clock times in the
    local zone (``sacct -S``, ``sacctmgr show event``), so this makes them UTC on any host."""
    shown = " ".join(argv)
    environment = {**os.environ, "TZ": "UTC"}
    try:
        result = subprocess.run(argv, capture_output=True, timeout=timeout, check=False, env=environment)
    except FileNotFoundError:
        raise AdapterError(f"{shown}: program not found") from None
    except subprocess.TimeoutExpired:
        raise AdapterError(f"{shown}: timed out after {timeout} s") from None
    except OSError as error:
        raise AdapterError(f"{shown}: {error.strerror}") from None
    # A job name or a path can hold any byte. Bytes that are not UTF-8 are replaced, not fatal.
    stdout = result.stdout.decode("utf-8", errors="replace")
    stderr = result.stderr.decode("utf-8", errors="replace")
    if result.returncode != 0:
        detail = (stderr or stdout).strip()[:500]
        raise CommandError(f"{shown}: exit {result.returncode}: {detail}", result.returncode, stderr)
    if len(stdout) > MAX_OUTPUT:
        raise AdapterError(f"{shown}: printed more than {MAX_OUTPUT} characters")
    return stdout


class SlurmAdapter:
    """Read-only queries against one Slurm cluster. ``run`` is the command runner, so tests
    can replay recorded output. There is no method that writes."""

    def __init__(
        self,
        run: Callable[[list[str], float], str] = run_command,
        scontrol: str | None = None,
        timeout: float = 30.0,
        squeue: str | None = None,
        sacct: str | None = None,
        sacctmgr: str | None = None,
    ) -> None:
        self._run = run
        self._scontrol = scontrol or shutil.which("scontrol") or "/usr/bin/scontrol"
        self._squeue = squeue or shutil.which("squeue") or "/usr/bin/squeue"
        self._sacct = sacct or shutil.which("sacct") or "/usr/bin/sacct"
        self._sacctmgr = sacctmgr or shutil.which("sacctmgr") or "/usr/bin/sacctmgr"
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

    def ended_job_command(self, since: float, until: float) -> list[str]:
        return [self._sacct, "--json", "-a", "-S", utc_text(since), "-E", utc_text(until)]

    def ended_jobs(self, since: float, until: float) -> list[dict[str, Any]]:
        return parse_ended_jobs(self._run(self.ended_job_command(since, until), self._timeout))

    def node_event_command(self, since: float, until: float) -> list[str]:
        return [self._sacctmgr, "show", "event", f"Start={utc_text(since)}", f"End={utc_text(until)}", "-P"]

    def node_events(self, since: float, until: float) -> tuple[list[dict[str, Any]], list[str]]:
        return parse_node_events(self._run(self.node_event_command(since, until), self._timeout))
