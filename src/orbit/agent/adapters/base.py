"""What every scheduler adapter gives the collectors.

The types here are the scheduler-neutral view. A Slurm node and an LSF host both become a
``NodeState``. Nothing in this module runs a command.
"""

from __future__ import annotations

from dataclasses import dataclass


class AdapterError(RuntimeError):
    """A scheduler command failed or printed something the adapter cannot read. The message
    names the command and what went wrong. Collectors turn it into ``collector.gap``."""


class CommandError(AdapterError):
    """A command ran and exited non-zero. ``returncode`` and the whole ``stderr`` are kept, so
    a caller can tell, say, ssh's own failure (255) from the remote command's."""

    def __init__(self, message: str, returncode: int, stderr: str) -> None:
        super().__init__(message)
        self.returncode = returncode
        self.stderr = stderr


@dataclass(frozen=True)
class NodeState:
    """One node as the scheduler reports it.

    ``mode`` is None for a node in service, else ``closed``, ``lost`` or ``rejected``
    (docs/DATA_CONTRACTS.md 2.3). ``native_state`` is the scheduler's own state, flags joined
    with ``+``. ``note`` is the reason a person or daemon gave. ``since`` is when that reason
    was set, in whole epoch seconds, if the scheduler says. ``raw`` is what it printed.
    """

    name: str
    native_state: str
    mode: str | None
    busy: bool
    note: str | None
    set_by: str | None
    since: int | None
    raw: str


@dataclass(frozen=True)
class JobState:
    """One job as the scheduler's queue shows it.

    ``id`` is the scheduler's own id as text, ``1234_7`` for an array task. ``state`` is the
    scheduler's state, flags joined with ``+``. ``reason`` is its pending reason and
    ``reason_class`` the class from docs/DATA_CONTRACTS.md 2.4, both None when the job is not
    pending. ``request`` holds what the job asked for, ``array`` its array fields or None.
    Times are whole epoch seconds or None.
    """

    id: str
    name: str
    user: str
    partition: str
    submit_time: int | None
    start_time: int | None
    end_time: int | None
    request: dict[str, object]
    array: dict[str, object] | None
    dependency: str | None
    state: str
    reason: str | None
    reason_class: str | None
    nodes: str | None
    raw: str


@dataclass(frozen=True)
class PartitionState:
    """One partition (Slurm) or queue (LSF). ``max_time_s`` and ``max_nodes`` are None when
    there is no limit."""

    name: str
    state: str
    nodes: str
    max_time_s: int | None
    max_nodes: int | None
    raw: str
