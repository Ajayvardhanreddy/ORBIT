"""Bearer token checks for the server.

The token file is TOML with one ``[[token]]`` table per token: ``sha256`` (the hex SHA-256
of the token), ``role`` and, for an agent or an executor, the ``cell`` it may write to. The
file never holds a token, only hashes (docs/DECISIONS.md D-29).

Roles: ``agent`` and ``exec`` belong to one cell. ``operator`` and ``viewer`` are people and
see every cell. No role can approve a plan. Approving needs a signature the server cannot make.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

from orbit.core.tokens import token_hash

ROLES = ("agent", "exec", "operator", "viewer")
CELL_ROLES = ("agent", "exec")
_HASH = re.compile(r"^[0-9a-f]{64}$")
_CELL = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")


class TokenError(ValueError):
    """The token file is malformed. The message names the entry and the field."""


@dataclass(frozen=True)
class Identity:
    role: str
    cell: str | None
    name: str


class TokenBook:
    """Hashes of the tokens the server accepts, with their roles."""

    def __init__(self, entries: dict[str, Identity]) -> None:
        self._entries = entries

    @classmethod
    def load(cls, path: str | Path) -> TokenBook:
        with open(path, "rb") as handle:
            data = tomllib.load(handle)
        entries: dict[str, Identity] = {}
        for number, entry in enumerate(data.get("token", [])):
            where = f"token entry {number}"
            digest = entry.get("sha256")
            if not isinstance(digest, str) or not _HASH.match(digest):
                raise TokenError(f"{where}: sha256 must be 64 lower-case hex characters")
            role = entry.get("role")
            if role not in ROLES:
                raise TokenError(f"{where}: role must be one of {', '.join(ROLES)}")
            cell = entry.get("cell")
            if role in CELL_ROLES and not (isinstance(cell, str) and _CELL.match(cell)):
                raise TokenError(f"{where}: an {role} token needs a cell")
            if role not in CELL_ROLES and cell is not None:
                raise TokenError(f"{where}: a {role} token has no cell")
            if digest in entries:
                raise TokenError(f"{where}: this sha256 is listed twice")
            entries[digest] = Identity(role=role, cell=cell, name=str(entry.get("name", where)))
        return cls(entries)

    def lookup(self, token: str) -> Identity | None:
        return self._entries.get(token_hash(token))
