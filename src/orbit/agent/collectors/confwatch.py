"""The config watcher: a hash of each watched scheduler config, and a revision when it changes.

The first look at a file is a baseline ``config.revision`` with nothing before it. After that,
a changed hash is a revision with a unified diff and the keys that changed, each with its
scope: ``global`` for a line of its own, or the line's first word for node and partition
lines, such as ``NodeName=compute-[03-04]``. The watcher keeps one copy of each file's
current text in its state folder, so a diff survives a restart. It reads only.

Without the earlier text (a first look, or a kept copy that is missing or does not match its
hash) ``diff`` and ``changed_keys`` are null, never an empty list, which would claim that
nothing changed. ``changed_keys`` holds at most 500 keys, with ``truncated`` true when cut.
The value of any key whose name holds ``pass`` or ``secret``, such as
``AccountingStoragePass``, is replaced by ``REDACTED`` in the text, the diff and the keys,
so it never leaves the host. A file that cannot be read is one gap until it can be read
again, and costs no other file its revision.

Not handled yet: ``Include`` lines are not followed, so a change in an included file is not
seen unless that file is watched too.
"""

from __future__ import annotations

import difflib
import hashlib
import os
import re
import shlex
from pathlib import Path
from typing import Any

from orbit.agent.adapters.base import AdapterError
from orbit.agent.collectors.base import Collector
from orbit.core.evidence import RAW_LIMIT, make_record

READ_LIMIT = 1 << 20
MAX_KEYS = 500
_HASH = re.compile(r"^[0-9a-f]{64}$")
_SECRET_KEY = re.compile(r"(?i)pass|secret")
_SECRET_VALUE = re.compile(
    r"(?i)\b([A-Za-z0-9_]*(?:pass|secret)[A-Za-z0-9_]*)(\s*=\s*)(\"[^\"]*\"|'[^']*'|\S+)"
)


def redact(text: str) -> str:
    """The text with the value of every password-like key replaced by REDACTED."""
    return _SECRET_VALUE.sub(lambda found: f"{found.group(1)}{found.group(2)}REDACTED", text)


_SCOPED = ("nodename", "partitionname", "nodeset", "downnodes", "frontendname", "switchname")


def parse_slurm_conf(text: str) -> dict[tuple[str, str], str]:
    """``{(scope, key): value}`` for every ``key=value`` in a slurm.conf. Comments and quotes
    are read as Slurm reads them; a line that cannot be split is kept whole under its own key."""
    keys: dict[tuple[str, str], str] = {}
    for number, line in enumerate(text.splitlines(), start=1):
        try:
            words = shlex.split(line, comments=True)
        except ValueError:
            keys[("global", f"line {number}")] = line.strip()
            continue
        pairs = [word.partition("=") for word in words]
        if not pairs:
            continue
        scope = "global"
        if pairs[0][0].lower() in _SCOPED:
            scope, pairs = f"{pairs[0][0]}={pairs[0][2]}", pairs[1:]
        for key, _, value in pairs:
            keys[(scope, key)] = value
    return keys


def changed_keys(before: str, after: str) -> list[dict[str, str | None]]:
    old, new = parse_slurm_conf(before), parse_slurm_conf(after)
    changes = []
    for scope, key in sorted(set(old) | set(new)):
        if old.get((scope, key)) != new.get((scope, key)):
            changes.append(
                {"scope": scope, "key": key, "before": old.get((scope, key)), "after": new.get((scope, key))}
            )
    return changes


class ConfigCollector(Collector):
    name = "confwatch"
    label = "confwatch"
    source = "slurm.conf"
    every = 10.0

    def __init__(self, paths: tuple[str, ...], state_dir: Path, cell: str, commit: str) -> None:
        super().__init__()
        self._paths = paths
        self._copies = state_dir / "confwatch"
        self._cell = cell
        self._collector = f"{self.label}@{commit}"
        self._hashes: dict[str, str] = {}
        self._failing: set[str] = set()

    def command(self) -> str:
        return "read " + " ".join(self._paths)

    def _read(self, path: str) -> bytes:
        try:
            with open(path, "rb") as handle:
                data = handle.read(READ_LIMIT + 1)
        except OSError as error:
            raise AdapterError(f"cannot read {path}: {error.strerror}") from None
        if len(data) > READ_LIMIT:
            raise AdapterError(f"{path} is larger than {READ_LIMIT} bytes")
        return data

    def _previous_text(self, digest: str | None) -> str | None:
        """The kept text for a hash, only when the hash is one and the copy still matches it."""
        if digest is None or not _HASH.match(digest):
            return None
        try:
            data = (self._copies / digest).read_bytes()
        except OSError:
            return None
        if hashlib.sha256(data).hexdigest() != digest:
            return None
        return data.decode("utf-8", errors="replace")

    def _keep(self, data: bytes, digest: str, previous: str | None) -> None:
        self._copies.mkdir(mode=0o750, parents=True, exist_ok=True)
        copy = self._copies / digest
        if not copy.exists():
            temporary = copy.with_suffix(".tmp")
            with open(temporary, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            temporary.replace(copy)
        if (
            previous
            and _HASH.match(previous)
            and previous != digest
            and previous not in self._hashes.values()
        ):
            (self._copies / previous).unlink(missing_ok=True)

    def _gap(self, path: str, error: str, now: float) -> dict[str, Any]:
        return make_record(
            cell=self._cell,
            source=self.source,
            kind="collector.gap",
            subject=("cell", self._cell),
            payload={"collector": self.name, "command": f"read {path}", "error": error[:2000], "since": now},
            collector=self._collector,
            observed_at=now,
        )

    def _revision(
        self, path: str, data: bytes, digest: str, previous: str | None, now: float
    ) -> dict[str, Any]:
        text = data.decode("utf-8", errors="replace")
        before = self._previous_text(previous)
        diff = None
        keys: list[dict[str, str | None]] | None = None
        payload: dict[str, Any] = {"path": path, "sha256": digest, "previous_sha256": previous}
        if before is not None:
            old_lines, new_lines = redact(before).splitlines(), redact(text).splitlines()
            lines = difflib.unified_diff(
                old_lines, new_lines, f"{path} {previous}", f"{path} {digest}", lineterm=""
            )
            diff = "\n".join(lines)[:RAW_LIMIT]
            keys = [
                {**change, "before": "REDACTED", "after": "REDACTED"}
                if _SECRET_KEY.search(str(change["key"]))
                else change
                for change in changed_keys(before, text)
            ]
            if len(keys) > MAX_KEYS:
                keys, payload["truncated"] = keys[:MAX_KEYS], True
        payload.update(diff=diff, changed_keys=keys)
        return make_record(
            cell=self._cell,
            source=self.source,
            kind="config.revision",
            subject=("config", path),
            payload=payload,
            collector=self._collector,
            observed_at=now,
            raw=redact(text),
        )

    def poll(self, now: float) -> list[dict[str, Any]]:
        records = []
        for path in self._paths:
            try:
                data = self._read(path)
            except AdapterError as error:
                if path not in self._failing:
                    self._failing.add(path)
                    records.append(self._gap(path, str(error), now))
                continue
            self._failing.discard(path)
            digest = hashlib.sha256(data).hexdigest()
            previous = self._hashes.get(path)
            if digest == previous:
                continue
            records.append(self._revision(path, data, digest, previous, now))
            self._hashes[path] = digest
            self._keep(data, digest, previous)
        return records

    def save(self) -> dict[str, Any]:
        return {"hashes": dict(self._hashes)}

    def restore(self, saved: dict[str, Any]) -> None:
        hashes = saved.get("hashes")
        if isinstance(hashes, dict):
            self._hashes = {
                str(path): digest
                for path, digest in hashes.items()
                if isinstance(digest, str) and _HASH.match(digest)
            }
