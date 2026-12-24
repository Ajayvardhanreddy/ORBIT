"""The agent's config: ``/etc/orbit/agent.toml`` (docs/DATA_CONTRACTS.md section 9).

The token is read from ``token_file``, which must be readable by its owner only. A config
that is wrong in any field stops the agent with the field named, before it collects anything.
"""

from __future__ import annotations

import re
import stat
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

SCHEDULERS = ("slurm",)
_CELL = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
_COMMIT = re.compile(r"^[0-9a-z]{4,40}$")
_USER = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")
_SAFE_PATH = re.compile(r"^/[A-Za-z0-9/._-]{1,255}$")
_UNIT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.@-]{0,63}$")


class ConfigError(ValueError):
    """The config cannot be used. The message names the field."""


@dataclass(frozen=True)
class AgentConfig:
    cell: str
    scheduler: str
    server_url: str
    token: str
    spool_dir: Path
    poll_seconds: float
    state_dir: Path = field(default=Path("/var/lib/orbit-agent/state"))
    commit: str = "unknown"
    health_logs: tuple[str, ...] = ("/var/log/remote/*/slurm-healthcheck.log",)
    journal_units: tuple[str, ...] = ("slurmctld",)
    config_paths: tuple[str, ...] = ("/etc/slurm/slurm.conf",)
    probe_user: str = "orbit-probe"
    probe_key: Path = field(default=Path("/var/lib/orbit-agent/probe_key"))
    probe_known_hosts: Path = field(default=Path("/var/lib/orbit-agent/known_hosts"))


def _read_token(path: Path) -> str:
    try:
        mode = stat.S_IMODE(path.stat().st_mode)
        token = path.read_text(encoding="utf-8").strip()
    except OSError as error:
        raise ConfigError(f"token_file: cannot read {path}: {error.strerror}") from None
    if mode & 0o077:
        raise ConfigError(f"token_file: {path} can be read by others; it must be mode 0600")
    if not token:
        raise ConfigError(f"token_file: {path} is empty")
    return token


def load_config(path: str | Path) -> AgentConfig:
    try:
        with open(path, "rb") as handle:
            data = tomllib.load(handle)
    except OSError as error:
        raise ConfigError(f"cannot read {path}: {error.strerror}") from None
    except tomllib.TOMLDecodeError as error:
        raise ConfigError(f"{path} is not valid TOML: {error}") from None

    def text(name: str) -> str:
        value = data.get(name)
        if not isinstance(value, str) or not value:
            raise ConfigError(f"{name}: is required")
        return value

    cell = text("cell")
    if not _CELL.match(cell):
        raise ConfigError("cell: 1 to 32 characters of a-z, 0-9 and -")
    scheduler = text("scheduler")
    if scheduler not in SCHEDULERS:
        raise ConfigError(f"scheduler: only {', '.join(SCHEDULERS)} is built")
    server_url = text("server_url")
    if not server_url.startswith(("http://", "https://")):
        raise ConfigError("server_url: must start with http:// or https://")
    poll = data.get("poll_seconds", 5)
    if not isinstance(poll, (int, float)) or isinstance(poll, bool) or not 1 <= poll <= 300:
        raise ConfigError("poll_seconds: must be 1 to 300")
    commit = data.get("commit", "unknown")
    if not isinstance(commit, str) or not _COMMIT.match(commit):
        raise ConfigError("commit: 4 to 40 lower-case letters and digits, such as a short git hash")
    journal = data.get("journal", {})
    if not isinstance(journal, dict):
        raise ConfigError("journal: must be a table")
    health_logs = journal.get("health_logs", ["/var/log/remote/*/slurm-healthcheck.log"])
    units = journal.get("units", ["slurmctld"])
    if not isinstance(health_logs, list) or not all(
        isinstance(item, str) and item.startswith("/") for item in health_logs
    ):
        raise ConfigError("journal.health_logs: a list of absolute paths, globs allowed")
    if not isinstance(units, list) or not all(isinstance(item, str) and _UNIT.match(item) for item in units):
        raise ConfigError("journal.units: a list of systemd unit names such as slurmctld")
    confwatch = data.get("confwatch", {})
    config_paths = confwatch.get("paths", ["/etc/slurm/slurm.conf"]) if isinstance(confwatch, dict) else None
    if not isinstance(config_paths, list) or not all(
        isinstance(item, str) and item.startswith("/") and len(item) <= 128 for item in config_paths
    ):
        raise ConfigError("confwatch.paths: a list of absolute paths of at most 128 characters")
    probe = data.get("probe", {})
    if not isinstance(probe, dict):
        raise ConfigError("probe: must be a table")
    probe_user = probe.get("user", "orbit-probe")
    if not isinstance(probe_user, str) or not _USER.match(probe_user):
        raise ConfigError("probe.user: a unix user name such as orbit-probe")
    probe_paths = {}
    for key, default in (
        ("ssh_key", "/var/lib/orbit-agent/probe_key"),
        ("known_hosts", "/var/lib/orbit-agent/known_hosts"),
    ):
        value = probe.get(key, default)
        if not isinstance(value, str) or not _SAFE_PATH.match(value):
            raise ConfigError(f"probe.{key}: an absolute path of letters, digits, / . _ and -")
        probe_paths[key] = Path(value)
    return AgentConfig(
        cell=cell,
        scheduler=scheduler,
        server_url=server_url,
        token=_read_token(Path(text("token_file"))),
        spool_dir=Path(text("spool_dir")),
        state_dir=Path(text("state_dir")) if "state_dir" in data else Path("/var/lib/orbit-agent/state"),
        poll_seconds=float(poll),
        commit=commit,
        health_logs=tuple(health_logs),
        journal_units=tuple(units),
        config_paths=tuple(config_paths),
        probe_user=probe_user,
        probe_key=probe_paths["ssh_key"],
        probe_known_hosts=probe_paths["known_hosts"],
    )
