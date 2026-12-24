"""Where the collectors keep their place between runs: one JSON file in the agent's state
folder, ``/var/lib/orbit-agent/state/collectors.json`` on the lab.

It holds offsets, cursors, times and hashes. It never holds a token or record content. It is
written whole to a temporary file, synced, then renamed, so a crash leaves the old file or the
new one, never half of one. A file that cannot be read is set aside and the agent starts
from nothing, which may repeat records but never stops the agent.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any


class StateFile:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.problem: str | None = None

    def load(self) -> dict[str, dict[str, Any]]:
        try:
            text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {}
        except OSError as error:
            self.problem = f"cannot read {self.path}: {error.strerror}"
            return {}
        try:
            data = json.loads(text)
        except ValueError:
            data = None
        if not isinstance(data, dict) or not all(isinstance(value, dict) for value in data.values()):
            self.problem = f"{self.path} was not a state file and was set aside"
            try:
                os.replace(self.path, self.path.with_suffix(".unreadable"))
            except OSError as error:
                self.problem = (
                    f"{self.path} was not a state file and could not be set aside: {error.strerror}"
                )
            return {}
        return data

    def save(self, states: dict[str, dict[str, Any]]) -> None:
        self.path.parent.mkdir(mode=0o750, parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        with open(temporary, "w", encoding="utf-8") as handle:
            json.dump(states, handle, sort_keys=True, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, self.path)
