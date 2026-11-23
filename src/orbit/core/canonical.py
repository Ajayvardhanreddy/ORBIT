"""Canonical JSON for documents that are hashed or signed.

A plan is approved by its SHA-256. An approval is signed as bytes. Both only work if every
program writes the same document as the same bytes. This module defines those bytes.

The rules, also stated in docs/DATA_CONTRACTS.md:

- UTF-8, no byte order mark, no trailing newline.
- Object keys are lower-case field names. They are sorted and may not repeat.
- No whitespace between tokens.
- Numbers are integers that fit in 53 bits. Floats are rejected, so times in a signed
  document are whole epoch seconds.
- Strings may hold any text. Non-ASCII characters are written as themselves.
- true, false and null are allowed. Nothing else is.

The root-owned wrapper in sbin/ cannot import this module. It carries its own short copy,
and both are tested against examples/canonical-vectors.json.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

MAX_DEPTH = 32
MAX_INT = (1 << 53) - 1
_KEY = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


class CanonicalError(ValueError):
    """The value cannot be written, or the bytes cannot be read, as canonical JSON."""


def _check(value: Any, depth: int, path: str) -> None:
    if depth > MAX_DEPTH:
        raise CanonicalError(f"{path}: nested deeper than {MAX_DEPTH} levels")
    if value is None or isinstance(value, (bool, str)):
        return
    if isinstance(value, int):
        if abs(value) > MAX_INT:
            raise CanonicalError(f"{path}: integer does not fit in 53 bits")
        return
    if isinstance(value, float):
        raise CanonicalError(f"{path}: floats are not allowed, use whole numbers")
    if isinstance(value, list):
        for index, item in enumerate(value):
            _check(item, depth + 1, f"{path}[{index}]")
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str) or not _KEY.match(key):
                raise CanonicalError(f"{path}: key {key!r} is not a lower-case field name")
            _check(item, depth + 1, f"{path}.{key}")
        return
    raise CanonicalError(f"{path}: type {type(value).__name__} is not allowed")


def dumps(value: Any) -> bytes:
    """Return the canonical bytes of ``value``. Raises CanonicalError if it has none."""
    _check(value, 0, "$")
    text = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    return text.encode("utf-8")


def sha256_hex(value: Any) -> str:
    """SHA-256 of the canonical bytes, as 64 lower-case hex characters."""
    return hashlib.sha256(dumps(value)).hexdigest()


def _reject_float(text: str) -> Any:
    raise CanonicalError(f"floats are not allowed, found {text}")


def _reject_constant(text: str) -> Any:
    raise CanonicalError(f"{text} is not allowed")


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, item in pairs:
        if key in result:
            raise CanonicalError(f"key {key!r} appears twice")
        result[key] = item
    return result


def loads(data: bytes) -> Any:
    """Parse bytes that must already be canonical. Raises CanonicalError otherwise.

    Use this on any document that arrives with a hash or a signature. It refuses input that
    means the same thing but is written differently, so one document has exactly one form.
    """
    if not isinstance(data, (bytes, bytearray)):
        raise CanonicalError("canonical JSON is read from bytes")
    try:
        text = bytes(data).decode("utf-8")
    except UnicodeDecodeError as error:
        raise CanonicalError(f"not valid UTF-8: {error}") from error
    try:
        value = json.loads(
            text,
            object_pairs_hook=_no_duplicates,
            parse_float=_reject_float,
            parse_constant=_reject_constant,
        )
    except CanonicalError:
        raise
    except (json.JSONDecodeError, RecursionError) as error:
        raise CanonicalError(f"not valid JSON: {error}") from error
    if dumps(value) != bytes(data):
        raise CanonicalError("valid JSON, but not written in canonical form")
    return value


def is_canonical(data: bytes) -> bool:
    """True when ``data`` is exactly the canonical form of the value it holds."""
    try:
        loads(data)
    except CanonicalError:
        return False
    return True
