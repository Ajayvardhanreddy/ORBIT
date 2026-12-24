"""The recorder: scheduler state, polled in one batch, recorded when it changes.

What counts as a change for a node:

- Out of service: its mode, note, who set it, when, its flags, or whether jobs still run on
  it. A draining node that goes idle is recorded, because "drained" is when a playbook may
  act on it.
- In service: its flags, such as ``NOT_RESPONDING``. Jobs starting and ending on it are not
  recorded here; the job records carry that.

The first poll after a start records every node once, with ``before`` null. A node missing
from a poll is not recorded as anything: the recorder does not invent a state.

Jobs: ``job.seen`` the first time a job is in the queue, timed at its submit time, then
``job.state_change`` when its state or pending reason changes, with before and after. A start
is timed at the job's start time and an end at its end time; a reason change has no time from
the scheduler and is timed when it was seen. The jobs already seen are kept across restarts,
so a restart does not see them again. A job that leaves the queue is forgotten here: its end
is recorded by the accounting collector.

Partitions: every partition once after a start, with ``before`` null, then when its state,
nodes or limits change.
"""

from __future__ import annotations

from typing import Any

from orbit.agent.adapters.base import JobState, NodeState, PartitionState
from orbit.agent.adapters.slurm import SlurmAdapter
from orbit.agent.collectors.base import Collector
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


class NodeCollector(Collector):
    """Nodes, from one ``scontrol -a show node --json`` per poll."""

    name = "recorder.nodes"
    label = "recorder"
    source = "slurm.scontrol"

    def __init__(self, adapter: SlurmAdapter, cell: str, commit: str) -> None:
        super().__init__()
        self._adapter = adapter
        self._recorder = NodeRecorder(cell=cell, collector=f"{self.label}@{commit}")

    def command(self) -> str:
        return " ".join(["scontrol", *self._adapter.node_command()[1:]])

    def poll(self, now: float) -> list[dict[str, Any]]:
        return self._recorder.observe(self._adapter.nodes(), observed_at=now)


_ENDED = ("COMPLETED", "FAILED", "CANCELLED", "TIMEOUT", "OUT_OF_MEMORY", "NODE_FAIL", "PREEMPTED",
          "BOOT_FAIL", "DEADLINE")  # fmt: skip


def _job_view(state: str, reason: str | None, reason_class: str | None) -> dict[str, Any]:
    return {"state": state, "reason": reason, "reason_class": reason_class}


class JobRecorder:
    """Remembers each queued job's state and pending reason."""

    def __init__(self, cell: str, collector: str) -> None:
        self._cell = cell
        self._collector = collector
        self._last: dict[str, list[str | None]] = {}

    def _record(
        self, kind: str, job: JobState, payload: dict[str, Any], observed_at: float, ts: float | None
    ):
        return make_record(
            cell=self._cell,
            source="slurm.squeue",
            kind=kind,
            subject=("job", job.id),
            payload=payload,
            collector=self._collector,
            observed_at=observed_at,
            ts=ts,
            raw=job.raw,
        )

    def observe(self, jobs: list[JobState], observed_at: float) -> list[dict[str, Any]]:
        records = []
        current: dict[str, list[str | None]] = {}
        for job in jobs:
            now = [job.state, job.reason, job.reason_class]
            current[job.id] = now
            previous = self._last.get(job.id)
            if previous is None:
                payload = {
                    "name": job.name,
                    "user": job.user,
                    "partition": job.partition,
                    "submit_time": job.submit_time,
                    "request": job.request,
                    "array": job.array,
                    "dependency": job.dependency,
                    "state": job.state,
                    "reason": job.reason,
                    "reason_class": job.reason_class,
                }
                records.append(self._record("job.seen", job, payload, observed_at, job.submit_time))
            elif previous[:2] != now[:2]:
                ts: float | None = None
                if job.state.startswith("RUNNING") and not str(previous[0]).startswith("RUNNING"):
                    ts = job.start_time
                elif job.state.startswith(_ENDED):
                    ts = job.end_time
                payload = {"before": _job_view(*previous), "after": _job_view(*now), "nodes": job.nodes}
                records.append(self._record("job.state_change", job, payload, observed_at, ts))
        self._last = current
        return records

    def save(self) -> dict[str, Any]:
        return {"jobs": dict(self._last)}

    def restore(self, saved: dict[str, Any]) -> None:
        jobs = saved.get("jobs")
        if isinstance(jobs, dict):
            self._last = {
                str(key): list(value)
                for key, value in jobs.items()
                if isinstance(value, list) and len(value) == 3
            }


def _partition_view(partition: PartitionState) -> dict[str, Any]:
    return {
        "state": partition.state,
        "nodes": partition.nodes,
        "max_time_s": partition.max_time_s,
        "max_nodes": partition.max_nodes,
    }


class PartitionRecorder:
    def __init__(self, cell: str, collector: str) -> None:
        self._cell = cell
        self._collector = collector
        self._last: dict[str, dict[str, Any]] = {}

    def observe(self, partitions: list[PartitionState], observed_at: float) -> list[dict[str, Any]]:
        records = []
        for partition in partitions:
            view, before = _partition_view(partition), self._last.get(partition.name)
            if view == before:
                continue
            self._last[partition.name] = view
            records.append(
                make_record(
                    cell=self._cell,
                    source="slurm.scontrol",
                    kind="partition.changed",
                    subject=("partition", partition.name),
                    payload={"before": before, "after": view},
                    collector=self._collector,
                    observed_at=observed_at,
                    raw=partition.raw,
                )
            )
        return records


class JobCollector(Collector):
    """Jobs, from one ``squeue --json -a`` per poll."""

    name = "recorder.jobs"
    label = "recorder"
    source = "slurm.squeue"

    def __init__(self, adapter: SlurmAdapter, cell: str, commit: str) -> None:
        super().__init__()
        self._adapter = adapter
        self._recorder = JobRecorder(cell=cell, collector=f"{self.label}@{commit}")

    def command(self) -> str:
        return " ".join(["squeue", *self._adapter.job_command()[1:]])

    def poll(self, now: float) -> list[dict[str, Any]]:
        return self._recorder.observe(self._adapter.jobs(), observed_at=now)

    def save(self) -> dict[str, Any]:
        return self._recorder.save()

    def restore(self, saved: dict[str, Any]) -> None:
        self._recorder.restore(saved)


class PartitionCollector(Collector):
    """Partitions, from one ``scontrol -a show partition --json`` per poll."""

    name = "recorder.partitions"
    label = "recorder"
    source = "slurm.scontrol"

    def __init__(self, adapter: SlurmAdapter, cell: str, commit: str) -> None:
        super().__init__()
        self._adapter = adapter
        self._recorder = PartitionRecorder(cell=cell, collector=f"{self.label}@{commit}")

    def command(self) -> str:
        return " ".join(["scontrol", *self._adapter.partition_command()[1:]])

    def poll(self, now: float) -> list[dict[str, Any]]:
        return self._recorder.observe(self._adapter.partitions(), observed_at=now)
