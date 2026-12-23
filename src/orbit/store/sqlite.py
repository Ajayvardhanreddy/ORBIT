"""The SQLite evidence store.

Each record is kept whole, as JSON with sorted keys, next to the columns that queries need.
The JSON is what ``get``, ``timeline`` and ``export`` return, so a record leaves the store
exactly as it arrived. A duplicate id is dropped, never merged: the first copy stays.

The append-only rule lives in the database, not only in this code. Two triggers abort any
UPDATE or DELETE on the evidence table, whoever runs it.
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import Any

from orbit.core.evidence import check_record

ROLES_WITH_HEARTBEAT = ("agent", "exec")
_CELL = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")

SCHEMA = """
CREATE TABLE IF NOT EXISTS evidence (
    id TEXT PRIMARY KEY,
    cell TEXT NOT NULL,
    ts REAL NOT NULL,
    observed_at REAL NOT NULL,
    received_at REAL NOT NULL,
    source TEXT NOT NULL,
    kind TEXT NOT NULL,
    subject_type TEXT NOT NULL,
    subject_id TEXT NOT NULL,
    record TEXT NOT NULL
) STRICT;
CREATE INDEX IF NOT EXISTS evidence_subject ON evidence (cell, subject_type, subject_id, ts, id);
CREATE INDEX IF NOT EXISTS evidence_time ON evidence (cell, ts, id);
CREATE TRIGGER IF NOT EXISTS evidence_no_update BEFORE UPDATE ON evidence
BEGIN
    SELECT RAISE(ABORT, 'evidence is append-only: UPDATE is not allowed');
END;
CREATE TRIGGER IF NOT EXISTS evidence_no_delete BEFORE DELETE ON evidence
BEGIN
    SELECT RAISE(ABORT, 'evidence is append-only: DELETE is not allowed');
END;
CREATE TABLE IF NOT EXISTS heartbeat (
    cell TEXT NOT NULL,
    role TEXT NOT NULL,
    received_at REAL NOT NULL,
    body TEXT NOT NULL,
    PRIMARY KEY (cell, role)
) STRICT;
"""


class StoreError(ValueError):
    """A record or a request the store refuses. The message says which one and why."""


def _dump(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False)


class Store:
    """One SQLite file. Safe to share between threads; every call takes one lock."""

    def __init__(self, path: str | Path, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._db.execute("PRAGMA journal_mode = WAL")
        self._db.execute("PRAGMA synchronous = FULL")
        self._db.executescript(SCHEMA)

    def __enter__(self) -> Store:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def add_evidence(self, records: Iterable[dict[str, Any]]) -> tuple[int, int]:
        """Store a batch. Returns (new, duplicate). Every record is checked first, and one
        invalid record refuses the whole batch, so a batch is stored whole or not at all."""
        batch = list(records)
        for number, item in enumerate(batch):
            problems = check_record(item)
            if problems:
                raise StoreError(f"record {number}: " + "; ".join(problems))
        received_at = self._clock()
        new = 0
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                for item in batch:
                    cursor = self._db.execute(
                        "INSERT OR IGNORE INTO evidence (id, cell, ts, observed_at, received_at,"
                        " source, kind, subject_type, subject_id, record)"
                        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            item["id"],
                            item["cell"],
                            float(item["ts"]),
                            float(item["observed_at"]),
                            received_at,
                            item["source"],
                            item["kind"],
                            item["subject"]["type"],
                            item["subject"]["id"],
                            _dump(item),
                        ),
                    )
                    new += cursor.rowcount
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
        return new, len(batch) - new

    def get(self, record_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._db.execute("SELECT record FROM evidence WHERE id = ?", (record_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def count(self, cell: str | None = None) -> int:
        with self._lock:
            if cell is None:
                return self._db.execute("SELECT COUNT(*) FROM evidence").fetchone()[0]
            return self._db.execute("SELECT COUNT(*) FROM evidence WHERE cell = ?", (cell,)).fetchone()[0]

    def timeline(
        self,
        cell: str,
        subject: tuple[str, str],
        since: float | None = None,
        until: float | None = None,
        kinds: Iterable[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Records about one subject, oldest first by ``ts``, then by id. ``since`` and
        ``until`` are inclusive."""
        sql = "SELECT record FROM evidence WHERE cell = ? AND subject_type = ? AND subject_id = ?"
        values: list[Any] = [cell, subject[0], subject[1]]
        sql, values = self._window(sql, values, since, until, kinds)
        with self._lock:
            rows = self._db.execute(sql + " ORDER BY ts, id", values).fetchall()
        return [json.loads(row[0]) for row in rows]

    def export(self, cell: str, since: float | None = None, until: float | None = None) -> Iterator[str]:
        """One JSON line per record of the cell, oldest first, with sorted keys and no
        trailing newline on each line."""
        sql, values = self._window("SELECT record FROM evidence WHERE cell = ?", [cell], since, until, None)
        with self._lock:
            rows = self._db.execute(sql + " ORDER BY ts, id", values).fetchall()
        for row in rows:
            yield row[0]

    def replay(self, lines: Iterable[str]) -> tuple[int, int]:
        """Load exported JSON lines into this store. Returns (new, duplicate)."""
        return self.add_evidence(json.loads(line) for line in lines if line.strip())

    def record_heartbeat(self, cell: str, role: str, body: dict[str, Any]) -> None:
        if not _CELL.match(cell):
            raise StoreError("cell: 1 to 32 characters of a-z, 0-9 and -")
        if role not in ROLES_WITH_HEARTBEAT:
            raise StoreError(f"role: only {', '.join(ROLES_WITH_HEARTBEAT)} send a heartbeat")
        with self._lock:
            self._db.execute(
                "INSERT INTO heartbeat (cell, role, received_at, body) VALUES (?, ?, ?, ?)"
                " ON CONFLICT (cell, role) DO UPDATE SET"
                " received_at = excluded.received_at, body = excluded.body",
                (cell, role, self._clock(), _dump(body)),
            )

    def cells(self) -> list[dict[str, Any]]:
        """Every cell the store has heard of, with its last heartbeat per role and its
        newest evidence."""
        with self._lock:
            beats = self._db.execute("SELECT cell, role, received_at, body FROM heartbeat").fetchall()
            counts = self._db.execute(
                "SELECT cell, COUNT(*), MAX(observed_at) FROM evidence GROUP BY cell"
            ).fetchall()
        found: dict[str, dict[str, Any]] = {}
        for cell, total, newest in counts:
            found[cell] = {
                "cell": cell,
                "heartbeats": {},
                "newest_evidence_observed_at": newest,
                "evidence_count": total,
            }
        for cell, role, received_at, body in beats:
            entry = found.setdefault(
                cell,
                {"cell": cell, "heartbeats": {}, "newest_evidence_observed_at": None, "evidence_count": 0},
            )
            entry["heartbeats"][role] = {"received_at": received_at, "body": json.loads(body)}
        return [found[cell] for cell in sorted(found)]

    @staticmethod
    def _window(
        sql: str, values: list[Any], since: float | None, until: float | None, kinds: Iterable[str] | None
    ) -> tuple[str, list[Any]]:
        if since is not None:
            sql += " AND ts >= ?"
            values.append(since)
        if until is not None:
            sql += " AND ts <= ?"
            values.append(until)
        if kinds is not None:
            kinds = list(kinds)
            sql += f" AND kind IN ({', '.join('?' for _ in kinds)})" if kinds else " AND 0"
            values.extend(kinds)
        return sql, values
