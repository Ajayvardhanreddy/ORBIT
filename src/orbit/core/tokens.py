"""Bearer tokens: make one, and hash one.

A token is made on the machine that uses it, and only its SHA-256 hash is copied into the
server's token file (docs/DECISIONS.md D-29). The server never stores or prints a token, so
a copy of its disk gives no usable token.

This module never writes a token anywhere. Callers do, with mode 0600.
"""

from __future__ import annotations

import hashlib
import re
import secrets

PREFIX = "orbit_"
_TOKEN = re.compile(r"^orbit_[A-Za-z0-9_-]{43}$")


def new_token() -> str:
    """A new token: ``orbit_`` and 32 random bytes in URL-safe base64."""
    return PREFIX + secrets.token_urlsafe(32)


def looks_like_token(value: object) -> bool:
    return isinstance(value, str) and bool(_TOKEN.match(value))


def token_hash(token: str) -> str:
    """The hex SHA-256 of the token text. This is what the server's token file holds."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
