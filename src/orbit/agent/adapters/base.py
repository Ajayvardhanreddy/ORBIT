"""What every scheduler adapter gives the collectors.

The types here are the scheduler-neutral view. A Slurm node and an LSF host both become a
``NodeState``. Nothing in this module runs a command.
"""

from __future__ import annotations

from dataclasses import dataclass


class AdapterError(RuntimeError):
    """A scheduler command failed or printed something the adapter cannot read. The message
    names the command and what went wrong. Collectors turn it into ``collector.gap``."""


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
