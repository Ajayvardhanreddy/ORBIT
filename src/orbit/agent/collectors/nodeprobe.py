"""The node probe: when a node leaves service, ask the node itself what it sees.

It runs over SSH as ``orbit-probe`` with the forced-command key, so the node runs only
``/usr/local/sbin/orbit-probe``. ``node`` gives the daemon's unit, process and port, and
``health`` runs the health check with ``--check-only``, which never drains and never writes
to syslog (D-25). The agent also tries the daemon's port from the admin host itself.

When: a node is probed in the poll after it goes out of service, then every five minutes
while it stays out, at most two nodes per poll.

What it records: ``probe.node`` and, when the node answered, ``probe.health_check``. Only a
host that ssh could not connect to (exit 255 with a connection timeout, a refusal or no
route) is ``reachable: false``. Anything else says nothing about the node: a refused key, a
changed host key, a name the admin host cannot resolve, ssh missing, the probe exiting
non-zero, a hang after connecting, an answer that is not about the node. Each of those is a
``collector.gap`` naming the node, and the probe goes on with the next node. So is a failed
on-demand health check.

How long: each ssh call may take 30 s, more than the probe's own worst case (two systemctl
calls of 10 s each). Two nodes per poll can therefore hold up a poll by about two minutes
in the worst case, when both hosts connect and then hang.
"""

from __future__ import annotations

import json
import os
import re
import socket
from collections.abc import Callable
from pathlib import Path
from typing import Any

from orbit.agent.adapters.base import AdapterError, CommandError
from orbit.agent.collectors.base import Collector
from orbit.agent.collectors.journal import parse_health_body
from orbit.core.evidence import make_record

REPEAT_S = 300.0
MAX_PER_POLL = 2
DEFAULT_PORT = 6818
_NODE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
# ssh's own messages when it could not reach the host at all (exit 255).
_HOST_SILENT = ("Connection timed out", "Connection refused", "No route to host", "Network is unreachable",
                "Operation timed out")  # fmt: skip


class _NotAboutTheNode(Exception):
    """The probe failed for a reason that says nothing about the node."""


def tcp_reachable(host: str, port: int, timeout: float) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


class NodeProbeCollector(Collector):
    name = "nodeprobe"
    label = "nodeprobe"
    source = "probe"

    def __init__(
        self,
        run: Callable[[list[str], float], str],
        ssh: str,
        user: str,
        key: Path,
        known_hosts: Path,
        cell: str,
        commit: str,
        connect: Callable[[str, int, float], bool] = tcp_reachable,
        timeout: float = 30.0,
    ) -> None:
        super().__init__()
        self._run = run
        self._ssh = ssh
        self._user = user
        self._key = key
        self._known_hosts = known_hosts
        self._cell = cell
        self._collector = f"{self.label}@{commit}"
        self._connect = connect
        self._timeout = timeout
        self._due: dict[str, float] = {}

    def command(self) -> str:
        return f"ssh -i {self._key} {self._user}@NODE node|health"

    def notice(self, records: list[dict[str, Any]]) -> None:
        for record in records:
            node = record.get("subject", {}).get("id")
            if record.get("kind") == "node.out_of_service" and isinstance(node, str) and _NODE.match(node):
                self._due.setdefault(node, 0.0)
            elif record.get("kind") == "node.in_service":
                self._due.pop(node, None)

    def _argv(self, node: str, mode: str) -> list[str]:
        return [
            self._ssh, "-F", "none", "-n", "-i", str(self._key), "-o", "IdentitiesOnly=yes",
            "-o", "BatchMode=yes", "-o", f"UserKnownHostsFile={self._known_hosts}",
            "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=5", "-o", "LogLevel=ERROR",
            f"{self._user}@{node}", mode,
        ]  # fmt: skip

    def _ask(self, node: str, mode: str) -> tuple[str | None, str | None]:
        """The probe's answer, or None and ssh's words when the host could not be reached.
        Raises _NotAboutTheNode for every other failure."""
        try:
            return self._run(self._argv(node, mode), self._timeout), None
        except CommandError as error:
            if error.returncode == 255 and any(sign in error.stderr for sign in _HOST_SILENT):
                return None, error.stderr.strip()[-500:]
            raise _NotAboutTheNode(f"probe {mode} of {node}: {error}") from None
        except AdapterError as error:
            raise _NotAboutTheNode(f"probe {mode} of {node}: {error}") from None

    def _gap(self, error: str, now: float) -> dict[str, Any]:
        return make_record(
            cell=self._cell,
            source=self.source,
            kind="collector.gap",
            subject=("cell", self._cell),
            payload={"collector": self.name, "command": self.command(), "error": error[:2000], "since": now},
            collector=self._collector,
            observed_at=now,
        )

    def _record(self, kind: str, node: str, payload: dict[str, Any], now: float, ts: float | None, raw: str):
        return make_record(
            cell=self._cell,
            source=self.source,
            kind=kind,
            subject=("node", node),
            payload=payload,
            collector=self._collector,
            observed_at=now,
            ts=ts,
            raw=raw,
        )

    def _probe(self, node: str, now: float) -> list[dict[str, Any]]:
        answer, silent = self._ask(node, "node")
        facts: dict[str, Any] = {}
        if answer is not None:
            try:
                facts = json.loads(answer)
            except ValueError:
                facts = {}
            if not isinstance(facts, dict) or facts.get("node") != node:
                raise _NotAboutTheNode(
                    f"probe node of {node}: the answer is not about {node}: {answer[:200]}"
                )
        port = facts.get("port")
        if not isinstance(port, int) or isinstance(port, bool) or not 0 < port < 65536:
            port = DEFAULT_PORT

        def fact(key: str, kind: type) -> Any:
            value = facts.get(key)
            return (
                value if isinstance(value, kind) and not (kind is int and isinstance(value, bool)) else None
            )

        payload = {
            "reachable": answer is not None,
            "daemon_active": fact("daemon_active", bool),
            "daemon_process_state": fact("daemon_process_state", str),
            "port_listening": fact("port_listening", bool),
            "port_reachable_from_admin_host": self._connect(node, port, 3.0),
            "uptime_s": fact("uptime_s", int),
        }
        records = [
            self._record(
                "probe.node", node, payload, now, None, answer if answer is not None else silent or ""
            )
        ]
        if answer is None:
            return records
        try:
            health, silent = self._ask(node, "health")
            if health is None:
                raise _NotAboutTheNode(f"probe health of {node}: the host stopped answering: {silent}")
            try:
                result, ts = parse_health_body(json.loads(health), node)
            except ValueError as error:
                raise _NotAboutTheNode(f"probe health of {node}: {error}") from None
        except _NotAboutTheNode as error:
            return [*records, self._gap(str(error), now)]
        result["on_demand"] = True
        records.append(self._record("probe.health_check", node, result, now, ts, health))
        return records

    def poll(self, now: float) -> list[dict[str, Any]]:
        due = sorted(node for node, when in self._due.items() if when <= now)[:MAX_PER_POLL]
        if not due:
            return []
        if not os.access(self._key, os.R_OK):
            raise AdapterError(f"the probe key {self._key} cannot be read")
        records = []
        for node in due:
            try:
                records += self._probe(node, now)
            except _NotAboutTheNode as error:
                records.append(self._gap(str(error), now))
            self._due[node] = now + REPEAT_S
        return records
