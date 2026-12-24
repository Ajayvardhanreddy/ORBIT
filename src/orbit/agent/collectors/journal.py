"""The journal collectors: forwarded health check lines, and the scheduler daemons' journal.

Health check lines. Each compute node's health check appends one JSON line per run to a
root-only file, and rsyslog forwards it to the controller under
``/var/log/remote/<node>/slurm-healthcheck.log``, which group ``adm`` may read. Every run
becomes a ``health.check_run``, timed by the line's own ``ts``. The node is the folder the
line arrived in, and the line's host and its body must name the same node, or the line is
refused with a ``collector.gap``. On a first start the collector begins at the end of each
log, so history is not replayed. A log that appears later is read from its start. A log that
was rotated or cut is read again from its start. A line without its newline waits.

The daemon journal. ``journalctl -u slurmctld -o json`` after the last cursor, matched
against the patterns in ``patterns.py``. Only entries whose ``_SYSTEMD_UNIT`` journald set to
the unit count: that field comes from journald, not from the writer, so no other process can
write a slurmctld line (scheduler-facts 1.4, docs/DECISIONS.md D-30). A first start reads only
what comes after it. A cursor the journal no longer has is a gap, then a fresh start.

Both only read. Neither writes anything outside the agent's state.
"""

from __future__ import annotations

import contextlib
import glob
import json
import os
import pwd
import re
import stat
from collections.abc import Callable
from typing import Any

from orbit.agent.adapters.base import AdapterError, CommandError
from orbit.agent.collectors.base import Collector
from orbit.agent.collectors.patterns import PATTERNS, match_line
from orbit.core.evidence import check_record, make_record

_NODE = r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}"
_HEALTH_LINE = re.compile(rf"^(?P<time>\S+) (?P<host>{_NODE}) slurm-healthcheck: (?P<body>\{{.*)$")
_NODE_NAME = re.compile(rf"^{_NODE}$")
READ_LIMIT = 1 << 20
REFUSED_SAMPLE = 200
MAX_AHEAD_S = 300  # a node's clock may run ahead a little, a forged line far more
MAX_TS = 1 << 33  # epoch seconds, the year 2242
MAX_DETAIL = 500


def _log_owners() -> set[int]:
    """The users that may own a forwarded log: root, and syslog where it exists."""
    owners = {0}
    with contextlib.suppress(KeyError):
        owners.add(pwd.getpwnam("syslog").pw_uid)
    return owners


def _check(check: dict[str, Any]) -> dict[str, Any]:
    kept = {key: check[key] for key in ("name", "ok", "detail") if key in check}
    if isinstance(kept.get("detail"), str):
        kept["detail"] = kept["detail"][:MAX_DETAIL]
    return kept


def parse_health_body(body: object, node: str) -> tuple[dict[str, Any], int]:
    """A health check's JSON result to a ``health.check_run`` payload and its time. The same
    shape comes from a forwarded line and from the probe's ``--check-only`` run (D-25).
    Raises ValueError naming what is wrong."""
    if not isinstance(body, dict):
        raise ValueError("the result is not a JSON object")
    if body.get("node") != node:
        raise ValueError(f"the body's node {body.get('node')!r} is not {node!r}")
    ts = body.get("ts")
    if not isinstance(ts, int) or isinstance(ts, bool) or not 0 < ts < MAX_TS:
        raise ValueError("the body's ts is not epoch seconds in range")
    if not isinstance(body.get("ok"), bool):
        raise ValueError("the body's ok is not true or false")
    checks = body.get("checks")
    if not isinstance(checks, list) or not checks or not all(isinstance(check, dict) for check in checks):
        raise ValueError("the body has no list of checks")
    payload: dict[str, Any] = {
        "ok": body["ok"],
        "checks": [_check(check) for check in checks],
    }
    if body.get("action") in ("none", "drain"):
        payload["action"] = body["action"]
    duration = body.get("duration_ms")
    if isinstance(duration, int) and not isinstance(duration, bool) and 0 <= duration < MAX_TS:
        payload["duration_ms"] = duration
    return payload, ts


def parse_health_line(line: str, node: str) -> tuple[dict[str, Any], int]:
    """A forwarded health check line to the payload of a ``health.check_run`` and its time.
    ``node`` is the folder the line arrived in. Raises ValueError naming what is wrong."""
    found = _HEALTH_LINE.match(line)
    if found is None:
        raise ValueError("not a health check line")
    if found.group("host") != node:
        raise ValueError(f"the line's host {found.group('host')!r} is not the folder's node {node!r}")
    try:
        body = json.loads(found.group("body"))
    except ValueError:
        raise ValueError("the line's body is not JSON") from None
    return parse_health_body(body, node)


class HealthLogCollector(Collector):
    name = "journal.health"
    label = "journal"
    source = "syslog"

    def __init__(
        self, patterns: tuple[str, ...], cell: str, commit: str, owners: set[int] | None = None
    ) -> None:
        super().__init__()
        self._patterns = patterns
        self._owners = owners if owners is not None else _log_owners()
        self._cell = cell
        self._collector = f"{self.label}@{commit}"
        self._files: dict[str, list[int]] = {}
        self._started = False

    def command(self) -> str:
        return "read " + " ".join(self._patterns)

    def _gap(self, path: str, error: str, line: str | None, now: float) -> dict[str, Any]:
        return make_record(
            cell=self._cell,
            source=self.source,
            kind="collector.gap",
            subject=("cell", self._cell),
            payload={"collector": self.name, "command": f"read {path}", "error": error[:2000], "since": now},
            collector=self._collector,
            observed_at=now,
            raw=line,
        )

    def _read(self, path: str, node: str, now: float) -> list[dict[str, Any]]:
        try:
            # Never follow a link: whoever can write /var/log/remote must not be able to point
            # the agent at a file only the agent can read.
            descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError as error:
            return [self._gap(path, f"cannot open {path}: {error.strerror}", None, now)]
        try:
            with os.fdopen(descriptor, "rb") as handle:
                info = os.fstat(handle.fileno())
                if not stat.S_ISREG(info.st_mode):
                    return [self._gap(path, f"{path} is not a regular file", None, now)]
                if info.st_uid not in self._owners:
                    return [
                        self._gap(
                            path, f"{path} is owned by uid {info.st_uid}, not by the log writer", None, now
                        )
                    ]
                inode, offset = self._files.get(path, [info.st_ino, 0])
                if not self._started:
                    self._files[path] = [info.st_ino, info.st_size]
                    return []
                if inode != info.st_ino or info.st_size < offset:
                    offset = 0
                handle.seek(offset)
                chunk = handle.read(READ_LIMIT)
        except OSError as error:
            return [self._gap(path, f"cannot read {path}: {error.strerror}", None, now)]
        complete = chunk[: chunk.rfind(b"\n") + 1]
        self._files[path] = [info.st_ino, offset + len(complete)]
        records = []
        refused: list[tuple[str, str]] = []
        for raw_line in complete.splitlines():
            line = raw_line.decode("utf-8", errors="replace")
            try:
                payload, ts = parse_health_line(line, node)
            except ValueError as error:
                refused.append((str(error), line))
                continue
            if ts > now + MAX_AHEAD_S:
                refused.append((f"ts {ts} is more than {MAX_AHEAD_S} s after it was read", line))
                continue
            record = make_record(
                cell=self._cell,
                source=self.source,
                kind="health.check_run",
                subject=("node", node),
                payload=payload,
                collector=self._collector,
                observed_at=now,
                ts=ts,
                raw=line,
            )
            problems = check_record(record)
            if problems:
                refused.append(("; ".join(problems), line))
            else:
                records.append(record)
        if refused:
            # One gap per file per poll, so a flood of bad lines cannot fill the spool.
            first_error, first_line = refused[0]
            error = f"{len(refused)} line(s) refused in {path}; the first: {first_error}"
            records.append(self._gap(path, error, first_line[:REFUSED_SAMPLE], now))
        return records

    def poll(self, now: float) -> list[dict[str, Any]]:
        paths = sorted({path for pattern in self._patterns for path in glob.glob(pattern)})
        if not paths:
            raise AdapterError(f"no file matches {' '.join(self._patterns)}")
        records = []
        for path in paths:
            node = os.path.basename(os.path.dirname(path))
            if not _NODE_NAME.match(node):
                records.append(self._gap(path, f"folder {node!r} is not a node name", None, now))
                continue
            records += self._read(path, node, now)
        self._started = True
        return records

    def save(self) -> dict[str, Any]:
        return {"started": self._started, "files": dict(self._files)}

    def restore(self, saved: dict[str, Any]) -> None:
        files = saved.get("files")
        if isinstance(files, dict):
            self._files = {
                str(path): [int(place[0]), int(place[1])]
                for path, place in files.items()
                if isinstance(place, list)
                and len(place) == 2
                and all(isinstance(item, int) for item in place)
            }
        self._started = saved.get("started") is True


class JournalCollector(Collector):
    label = "journal"
    source = "journald"

    def __init__(
        self,
        unit: str,
        run: Callable[[list[str], float], str],
        journalctl: str,
        cell: str,
        commit: str,
        timeout: float = 120.0,
    ) -> None:
        super().__init__()
        self.name = f"journal.{unit}"
        self._unit = unit
        self._run = run
        self._journalctl = journalctl
        self._cell = cell
        self._collector = f"{self.label}@{commit}"
        self._timeout = timeout
        self._patterns = [pattern for pattern in PATTERNS if pattern.unit == unit]
        self._cursor: str | None = None
        self._since: int | None = None

    def command(self) -> str:
        return f"journalctl -u {self._unit} -o json --no-pager --after-cursor=CURSOR"

    def poll(self, now: float) -> list[dict[str, Any]]:
        argv = [self._journalctl, "-u", self._unit, "-o", "json", "--no-pager"]
        if self._cursor:
            argv.append(f"--after-cursor={self._cursor}")
        else:
            if self._since is None:
                self._since = int(now)
            argv += ["--since", f"@{self._since}"]
        try:
            output = self._run(argv, self._timeout)
        except CommandError as error:
            # Only journalctl's own words about the cursor count, never the argv in the message.
            if self._cursor and "cursor" in error.stderr.lower():
                skipped_from = self._cursor
                self._cursor, self._since = None, int(now)
                said = error.stderr.strip()[:200]
                raise AdapterError(
                    f"journalctl -u {self._unit} no longer has the saved cursor ({said}). "
                    f"Entries after cursor {skipped_from[:80]} up to {int(now)} are skipped."
                ) from None
            raise
        records = []
        cursor = self._cursor
        for text in output.splitlines():
            try:
                entry = json.loads(text)
            except ValueError:
                raise AdapterError(f"journalctl -u {self._unit}: an entry is not JSON") from None
            if not isinstance(entry, dict) or not isinstance(entry.get("__CURSOR"), str):
                raise AdapterError(f"journalctl -u {self._unit}: an entry has no cursor")
            cursor = entry["__CURSOR"]
            if entry.get("_SYSTEMD_UNIT") != f"{self._unit}.service":
                continue
            records += self._match(entry, now)
        # The place moves only when the whole batch was read.
        self._cursor = cursor
        return records

    def _match(self, entry: dict[str, Any], now: float) -> list[dict[str, Any]]:
        message = entry.get("MESSAGE")
        if isinstance(message, list):
            message = bytes(item for item in message if isinstance(item, int) and 0 <= item < 256)
            message = message.decode("utf-8", errors="replace")
        if not isinstance(message, str):
            return []
        try:
            when = int(entry["__REALTIME_TIMESTAMP"]) / 1_000_000
        except (KeyError, TypeError, ValueError):
            when = None
        records = []
        for pattern in self._patterns:
            try:
                nodes = match_line(pattern, message)
            except ValueError as error:
                records.append(
                    make_record(
                        cell=self._cell,
                        source=self.source,
                        kind="collector.gap",
                        subject=("cell", self._cell),
                        payload={"collector": self.name, "command": self.command(),
                                 "error": f"{pattern.id} matched but its {error}", "since": now},
                        collector=self._collector,
                        observed_at=now,
                        raw=message,
                    )
                )  # fmt: skip
                continue
            if nodes is None:
                continue
            subjects = [("node", node) for node in nodes] or [("cell", self._cell)]
            for subject in subjects:
                records.append(
                    make_record(
                        cell=self._cell,
                        source=self.source,
                        kind="log.match",
                        subject=subject,
                        payload={"pattern": pattern.id, "unit": self._unit},
                        collector=self._collector,
                        observed_at=now,
                        ts=when,
                        raw=message,
                    )
                )
        return records

    def save(self) -> dict[str, Any]:
        return {"cursor": self._cursor, "since": self._since}

    def restore(self, saved: dict[str, Any]) -> None:
        cursor, since = saved.get("cursor"), saved.get("since")
        self._cursor = cursor if isinstance(cursor, str) and cursor else None
        self._since = since if isinstance(since, int) and not isinstance(since, bool) else None
