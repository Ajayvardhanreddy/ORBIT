"""The log patterns, in one place (docs/DATA_CONTRACTS.md 2.2).

A pattern is a named regular expression for one journald unit. Each one is tested against a
line recorded on the lab (tests/test_agent_journal.py), so none is added from memory of what a
daemon "usually" prints. The contract names four first patterns. Two have no recorded line
yet and are not here: ``slurmctld.invalid_registration`` and ``slurmd.oom_event`` wait for the
fault lab, and ``kernel.oom_kill`` also needs the kernel log, which the farm does not forward.

A pattern with a ``nodes`` group names the nodes a line is about, as a Slurm hostlist such as
``compute-[01-04]``. Each node gets its own record.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

MAX_HOSTS = 4096
_BRACKET = re.compile(r"\[([^\[\]]*)\]")
_RANGE = re.compile(r"^(\d+)(?:-(\d+))?$")


@dataclass(frozen=True)
class Pattern:
    id: str
    unit: str
    regex: re.Pattern[str]


PATTERNS = (
    # 23.11.4, recorded: "slurmctld: error: Nodes compute-[01-04] not responding" and
    # "slurmctld: error: Nodes compute-04 not responding, setting DOWN".
    Pattern(
        id="slurmctld.node_not_responding",
        unit="slurmctld",
        regex=re.compile(r"^slurmctld: error: Nodes (?P<nodes>\S+) not responding(?:, setting DOWN)?$"),
    ),
)


def _split_top_level(text: str) -> list[str]:
    """Split on commas that are not inside brackets."""
    parts, depth, start = [], 0, 0
    for index, char in enumerate(text):
        if char == "[":
            depth += 1
        elif char == "]":
            depth -= 1
            if depth < 0:
                raise ValueError(f"hostlist {text!r}: a ] with no [")
        elif char == "," and depth == 0:
            parts.append(text[start:index])
            start = index + 1
    if depth:
        raise ValueError(f"hostlist {text!r}: a [ with no ]")
    parts.append(text[start:])
    return parts


def _expand_one(name: str, out: list[str]) -> None:
    found = _BRACKET.search(name)
    if found is None:
        if not name or "[" in name or "]" in name:
            raise ValueError(f"hostlist part {name!r} cannot be read")
        out.append(name)
        if len(out) > MAX_HOSTS:
            raise ValueError(f"hostlist names more than {MAX_HOSTS} hosts")
        return
    head, tail = name[: found.start()], name[found.end() :]
    for item in found.group(1).split(","):
        bounds = _RANGE.match(item)
        if bounds is None:
            raise ValueError(f"hostlist range {item!r} cannot be read")
        first, last = bounds.group(1), bounds.group(2) or bounds.group(1)
        low, high = int(first), int(last)
        if high < low or high - low >= MAX_HOSTS:
            raise ValueError(f"hostlist range {item!r} is empty or too long")
        for number in range(low, high + 1):
            _expand_one(f"{head}{number:0{len(first)}d}{tail}", out)


def expand_hostlist(text: str) -> list[str]:
    """``compute-[01-04]`` to four names. Refuses what it cannot read and lists over 4096."""
    out: list[str] = []
    for part in _split_top_level(text):
        _expand_one(part, out)
    return out


def match_line(pattern: Pattern, line: str) -> list[str] | None:
    """The nodes a matching line names, an empty list for a match about the whole cell, or
    None when the line does not match."""
    found = pattern.regex.match(line)
    if found is None:
        return None
    nodes = found.groupdict().get("nodes")
    return expand_hostlist(nodes) if nodes else []
