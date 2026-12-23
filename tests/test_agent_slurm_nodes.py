"""The Slurm adapter's node view and the recorder's node records, replayed from fixtures
recorded on the lab (Slurm 23.11.4). No cluster is needed."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from orbit.agent.adapters import slurm
from orbit.agent.collectors.recorder import NodeRecorder
from orbit.core.evidence import check_record

FIXTURES = Path(__file__).parent / "fixtures" / "slurm-23.11"
DRAINED = (FIXTURES / "scontrol-show-node-json.drained-by-hc.json").read_text()
STOPPED = (FIXTURES / "scontrol-show-node-json.slurmd-stopped.as-orbit.json").read_text()
IDLE = (FIXTURES / "scontrol-show-node-json.all-idle.as-orbit.json").read_text()


def node_json(name: str, state: list[str], reason: str = "", by: str = "", at: int = 0) -> dict:
    """One node in the shape scontrol printed on the lab, with the fields the adapter reads."""
    return {
        "name": name,
        "state": state,
        "reason": reason,
        "reason_set_by_user": by,
        "reason_changed_at": {"set": True, "infinite": False, "number": at},
        "alloc_cpus": 0,
        "cpus": 2,
    }


def as_text(*nodes: dict) -> str:
    return json.dumps({"nodes": list(nodes), "errors": [], "warnings": []})


def test_a_node_drained_by_the_health_check_is_closed():
    (node,) = slurm.parse_nodes(DRAINED)
    assert node.name == "compute-01"
    assert node.native_state == "IDLE+DRAIN"
    assert node.mode == "closed"
    assert node.busy is False
    assert node.note == "[HC] forced_failure"
    assert node.set_by == "root"
    assert node.since == 1797981997


def test_a_node_whose_slurmd_stopped_is_lost():
    (node,) = slurm.parse_nodes(STOPPED)
    assert node.native_state == "DOWN+NOT_RESPONDING"
    assert node.mode == "lost"
    assert node.note == "Not responding"
    assert node.set_by == "slurm"


def test_a_health_drain_keeps_the_first_failing_run_as_its_start():
    """Recorded 150 s and six failing runs after the hook was made. Each run asked for the
    drain again, and Slurm kept the time of the first."""
    text = (FIXTURES / "scontrol-show-node-json.drained-by-hc-150s.as-orbit.json").read_text()
    (node,) = slurm.parse_nodes(text)
    assert node.mode == "closed"
    assert node.since == 1798059229


def test_a_fast_reboot_leaves_the_node_in_service_with_only_its_boot_time_changed():
    name = "scontrol-show-node-json.compute-03-{}.as-orbit.json"
    before = json.loads((FIXTURES / name.format("before-reboot")).read_text())
    after_text = (FIXTURES / name.format("after-fast-reboot")).read_text()
    (node,) = slurm.parse_nodes(after_text)
    assert node.mode is None and node.native_state == "IDLE"
    after = json.loads(after_text)
    assert after["nodes"][0]["boot_time"]["number"] > before["nodes"][0]["boot_time"]["number"]
    recorder = NodeRecorder(cell="slurm-lab", collector="recorder@test")
    recorder.observe(slurm.parse_nodes(json.dumps(before)), observed_at=1798059521.0)
    assert recorder.observe([node], observed_at=1798059542.0) == []


def test_idle_nodes_are_in_service_with_no_note():
    nodes = slurm.parse_nodes(IDLE)
    assert [node.name for node in nodes] == ["compute-01", "compute-02", "compute-03", "compute-04"]
    assert all(node.mode is None and node.native_state == "IDLE" for node in nodes)
    assert all(node.note is None and node.set_by is None and node.since is None for node in nodes)


@pytest.mark.parametrize(
    ("state", "mode", "busy"),
    [
        (["MIXED", "DRAIN"], "closed", True),
        (["ALLOCATED", "DRAIN"], "closed", True),
        (["IDLE", "DRAIN", "NOT_RESPONDING"], "closed", False),
        (["DOWN", "DRAIN", "NOT_RESPONDING"], "lost", False),
        (["DOWN"], "closed", False),
        (["DOWN", "INVALID_REG"], "rejected", False),
        (["INVAL"], "rejected", False),
        (["DOWN", "DRAIN", "INVALID_REG", "NOT_RESPONDING"], "rejected", False),
        (["IDLE", "NOT_RESPONDING"], None, False),
        (["ALLOCATED"], None, True),
        (["IDLE", "COMPLETING"], None, True),
    ],
)
def test_the_mode_follows_the_contract_precedence(state, mode, busy):
    """docs/DATA_CONTRACTS.md 2.3: rejected, then lost, then closed."""
    (node,) = slurm.parse_nodes(as_text(node_json("compute-02", state, "why", "root", 5)))
    assert node.mode == mode
    assert node.busy is busy
    assert node.native_state == "+".join(state)


def test_scheduler_errors_in_the_json_are_an_error():
    with pytest.raises(slurm.AdapterError, match="denied"):
        slurm.parse_nodes(json.dumps({"nodes": [], "errors": [{"description": "denied"}]}))


@pytest.mark.parametrize("text", ["", "not json", "[]", '{"nodes": "x"}', '{"nodes": [{"state": ["IDLE"]}]}'])
def test_output_that_is_not_the_expected_shape_is_an_error(text):
    with pytest.raises(slurm.AdapterError):
        slurm.parse_nodes(text)


def recorder() -> NodeRecorder:
    return NodeRecorder(cell="slurm-lab", collector="recorder@3f2c1ab")


def test_the_first_poll_records_every_node_once():
    records = recorder().observe(slurm.parse_nodes(IDLE), observed_at=1000.0)
    assert [record["subject"]["id"] for record in records] == [
        "compute-01",
        "compute-02",
        "compute-03",
        "compute-04",
    ]
    assert all(record["kind"] == "node.in_service" for record in records)
    assert all(record["payload"]["before"] is None for record in records)
    assert all(check_record(record) == [] for record in records)


def test_nothing_is_recorded_when_nothing_changed():
    watcher = recorder()
    watcher.observe(slurm.parse_nodes(IDLE), observed_at=1000.0)
    assert watcher.observe(slurm.parse_nodes(IDLE), observed_at=1005.0) == []


def test_a_drain_is_one_out_of_service_record_with_before_and_the_reason_time():
    watcher = recorder()
    watcher.observe([slurm.parse_nodes(IDLE)[0]], observed_at=1000.0)
    (record,) = watcher.observe(slurm.parse_nodes(DRAINED), observed_at=1797982000.0)
    assert record["kind"] == "node.out_of_service"
    assert record["source"] == "slurm.scontrol"
    assert record["ts"] == 1797981997
    assert record["payload"] == {
        "mode": "closed",
        "busy": False,
        "note": "[HC] forced_failure",
        "set_by": "root",
        "since": 1797981997,
        "native_state": "IDLE+DRAIN",
        "before": {"mode": None, "native_state": "IDLE", "note": None},
    }
    assert '"[HC] forced_failure"' in record["raw"]
    assert check_record(record) == []


def test_a_resume_is_one_in_service_record_timed_when_it_was_seen():
    watcher = recorder()
    watcher.observe(slurm.parse_nodes(DRAINED), observed_at=1000.0)
    (record,) = watcher.observe([slurm.parse_nodes(IDLE)[0]], observed_at=2000.0)
    assert record["kind"] == "node.in_service"
    assert record["ts"] == 2000.0
    assert record["payload"]["ts_source"] == "observed"
    assert record["payload"]["before"] == {
        "mode": "closed",
        "native_state": "IDLE+DRAIN",
        "note": "[HC] forced_failure",
    }


def test_jobs_starting_and_ending_on_a_node_in_service_are_not_recorded():
    watcher = recorder()
    watcher.observe(slurm.parse_nodes(as_text(node_json("compute-01", ["IDLE"]))), observed_at=1.0)
    for state in (["ALLOCATED"], ["MIXED"], ["IDLE", "COMPLETING"], ["IDLE"]):
        assert (
            watcher.observe(slurm.parse_nodes(as_text(node_json("compute-01", state))), observed_at=2.0) == []
        )


def test_a_draining_node_that_becomes_idle_is_recorded_because_busy_changed():
    watcher = recorder()
    busy = node_json("compute-02", ["MIXED", "DRAIN"], "planned maintenance", "root", 50)
    idle = node_json("compute-02", ["IDLE", "DRAIN"], "planned maintenance", "root", 50)
    watcher.observe(slurm.parse_nodes(as_text(busy)), observed_at=60.0)
    (record,) = watcher.observe(slurm.parse_nodes(as_text(idle)), observed_at=90.0)
    assert record["payload"]["busy"] is False
    assert record["payload"]["before"]["native_state"] == "MIXED+DRAIN"


def test_not_responding_on_a_node_in_service_is_recorded():
    watcher = recorder()
    watcher.observe(slurm.parse_nodes(as_text(node_json("compute-04", ["IDLE"]))), observed_at=1.0)
    (record,) = watcher.observe(
        slurm.parse_nodes(as_text(node_json("compute-04", ["IDLE", "NOT_RESPONDING"]))), observed_at=2.0
    )
    assert record["kind"] == "node.in_service"
    assert record["payload"]["native_state"] == "IDLE+NOT_RESPONDING"


def test_a_node_that_vanishes_is_not_invented_as_a_record():
    watcher = recorder()
    watcher.observe(slurm.parse_nodes(IDLE), observed_at=1.0)
    assert watcher.observe(slurm.parse_nodes(IDLE)[:2], observed_at=2.0) == []
