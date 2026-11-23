import threading

import pytest

from orbit.core import ids


def test_new_id_has_prefix_and_26_characters():
    value = ids.new_id("ev")
    assert value.startswith("ev-")
    assert len(value) == 3 + 26
    assert ids.is_sortable_id(value)
    assert ids.is_sortable_id(value, prefix="ev")
    assert not ids.is_sortable_id(value, prefix="pl")


def test_ids_sort_in_creation_order():
    made = [ids.new_id("ev") for _ in range(2000)]
    assert made == sorted(made)
    assert len(set(made)) == len(made)


def test_ids_keep_increasing_when_the_clock_stands_still():
    generator = ids.IdGenerator(clock=lambda: 1795300000.0, random_bytes=lambda n: b"\x00" * n)
    made = [generator.new("ev") for _ in range(50)]
    assert made == sorted(made)
    assert len(set(made)) == 50


def test_ids_keep_increasing_when_the_clock_steps_back():
    times = iter([1795300000.5, 1795300000.1, 1795299990.0])
    generator = ids.IdGenerator(clock=lambda: next(times))
    first, second, third = (generator.new("ev") for _ in range(3))
    assert first < second < third


def test_timestamp_is_recovered_from_the_id():
    generator = ids.IdGenerator(clock=lambda: 1795300000.123)
    assert ids.timestamp_ms(generator.new("ev")) == 1795300000123


def test_generator_is_safe_across_threads():
    generator = ids.IdGenerator()
    made: list[str] = []
    lock = threading.Lock()

    def work():
        local = [generator.new("ev") for _ in range(500)]
        with lock:
            made.extend(local)

    threads = [threading.Thread(target=work) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(set(made)) == 4000


@pytest.mark.parametrize("prefix", ["", "e", "EV", "ev1", "toolongprefix", "e-v"])
def test_bad_prefix_is_rejected(prefix):
    with pytest.raises(ValueError):
        ids.new_id(prefix)


@pytest.mark.parametrize(
    "value",
    [
        None,
        42,
        "",
        "ev-",
        "ev-01KANH3SP6W0M4X8Q2T7VZ5B9",
        "ev-81KANH3SP6W0M4X8Q2T7VZ5B9C",
        "ev-01KANH3SP6W0M4X8Q2T7VZ5BIL",
    ],
)
def test_malformed_ids_are_not_sortable_ids(value):
    assert not ids.is_sortable_id(value)


def test_running_out_of_ids_in_one_millisecond_is_an_error():
    generator = ids.IdGenerator(clock=lambda: 1.0, random_bytes=lambda n: b"\xff" * n)
    generator.new("ev")
    with pytest.raises(OverflowError):
        generator.new("ev")


def test_sequence_ids_round_trip():
    assert ids.format_sequence("INV", 42) == "INV-0042"
    assert ids.format_sequence("PLAN", 118) == "PLAN-0118"
    assert ids.format_sequence("INV", 123456) == "INV-123456"
    assert ids.parse_sequence("PLAN-0118") == ("PLAN", 118)


@pytest.mark.parametrize("prefix, number", [("inv", 1), ("INV", 0), ("INV", -3), ("INV", True), ("I", 1)])
def test_bad_sequence_parts_are_rejected(prefix, number):
    with pytest.raises(ValueError):
        ids.format_sequence(prefix, number)


@pytest.mark.parametrize("value", ["INV-42", "inv-0042", "INV0042", "INV-00a2", 7])
def test_bad_sequence_ids_are_rejected(value):
    with pytest.raises(ValueError):
        ids.parse_sequence(value)
