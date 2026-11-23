"""Entry point of the ``orbit`` command.

Only ``version`` and ``doctor`` do anything yet. Every other command is registered with its
help text and the build day it arrives on, so the command surface in the docs and the one
in the code cannot drift apart unnoticed.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from orbit import __version__
from orbit.cli import doctor

# command -> (build day in docs/BUILD_PLAN.md, one-line help)
PLANNED: dict[str, tuple[int, str]] = {
    "status": (2, "Show each cell, its agent and executor, and the executor's mode."),
    "timeline": (2, "Print the evidence timeline of a job or a node, one record per line."),
    "show": (2, "Print one evidence record by id."),
    "export": (2, "Write an evidence window as JSON lines, for replay with no cluster."),
    "why": (4, "Investigate a job or a node and print the cited report."),
    "plan": (6, "Turn an investigation into a frozen recovery plan and show its hash."),
    "approve": (6, "Sign one plan with your SSH key."),
    "apply": (6, "Ask the cell's executor to carry out an approved plan."),
    "verify": (6, "Check a plan's postconditions against fresh evidence."),
    "export-site": (8, "Write the read-only console as static pages."),
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="orbit",
        description="Fault investigation and supervised recovery for batch compute farms.",
        epilog="Design: docs/ARCHITECTURE.md. Build order: docs/BUILD_PLAN.md.",
    )
    parser.add_argument("--version", action="version", version=f"orbit {__version__}")
    commands = parser.add_subparsers(dest="command", metavar="command")

    commands.add_parser("version", help="Print the version.")
    commands.add_parser(
        "doctor",
        help="Check this machine: Python, ssh-keygen, an approval signature round trip, lab tools.",
    )
    for name, (day, text) in PLANNED.items():
        planned = commands.add_parser(name, help=f"{text} (Day {day}, not built yet)")
        planned.add_argument("args", nargs=argparse.REMAINDER, help=argparse.SUPPRESS)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    options = parser.parse_args(argv)
    if options.command is None:
        parser.print_help()
        return 0
    if options.command == "version":
        print(f"orbit {__version__}")
        return 0
    if options.command == "doctor":
        return doctor.main()
    day, _ = PLANNED[options.command]
    print(
        f"orbit {options.command}: not built yet. It arrives on Day {day} of docs/BUILD_PLAN.md.",
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
