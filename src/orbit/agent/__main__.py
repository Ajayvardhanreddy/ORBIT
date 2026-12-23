"""Entry point of ``orbit-agent``: ``orbit-agent [CONFIG]``, default ``/etc/orbit/agent.toml``.

Runs as the unix user ``orbit`` under systemd. Polls until it receives SIGTERM or SIGINT,
then finishes the current poll and exits. A config error stops it at once, with the field
named, before it collects anything.
"""

from __future__ import annotations

import signal
import sys
import threading
import time
from collections.abc import Sequence

DEFAULT_CONFIG = "/etc/orbit/agent.toml"


def main(argv: Sequence[str] | None = None) -> int:
    from orbit.agent.adapters.slurm import SlurmAdapter
    from orbit.agent.client import Client
    from orbit.agent.collectors import build_collectors
    from orbit.agent.config import ConfigError, load_config
    from orbit.agent.runner import Agent
    from orbit.agent.state import StateFile

    arguments = list(sys.argv[1:] if argv is None else argv)
    path = arguments[0] if arguments else DEFAULT_CONFIG
    try:
        config = load_config(path)
    except ConfigError as error:
        print(f"orbit-agent: {path}: {error}", file=sys.stderr)
        return 2
    agent = Agent(
        config,
        Client(config.server_url, config.token),
        build_collectors(config, SlurmAdapter()),
        state=StateFile(config.state_dir / "collectors.json"),
    )
    stop = threading.Event()
    for signal_number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signal_number, lambda *_: stop.set())
    print(f"orbit-agent: cell {config.cell}, polling every {config.poll_seconds} s", file=sys.stderr)
    while not stop.is_set():
        started = time.monotonic()
        agent.tick()
        stop.wait(max(0.0, config.poll_seconds - (time.monotonic() - started)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
