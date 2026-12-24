"""The accounting collectors: jobs that ended, from ``sacct``, and node events, from
``sacctmgr show event``. Each runs once a minute, not every poll, to spare slurmdbd.

Each reads the time since its last covered moment, minus five minutes so a job or an event
that accounting stored late is still seen, in windows of at most one hour, up to six windows
a poll. Its place moves forward after each window that was read, so a long outage is caught
up six hours a minute and a window that cannot be read never undoes the ones before it. What
was already recorded is remembered across restarts, so the overlap writes nothing twice. A
first start looks back one hour.

Ended jobs: one ``job.ended`` per job, timed at its end. Node events: an
``accounting.node_event`` when an event is first seen, timed at its start, and another when
it gains an end. A row that cannot be read is one gap, and the rest still count. The event's
user is what accounting stored, which is not always who asked: a drain asked for by root
while a job ran was stored as ``slurm(64030)`` when it finished draining (scheduler-facts
1.4). Who and when come from the node's own reason fields.
"""

from __future__ import annotations

from typing import Any

from orbit.agent.adapters.base import AdapterError
from orbit.agent.adapters.slurm import SlurmAdapter, utc_text
from orbit.agent.collectors.base import Collector
from orbit.core.evidence import make_record

OVERLAP_S = 300
FIRST_LOOK_BACK_S = 3600
WINDOW_S = 3600
MAX_WINDOWS = 6
KEEP_S = 2 * 86400


class _Windowed(Collector):
    every = 60.0

    def __init__(self, adapter: SlurmAdapter, cell: str, commit: str) -> None:
        super().__init__()
        self._adapter = adapter
        self._cell = cell
        self._collector = f"{self.label}@{commit}"
        self._last_poll: float | None = None

    def _windows(self, now: float) -> list[tuple[float, float]]:
        start = now - FIRST_LOOK_BACK_S if self._last_poll is None else self._last_poll - OVERLAP_S
        windows = []
        while start < now and len(windows) < MAX_WINDOWS:
            end = min(now, start + WINDOW_S)
            windows.append((start, end))
            start = end
        return windows

    def _read(self, since: float, until: float, now: float) -> list[dict[str, Any]]:
        raise NotImplementedError

    def poll(self, now: float) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        for number, (since, until) in enumerate(self._windows(now)):
            try:
                records += self._read(since, until, now)
            except AdapterError as error:
                if number == 0:
                    raise
                # Keep what the windows before this one gave; the loop records the failure.
                gap = {
                    "collector": self.name,
                    "command": self.command(),
                    "error": str(error)[:2000],
                    "since": now,
                }
                records.append(
                    self._record("collector.gap", self.source, ("cell", self._cell), gap, now, None, None)
                )
                break
            self._last_poll = until
        self._prune(now)
        return records

    def _prune(self, now: float) -> None:
        raise NotImplementedError

    def _record(self, kind: str, source: str, subject: tuple[str, str], payload: dict[str, Any], now: float,
                ts: float | None, raw: str | None) -> dict[str, Any]:  # fmt: skip
        return make_record(
            cell=self._cell,
            source=source,
            kind=kind,
            subject=subject,
            payload=payload,
            collector=self._collector,
            observed_at=now,
            ts=ts,
            raw=raw,
        )


class EndedJobCollector(_Windowed):
    name = "accounting.jobs"
    label = "accounting"
    source = "slurm.sacct"

    def __init__(self, adapter: SlurmAdapter, cell: str, commit: str) -> None:
        super().__init__(adapter, cell, commit)
        self._done: dict[str, int] = {}

    def command(self) -> str:
        return "sacct --json -a -S SINCE -E UNTIL"

    def _read(self, since: float, until: float, now: float) -> list[dict[str, Any]]:
        records = []
        for job in self._adapter.ended_jobs(since, until):
            if job["id"] in self._done:
                continue
            payload = {key: job[key] for key in ("state", "exit_code", "signal", "nodes", "start", "end",
                                                 "req_mem_mb", "max_rss_mb", "oom_killed")}  # fmt: skip
            records.append(
                self._record(
                    "job.ended", self.source, ("job", job["id"]), payload, now, job["end"], job["raw"]
                )
            )
            self._done[job["id"]] = job["end"]
        return records

    def _prune(self, now: float) -> None:
        self._done = {key: end for key, end in self._done.items() if end >= now - KEEP_S}

    def save(self) -> dict[str, Any]:
        return {"last_poll": self._last_poll, "done": dict(self._done)}

    def restore(self, saved: dict[str, Any]) -> None:
        last, done = saved.get("last_poll"), saved.get("done")
        self._last_poll = (
            float(last) if isinstance(last, (int, float)) and not isinstance(last, bool) else None
        )
        if isinstance(done, dict):
            self._done = {str(key): value for key, value in done.items() if isinstance(value, int)}


class NodeEventCollector(_Windowed):
    name = "accounting.events"
    label = "accounting"
    source = "slurm.sacctmgr"

    def __init__(self, adapter: SlurmAdapter, cell: str, commit: str) -> None:
        super().__init__(adapter, cell, commit)
        self._seen: dict[str, int | None] = {}

    def command(self) -> str:
        return "sacctmgr show event Start=SINCE End=UNTIL -P"

    def _read(self, since: float, until: float, now: float) -> list[dict[str, Any]]:
        events, problems = self._adapter.node_events(since, until)
        records = []
        for event in events:
            key = f"{event['node']}|{event['start']}|{event['state']}"
            if key in self._seen and self._seen[key] == event["end"]:
                continue
            self._seen[key] = event["end"]
            start = utc_text(event["start"]) if event["start"] else ""
            end = utc_text(event["end"]) if event["end"] else "Unknown"
            raw = "|".join(
                [event["node"], start, end, event["state"], event["reason"] or "", event["user"] or ""]
            )
            payload = {field: event[field] for field in ("state", "reason", "start", "end", "user")}
            records.append(
                self._record(
                    "accounting.node_event",
                    self.source,
                    ("node", event["node"]),
                    payload,
                    now,
                    event["start"],
                    raw,
                )
            )
        if problems:
            error = f"{len(problems)} event row(s) could not be read; the first: {problems[0]}"
            gap = {"collector": self.name, "command": self.command(), "error": error[:2000], "since": now}
            records.append(
                self._record("collector.gap", self.source, ("cell", self._cell), gap, now, None, None)
            )
        return records

    def _prune(self, now: float) -> None:
        self._seen = {key: end for key, end in self._seen.items() if end is None or end >= now - KEEP_S}

    def save(self) -> dict[str, Any]:
        return {"last_poll": self._last_poll, "seen": dict(self._seen)}

    def restore(self, saved: dict[str, Any]) -> None:
        last, seen = saved.get("last_poll"), saved.get("seen")
        self._last_poll = (
            float(last) if isinstance(last, (int, float)) and not isinstance(last, bool) else None
        )
        if isinstance(seen, dict):
            self._seen = {
                str(key): value for key, value in seen.items() if value is None or isinstance(value, int)
            }
