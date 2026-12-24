"""The agent's spool: batches of evidence on disk, waiting for the server.

Every batch is written here before it is sent, and removed only after the server answered.
So a server outage, or a crash of the agent, loses nothing, and replay is idempotent because
each record keeps the id it got when it was observed.

- One batch per file, named by a rising number, so files replay in the order they were made.
- A file is written under a temporary name, synced, then renamed. A half-written file is
  never read as a batch.
- The spool has a limit on files and on bytes. When full it refuses new batches instead of
  filling the admin host's disk; the shipper reports what was dropped as ``collector.gap``.
- A batch the server refuses, or a file that cannot be read, is moved to ``rejected/`` with
  the reason beside it, so it never blocks the batches behind it. ``rejected/`` has its own
  byte limit: the oldest set-aside batches are pruned first, so a server that refuses
  everything cannot fill the disk either. ``pruned`` counts them for the heartbeat.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

BATCH_NAME = re.compile(r"^(\d{12})\.jsonl$")


class Spool:
    def __init__(
        self,
        directory: str | Path,
        max_files: int = 20000,
        batch_limit: int = 1000,
        max_bytes: int = 256 * 1024 * 1024,
        rejected_max_bytes: int = 64 * 1024 * 1024,
    ) -> None:
        self.directory = Path(directory)
        self.directory.mkdir(mode=0o750, parents=True, exist_ok=True)
        self._max_files = max_files
        self._batch_limit = batch_limit
        self._max_bytes = max_bytes
        self._rejected_max_bytes = rejected_max_bytes
        self.pruned = 0
        numbers = [int(match.group(1)) for path in self.pending() if (match := BATCH_NAME.match(path.name))]
        self._next = max(numbers, default=0) + 1

    def pending(self) -> list[Path]:
        """Batch files waiting to be sent, oldest first."""
        return sorted(path for path in self.directory.iterdir() if BATCH_NAME.match(path.name))

    def append(self, records: list[dict[str, Any]]) -> bool:
        """Write the records as one or more batches. False when the spool is full; then
        nothing of this call is written."""
        chunks = [
            "".join(
                json.dumps(item, sort_keys=True, ensure_ascii=False) + "\n"
                for item in records[i : i + self._batch_limit]
            )
            for i in range(0, len(records), self._batch_limit)
        ]
        waiting = self.pending()
        if len(waiting) + len(chunks) > self._max_files:
            return False
        size = sum(path.stat().st_size for path in waiting) + sum(
            len(chunk.encode("utf-8")) for chunk in chunks
        )
        if size > self._max_bytes:
            return False
        for chunk in chunks:
            self._write(chunk)
        return True

    def _write(self, text: str) -> None:
        name = f"{self._next:012d}.jsonl"
        self._next += 1
        temporary = self.directory / f".tmp-{name}"
        with open(temporary, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, self.directory / name)
        directory = os.open(self.directory, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)

    def read(self, path: Path) -> list[dict[str, Any]]:
        """The records of one batch file. Raises ValueError when the file is not a batch."""
        records = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                item = json.loads(line)
                if not isinstance(item, dict):
                    raise ValueError(f"{path.name}: a line is not a JSON object")
                records.append(item)
        return records

    def ack(self, path: Path) -> None:
        """The server has the batch: remove its file."""
        path.unlink(missing_ok=True)

    def reject(self, path: Path, reason: str) -> None:
        """Move a batch aside with the reason, so it does not block the rest."""
        aside = self.directory / "rejected"
        aside.mkdir(mode=0o750, exist_ok=True)
        (aside / path.with_suffix(".reason").name).write_text(reason[:2000] + "\n", encoding="utf-8")
        os.replace(path, aside / path.name)
        self._prune(aside)

    def _prune(self, aside: Path) -> None:
        """Remove the oldest set-aside batches, with their reasons, until under the limit."""
        batches = sorted(path for path in aside.iterdir() if BATCH_NAME.match(path.name))

        def total() -> int:
            return sum(path.stat().st_size for path in aside.iterdir() if path.is_file())

        while batches and total() > self._rejected_max_bytes:
            oldest = batches.pop(0)
            oldest.unlink(missing_ok=True)
            oldest.with_suffix(".reason").unlink(missing_ok=True)
            self.pruned += 1
