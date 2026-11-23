import hashlib
import json
from pathlib import Path

import pytest

from orbit.core import canonical
from orbit.core.canonical import CanonicalError

VECTORS = json.loads(
    (Path(__file__).parent.parent / "examples" / "canonical-vectors.json").read_text(encoding="utf-8")
)


def test_keys_are_sorted_and_whitespace_is_removed():
    assert canonical.dumps({"b": 1, "a": [True, None, "x"]}) == b'{"a":[true,null,"x"],"b":1}'


def test_key_order_of_the_input_does_not_matter():
    one = {"plan": "PLAN-0118", "nodes": ["compute-01"], "cell": "slurm-lab"}
    two = {"cell": "slurm-lab", "nodes": ["compute-01"], "plan": "PLAN-0118"}
    assert canonical.dumps(one) == canonical.dumps(two)
    assert canonical.sha256_hex(one) == canonical.sha256_hex(two)


def test_list_order_does_matter():
    assert canonical.dumps({"nodes": ["a", "b"]}) != canonical.dumps({"nodes": ["b", "a"]})


def test_non_ascii_text_is_written_as_utf8():
    assert canonical.dumps({"note": "café"}) == b'{"note":"caf\xc3\xa9"}'


def test_sha256_is_the_hash_of_the_canonical_bytes():
    value = {"schema": "orbit.plan/1", "id": "PLAN-0118"}
    assert canonical.sha256_hex(value) == hashlib.sha256(canonical.dumps(value)).hexdigest()


@pytest.mark.parametrize(
    "value",
    [
        {"t": 1.5},
        {"t": float("nan")},
        {"Upper": 1},
        {"with space": 1},
        {1: "x"},
        {"n": 1 << 53},
        {"n": -(1 << 53)},
        {"b": b"bytes"},
        {"s": {1, 2}},
        {"t": (1, 2)},
        object(),
    ],
)
def test_values_with_no_canonical_form_are_rejected(value):
    with pytest.raises(CanonicalError):
        canonical.dumps(value)


def test_too_deep_nesting_is_rejected():
    value: dict = {}
    cursor = value
    for _ in range(canonical.MAX_DEPTH + 1):
        cursor["a"] = {}
        cursor = cursor["a"]
    with pytest.raises(CanonicalError):
        canonical.dumps(value)


def test_loads_round_trips_canonical_bytes():
    data = b'{"a":[true,null,"x"],"b":1}'
    assert canonical.loads(data) == {"a": [True, None, "x"], "b": 1}
    assert canonical.is_canonical(data)


@pytest.mark.parametrize(
    "data",
    [
        b'{"b":1,"a":2}',  # keys not sorted
        b'{"a": 1}',  # whitespace
        b'{"a":1}\n',  # trailing newline
        b'{"a":1,"a":2}',  # duplicate key
        b'{"a":1.0}',  # float
        b'{"a":NaN}',  # constant
        b'{"a":"\\u0041"}',  # escape where the plain character is expected
        b'{"a":1',  # not JSON
        b"\xff\xfe",  # not UTF-8
        b"",
    ],
)
def test_loads_refuses_anything_that_is_not_canonical(data):
    assert not canonical.is_canonical(data)
    with pytest.raises(CanonicalError):
        canonical.loads(data)


def test_loads_needs_bytes():
    with pytest.raises(CanonicalError):
        canonical.loads('{"a":1}')  # type: ignore[arg-type]


@pytest.mark.parametrize("vector", VECTORS["vectors"], ids=lambda vector: vector["name"])
def test_published_vectors(vector):
    """The wrapper's own copy of this logic is tested against the same file on Day 6."""
    data = canonical.dumps(vector["value"])
    assert data.decode("utf-8") == vector["canonical"]
    assert hashlib.sha256(data).hexdigest() == vector["sha256"]
    assert canonical.loads(data) == vector["value"]
