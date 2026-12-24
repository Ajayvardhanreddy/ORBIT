"""Collectors: each turns what an adapter or a log shows into evidence records.

A collector records what it saw, not what it concludes. It writes a record when something
changed, with the value before and after, except the health check, where every run counts.
When it cannot run its command it writes ``collector.gap``: silence is not "fine".
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from orbit.agent.adapters.slurm import SlurmAdapter
    from orbit.agent.collectors.base import Collector
    from orbit.agent.config import AgentConfig


def build_collectors(config: AgentConfig, adapter: SlurmAdapter) -> list[Collector]:
    """Every collector the agent runs, in the order it polls them each tick."""
    import shutil

    from orbit.agent.adapters.slurm import run_command
    from orbit.agent.collectors.accounting import EndedJobCollector, NodeEventCollector
    from orbit.agent.collectors.confwatch import ConfigCollector
    from orbit.agent.collectors.journal import HealthLogCollector, JournalCollector
    from orbit.agent.collectors.nodeprobe import NodeProbeCollector
    from orbit.agent.collectors.recorder import JobCollector, NodeCollector, PartitionCollector

    journalctl = shutil.which("journalctl") or "/usr/bin/journalctl"
    ssh = shutil.which("ssh") or "/usr/bin/ssh"
    return [
        NodeCollector(adapter, config.cell, config.commit),
        JobCollector(adapter, config.cell, config.commit),
        PartitionCollector(adapter, config.cell, config.commit),
        HealthLogCollector(config.health_logs, config.cell, config.commit),
        *(
            JournalCollector(unit, run_command, journalctl, config.cell, config.commit)
            for unit in config.journal_units
        ),
        ConfigCollector(config.config_paths, config.state_dir, config.cell, config.commit),
        EndedJobCollector(adapter, config.cell, config.commit),
        NodeEventCollector(adapter, config.cell, config.commit),
        NodeProbeCollector(
            run_command,
            ssh,
            config.probe_user,
            config.probe_key,
            config.probe_known_hosts,
            config.cell,
            config.commit,
        ),
    ]
