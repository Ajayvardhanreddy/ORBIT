"""The node probe: when a node leaves service, ask the node itself what it sees.

It runs over SSH as ``orbit-probe`` with the forced-command key, so the node runs only
``/usr/local/sbin/orbit-probe``. ``node`` gives the daemon's unit, process and port, and
``health`` runs the health check with ``--check-only``, which never drains and never writes
to syslog (D-25). The agent also tries the daemon's port from the admin host itself.

When: a node is probed in the poll after it goes out of service, then every five minutes
while it stays out, at most two nodes per poll so a slow host cannot hold up the loop.

What it records: ``probe.node`` and, when the node answered, ``probe.health_check``. A host
that does not answer is ``reachable: false``. A probe that cannot authenticate (a refused
key, a changed host key, a key that will not load) is not a fact about the node, so it is an
error, which the loop turns into one ``collector.gap``. It never says a node is unreachable
because the agent's own key or config is wrong.
"""

from __future__ import annotations

import json
import os
import re
import socket
from collections.abc import Callable
from pathlib import Path
from typing import Any

from orbit.agent.adapters.base import AdapterError
from orbit.agent.collectors.base import Collector
from orbit.agent.collectors.journal import parse_health_body
from orbit.core.evidence import make_record

REPEAT_S = 300.0
MAX_PER_POLL = 2
DEFAULT_PORT = 6818
_NODE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_NOT_ABOUT_THE_NODE = ("Host key verification failed", "Permission denied", "Load key", "no such identity",
                       "REMOTE HOST IDENTIFICATION HAS CHANGED", "Bad configuration option")  # fmt: skip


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
        timeout: float = 15.0,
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
            self._ssh, "-n", "-i", str(self._key), "-o", "BatchMode=yes",
            "-o", f"UserKnownHostsFile={self._known_hosts}", "-o", "StrictHostKeyChecking=yes",
            "-o", "ConnectTimeout=5", f"{self._user}@{node}", mode,
        ]  # fmt: skip

    def _ask(self, node: str, mode: str) -> tuple[str | None, str | None]:
        """The probe's answer, or None and the reason the host did not answer."""
        try:
            return self._run(self._argv(node, mode), self._timeout), None
        except AdapterError as error:
            if any(sign in str(error) for sign in _NOT_ABOUT_THE_NODE):
                raise AdapterError(f"the probe cannot authenticate to {node}: {error}") from None
            return None, str(error)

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
        answer, problem = self._ask(node, "node")
        facts: dict[str, Any] = {}
        if answer is not None:
            try:
                facts = json.loads(answer)
            except ValueError:
                facts = {}
            if not isinstance(facts, dict) or facts.get("node") != node:
                answer, problem, facts = None, f"the probe's answer is not about {node}: {answer[:200]}", {}
        port = facts.get("port")
        if not isinstance(port, int) or isinstance(port, bool) or not 0 < port < 65536:
            port = DEFAULT_PORT
        payload = {
            "reachable": answer is not None,
            "daemon_active": facts.get("daemon_active")
            if isinstance(facts.get("daemon_active"), bool)
            else None,
            "daemon_process_state": facts.get("daemon_process_state")
            if isinstance(facts.get("daemon_process_state"), str)
            else None,
            "port_listening": facts.get("port_listening")
            if isinstance(facts.get("port_listening"), bool)
            else None,
            "port_reachable_from_admin_host": self._connect(node, port, 3.0),
            "uptime_s": facts.get("uptime_s") if isinstance(facts.get("uptime_s"), int) else None,
        }
        records = [
            self._record(
                "probe.node", node, payload, now, None, answer if answer is not None else problem or ""
            )
        ]
        if answer is None:
            return records
        health, _ = self._ask(node, "health")
        if health is None:
            return records
        try:
            result, ts = parse_health_body(json.loads(health), node)
        except ValueError:
            return records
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
            records += self._probe(node, now)
            self._due[node] = now + REPEAT_S
        return records
