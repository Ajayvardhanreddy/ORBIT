"""What the agent's loop expects of a collector.

A collector reads one source in one batched call and returns evidence records. It never
writes to the scheduler. When its source fails it raises ``AdapterError``, and the loop turns
the first failure of an outage into one ``collector.gap``.

A collector that must not repeat or skip records across a restart (log offsets, journal
cursors, accounting windows, the last config hash) gives its place to the loop through
``save`` and takes it back through ``restore``. The loop saves only after the poll's records
are in the spool, so a crash in between repeats records and never loses one.
"""

from __future__ import annotations

from typing import Any


class Collector:
    """Base class. ``name`` keys the heartbeat status and the gap record, ``label`` goes into
    each record's ``collector`` field with the agent's commit, ``source`` is the evidence
    source a gap is filed under, and ``every`` is the least number of seconds between polls."""

    name = "collector"
    label = "collector"
    source = "orbit.agent"
    every = 0.0

    def __init__(self) -> None:
        self._last_turn: float | None = None

    def take_turn(self, now: float) -> bool:
        """True when this poll should run, and remember that it did."""
        if self._last_turn is not None and now - self._last_turn < self.every:
            return False
        self._last_turn = now
        return True

    def command(self) -> str:
        """The command or source, as a person would type or name it, for gap records."""
        raise NotImplementedError

    def poll(self, now: float) -> list[dict[str, Any]]:
        raise NotImplementedError

    def notice(self, records: list[dict[str, Any]]) -> None:
        """See the records the collectors before this one wrote in the same tick."""

    def save(self) -> dict[str, Any]:
        """Where this collector is, as plain JSON values. Empty when it keeps no place."""
        return {}

    def restore(self, saved: dict[str, Any]) -> None:
        """Take back the place ``save`` gave. Called once, before the first poll."""
