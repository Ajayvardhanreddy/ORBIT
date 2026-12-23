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
    from orbit.agent.collectors.recorder import JobCollector, NodeCollector, PartitionCollector

    return [
        NodeCollector(adapter, config.cell, config.commit),
        JobCollector(adapter, config.cell, config.commit),
        PartitionCollector(adapter, config.cell, config.commit),
    ]
