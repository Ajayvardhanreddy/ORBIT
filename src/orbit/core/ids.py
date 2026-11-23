"""Ids for evidence records and for documents.

Two kinds of id exist.

Sortable ids, such as ``ev-01KANH3SP6W0M4X8Q2T7VZ5B9C``. A lower-case prefix, a dash and a
ULID: 48 bits of milliseconds since the Unix epoch, then 80 bits of randomness, written as
26 characters of Crockford base 32. They sort by creation time as plain strings. The agent
makes one when it observes something, so a record keeps the same id through spooling and
replay, and the server can drop a duplicate by id alone.

Sequence ids, such as ``INV-0042`` and ``PLAN-0118``. The server hands them out from a
counter. People read them aloud and type them, so they stay short.
"""

from __future__ import annotations

import os
import re
import threading
import time
from collections.abc import Callable

_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_DECODE = {char: value for value, char in enumerate(_ALPHABET)}
_PREFIX = re.compile(r"^[a-z]{2,8}$")
_SORTABLE = re.compile(r"^([a-z]{2,8})-([0-7][0-9A-HJKMNP-TV-Z]{25})$")
_SEQUENCE = re.compile(r"^([A-Z]{2,8})-([0-9]{4,12})$")
_RANDOM_BITS = 80
_MAX_RANDOM = (1 << _RANDOM_BITS) - 1
_MAX_MILLIS = (1 << 48) - 1


def _encode(value: int, length: int) -> str:
    chars = []
    for _ in range(length):
        chars.append(_ALPHABET[value & 31])
        value >>= 5
    return "".join(reversed(chars))


class IdGenerator:
    """Makes sortable ids. Safe to share between threads.

    Ids from one generator always increase, also when the clock stands still or steps back.
    """

    def __init__(
        self,
        clock: Callable[[], float] = time.time,
        random_bytes: Callable[[int], bytes] = os.urandom,
    ) -> None:
        self._clock = clock
        self._random_bytes = random_bytes
        self._lock = threading.Lock()
        self._last_millis = -1
        self._last_random = 0

    def new(self, prefix: str) -> str:
        if not _PREFIX.match(prefix):
            raise ValueError(f"id prefix must be 2 to 8 lower-case letters, got {prefix!r}")
        with self._lock:
            millis = int(self._clock() * 1000)
            if millis > _MAX_MILLIS:
                raise OverflowError("clock is past the range a ULID can hold")
            if millis > self._last_millis:
                self._last_millis = millis
                self._last_random = int.from_bytes(self._random_bytes(10), "big")
            else:
                if self._last_random >= _MAX_RANDOM:
                    raise OverflowError("ran out of ids inside one millisecond")
                self._last_random += 1
            return f"{prefix}-{_encode(self._last_millis, 10)}{_encode(self._last_random, 16)}"


_default = IdGenerator()


def new_id(prefix: str) -> str:
    """Return a new sortable id with the given prefix, for example ``new_id("ev")``."""
    return _default.new(prefix)


def is_sortable_id(value: object, prefix: str | None = None) -> bool:
    """True when ``value`` is a well-formed sortable id, with ``prefix`` if one is given."""
    if not isinstance(value, str):
        return False
    match = _SORTABLE.match(value)
    if match is None:
        return False
    return prefix is None or match.group(1) == prefix


def timestamp_ms(sortable_id: str) -> int:
    """Milliseconds since the Unix epoch stored in a sortable id."""
    match = _SORTABLE.match(sortable_id)
    if match is None:
        raise ValueError(f"not a sortable id: {sortable_id!r}")
    millis = 0
    for char in match.group(2)[:10]:
        millis = (millis << 5) | _DECODE[char]
    return millis


def format_sequence(prefix: str, number: int) -> str:
    """``format_sequence("INV", 42)`` gives ``"INV-0042"``."""
    if not re.fullmatch(r"[A-Z]{2,8}", prefix):
        raise ValueError(f"sequence prefix must be 2 to 8 upper-case letters, got {prefix!r}")
    if isinstance(number, bool) or not isinstance(number, int) or number < 1:
        raise ValueError(f"sequence number must be a positive integer, got {number!r}")
    return f"{prefix}-{number:04d}"


def parse_sequence(value: str) -> tuple[str, int]:
    """``parse_sequence("PLAN-0118")`` gives ``("PLAN", 118)``."""
    match = _SEQUENCE.match(value) if isinstance(value, str) else None
    if match is None:
        raise ValueError(f"not a sequence id: {value!r}")
    return match.group(1), int(match.group(2))
