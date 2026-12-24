"""The shipper: every batch goes into the spool first, then the spool is sent oldest first.

Sending stops at the first batch the server cannot take now, so order is kept: nothing newer
overtakes it. A batch the server refuses is set aside and sending goes on. Records the spool
had no room for are counted, and reported as one ``collector.gap`` record as soon as there is
room again.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any, Protocol

from orbit.agent.client import Rejected, ServerUnavailable
from orbit.agent.spool import Spool
from orbit.core.evidence import make_record


class Sender(Protocol):
    def post_evidence(self, cell: str, records: list[dict[str, Any]]) -> tuple[int, int]: ...


class Shipper:
    def __init__(
        self, spool: Spool, sender: Sender, cell: str, commit: str, clock: Callable[[], float] = time.time
    ) -> None:
        self.spool = spool
        self._sender = sender
        self._cell = cell
        self._commit = commit
        self._clock = clock
        self.dropped = 0
        self._dropped_since: float | None = None
        self.last_error: str | None = None

    def ship(self, records: list[dict[str, Any]]) -> None:
        # Send what waits first, so a spool that was full has room before anything new.
        self.flush()
        # A gap report rides in the same batch as the new records, so it never takes a
        # spool slot of its own away from them.
        batch = ([self._gap_record()] if self.dropped else []) + records
        if batch and self.spool.append(batch):
            if self.dropped:
                self.dropped = 0
                self._dropped_since = None
        elif records:
            if self._dropped_since is None:
                self._dropped_since = self._clock()
            self.dropped += len(records)
        self.flush()

    def flush(self) -> int:
        """Send waiting batches, oldest first. Returns how many batches the server took."""
        taken = 0
        for path in self.spool.pending():
            try:
                records = self.spool.read(path)
            except (OSError, ValueError) as error:
                self.spool.reject(path, f"unreadable batch file: {error}")
                continue
            try:
                self._sender.post_evidence(self._cell, records)
            except ServerUnavailable as error:
                self.last_error = str(error)
                return taken
            except Rejected as error:
                self.spool.reject(path, str(error))
                continue
            self.spool.ack(path)
            self.last_error = None
            taken += 1
        return taken

    def _gap_record(self) -> dict[str, Any]:
        return make_record(
            cell=self._cell,
            source="orbit.agent",
            kind="collector.gap",
            subject=("cell", self._cell),
            payload={
                "collector": "spool",
                "command": "",
                "error": f"the spool was full; {self.dropped} records were dropped",
                "since": self._dropped_since,
            },
            collector=f"spool@{self._commit}",
            observed_at=self._clock(),
        )
