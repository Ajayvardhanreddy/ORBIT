"""The evidence commands: ``orbit status``, ``timeline``, ``show``, ``export`` and
``token new``. Each reads from the server and changes nothing, except ``token new``, which
writes a new token file on this machine and prints only its hash entry (D-29)."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from typing import Any

from orbit.cli.api import Client, CliError, Settings, load_settings
from orbit.core import tokens

TOKEN_ROLES = ("agent", "exec", "operator", "viewer")
CELL = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")


def clean(text: str) -> str:
    """Text from the server, safe to print: control characters, such as terminal escape
    sequences hidden in a node's reason, become '?'."""
    return "".join(char if char.isprintable() else "?" for char in text)


def iso(ts: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def summary(record: dict[str, Any]) -> str:
    """A short, plain view of a record's payload for one timeline line."""
    kind, payload = record["kind"], record.get("payload", {})
    if kind == "node.out_of_service":
        return f"{payload.get('mode')} {payload.get('native_state')} {payload.get('note') or ''}".strip()
    if kind == "node.in_service":
        return str(payload.get("native_state"))
    if kind in ("health.check_run", "probe.health_check"):
        failing = [check["name"] for check in payload.get("checks", []) if not check.get("ok")]
        verdict = "ok" if payload.get("ok") else "failing " + ",".join(failing)
        return f"{verdict} action={payload.get('action', 'none')}"
    if kind == "job.seen":
        return f"{payload.get('state')} {payload.get('reason') or ''}".strip()
    if kind == "job.state_change":
        before, after = payload.get("before") or {}, payload.get("after") or {}
        return f"{before.get('state')} -> {after.get('state')} {after.get('reason') or ''}".strip()
    text = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return text if len(text) <= 100 else text[:97] + "..."


def cell_of(options: argparse.Namespace, settings: Settings) -> str:
    cell = options.cell or settings.default_cell
    if not cell:
        raise CliError("no cell given and no default_cell in the config. Use --cell.")
    return cell


def status(options: argparse.Namespace, settings: Settings, client: Client) -> int:
    cells = client.get_json("/v1/cells")["cells"]
    if not cells:
        print("no cell has reported yet")
    for entry in cells:
        beats = entry["heartbeats"]
        parts = [
            f"{role} {round(beats[role]['age_s'])}s ago" if role in beats else f"{role} never"
            for role in ("agent", "exec")
        ]
        newest = entry["newest_evidence_age_s"]
        newest_text = "none" if newest is None else f"{round(newest)}s ago"
        count = entry["evidence_count"]
        print(clean(f"{entry['cell']}  {'  '.join(parts)}  newest evidence {newest_text}  records {count}"))
    return 0


def timeline(options: argparse.Namespace, settings: Settings, client: Client) -> int:
    params = {
        "subject": f"{options.subject_type}:{options.subject_id}",
        "since": options.since,
        "until": options.until,
        "kinds": options.kinds,
    }
    records = client.get_json(f"/v1/cells/{cell_of(options, settings)}/timeline", params)["records"]
    if not records:
        print("no records for this subject in this window", file=sys.stderr)
    for record in records:
        print(clean(f"{iso(record['ts'])}  {record['id']}  {record['kind']:<20}  {summary(record)}"))
    return 0


def show(options: argparse.Namespace, settings: Settings, client: Client) -> int:
    print(json.dumps(client.get_json(f"/v1/evidence/{options.evidence_id}"), indent=2, sort_keys=True))
    return 0


def export(options: argparse.Namespace, settings: Settings, client: Client) -> int:
    lines = client.get_lines(
        f"/v1/cells/{cell_of(options, settings)}/export", {"since": options.since, "until": options.until}
    )
    if options.output == "-":
        for line in lines:
            print(line)
        return 0
    with open(options.output, "x", encoding="utf-8") as handle:
        for line in lines:
            handle.write(line + "\n")
    return 0


def token_new(options: argparse.Namespace) -> int:
    if options.cell is not None and not CELL.match(options.cell):
        raise CliError("--cell must be 1 to 32 characters of a-z, 0-9 and -")
    if options.role in ("agent", "exec") and not options.cell:
        raise CliError(f"an {options.role} token needs --cell")
    if options.role not in ("agent", "exec") and options.cell:
        raise CliError(f"a {options.role} token has no cell")
    token = tokens.new_token()
    try:
        descriptor = os.open(options.out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise CliError(f"{options.out} exists. A token file is never overwritten.") from None
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(token + "\n")
    print("# Add this to the server's token file. It holds the hash, not the token.")
    print("[[token]]")
    print(f'sha256 = "{tokens.token_hash(token)}"')
    print(f'role = "{options.role}"')
    if options.cell:
        print(f'cell = "{options.cell}"')
    return 0


def add_parsers(commands: argparse._SubParsersAction) -> None:
    parser = commands.add_parser(
        "status", help="Show each cell, its agent and executor, and its newest evidence."
    )
    parser.set_defaults(handler=status)

    parser = commands.add_parser(
        "timeline", help="Print the evidence timeline of a job or a node, one record per line."
    )
    parser.add_argument("subject_type", choices=("job", "node", "partition", "config", "cell"))
    parser.add_argument("subject_id")
    parser.add_argument("--cell")
    parser.add_argument("--since", type=float, help="epoch seconds")
    parser.add_argument("--until", type=float, help="epoch seconds")
    parser.add_argument("--kinds", help="comma-separated evidence kinds")
    parser.set_defaults(handler=timeline)

    parser = commands.add_parser("show", help="Print one evidence record by id.")
    parser.add_argument("evidence_id")
    parser.set_defaults(handler=show)

    parser = commands.add_parser(
        "export", help="Write an evidence window as JSON lines, for replay with no cluster."
    )
    parser.add_argument("--cell")
    parser.add_argument("--since", type=float)
    parser.add_argument("--until", type=float)
    parser.add_argument("-o", "--output", default="-", help="a new file, or - for standard output")
    parser.set_defaults(handler=export)

    parser = commands.add_parser("token", help="Make a bearer token on this machine.")
    token_commands = parser.add_subparsers(dest="token_command", required=True)
    new = token_commands.add_parser(
        "new", help="Write a new token to a private file and print its hash entry."
    )
    new.add_argument("--role", required=True, choices=TOKEN_ROLES)
    new.add_argument("--cell")
    new.add_argument("--out", required=True, help="the token file to create, mode 0600")
    new.set_defaults(handler=token_new, needs_server=False)


def run(options: argparse.Namespace) -> int:
    try:
        if getattr(options, "needs_server", True) is False:
            return options.handler(options)
        settings = load_settings()
        return options.handler(options, settings, Client(settings))
    except CliError as error:
        print(f"orbit {options.command}: {error}", file=sys.stderr)
        return 1
    except FileExistsError as error:
        print(f"orbit {options.command}: {error.filename} exists and is never overwritten", file=sys.stderr)
        return 1
