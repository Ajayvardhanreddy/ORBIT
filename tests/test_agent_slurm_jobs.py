"""Jobs and partitions: the Slurm adapter's view and the recorder's records, replayed from
squeue and scontrol output recorded on the lab as orbit (Slurm 23.11.4)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from orbit.agent.adapters import slurm
from orbit.agent.adapters.base import AdapterError
from orbit.agent.collectors.recorder import JobCollector, JobRecorder, PartitionCollector, PartitionRecorder
from orbit.core.evidence import check_record

FIXTURES = Path(__file__).parent / "fixtures" / "slurm-23.11"
PINNED = (FIXTURES / "squeue-json.job-pinned-to-drained-node.as-orbit.json").read_text()
ALL_DRAINED = (FIXTURES / "squeue-json.partition-all-drained.as-orbit.json").read_text()
EMPTY = (FIXTURES / "squeue-json.empty.as-orbit.json").read_text()
PARTITIONS = (FIXTURES / "scontrol-show-partition-json.all-idle.as-orbit.json").read_text()


def with_job(text: str, job_id: int, **changes: object) -> str:
    """The recorded output with one job's fields changed, for a state the lab has not shown."""
    data = json.loads(text)
    for job in data["jobs"]:
        if job["job_id"] == job_id:
            job.update(changes)
    return json.dumps(data)


def test_a_job_pinned_to_a_drained_node_is_pending_on_required_nodes():
    jobs = {job.id: job for job in slurm.parse_jobs(PINNED)}
    job = jobs["40"]
    assert (job.name, job.user, job.partition) == ("orbit-drill-pinned", "ubuntu", "eda")
    assert job.state == "PENDING"
    assert job.reason == "ReqNodeNotAvail"
    assert job.reason_class == "required_nodes_unavailable"
    assert job.request == {
        "cpus": 1,
        "mem_mb": 800,
        "nodes": 1,
        "time_limit_s": 120,
        "required_nodes": "compute-01",
        "features": None,
        "exclusive": False,
    }
    assert job.submit_time == 1798059375
    assert job.array is None and job.dependency is None and job.nodes is None


def test_a_job_that_finished_has_no_pending_reason():
    job = {job.id: job for job in slurm.parse_jobs(PINNED)}["41"]
    assert job.state == "COMPLETED"
    assert job.reason is None and job.reason_class is None
    assert job.nodes == "compute-02"


def test_a_job_waiting_on_a_partition_whose_nodes_are_all_drained_keeps_what_the_json_said():
    (job,) = slurm.parse_jobs(ALL_DRAINED)
    assert job.reason == "Resources"
    assert job.reason_class == "resources"


@pytest.mark.parametrize(
    ("reason", "reason_class"),
    [
        ("Resources", "resources"),
        ("Priority", "resources"),
        ("JobArrayTaskLimit", "array_limit"),
        ("Dependency", "dependency"),
        ("DependencyNeverSatisfied", "dependency_never"),
        ("ReqNodeNotAvail", "required_nodes_unavailable"),
        (
            "Nodes required for job are DOWN, DRAINED or reserved for jobs in higher priority partitions",
            "required_nodes_unavailable",
        ),
        ("PartitionTimeLimit", "partition_or_qos_limit"),
        ("PartitionNodeLimit", "partition_or_qos_limit"),
        ("PartitionDown", "partition_or_qos_limit"),
        ("QOSMaxJobsPerUserLimit", "partition_or_qos_limit"),
        ("AssocGrpCpuLimit", "partition_or_qos_limit"),
        ("JobHeldUser", "held"),
        ("JobHeldAdmin", "held"),
        ("BeginTime", "begin_time"),
        ("SomethingNew", "other"),
    ],
)
def test_pending_reasons_map_to_the_contract_classes(reason, reason_class):
    assert slurm.reason_class(reason) == reason_class


def test_an_empty_queue_is_no_jobs_not_an_error():
    assert slurm.parse_jobs(EMPTY) == []


@pytest.mark.parametrize("text", ['{"jobs": "x", "errors": []}', '{"jobs": [{"job_id": "x"}], "errors": []}'])
def test_a_queue_that_is_not_the_expected_shape_is_an_error(text):
    with pytest.raises(AdapterError):
        slurm.parse_jobs(text)


def test_partitions_with_no_limits_have_none_for_each_limit():
    partitions = {partition.name: partition for partition in slurm.parse_partitions(PARTITIONS)}
    assert sorted(partitions) == ["eda", "himem"]
    eda = partitions["eda"]
    assert (eda.state, eda.nodes, eda.max_time_s, eda.max_nodes) == ("UP", "compute-[01-02]", None, None)


def test_a_partition_time_limit_in_minutes_becomes_seconds():
    data = json.loads(PARTITIONS)
    data["partitions"][0]["maximums"]["time"] = {"set": True, "infinite": False, "number": 90}
    data["partitions"][0]["maximums"]["nodes"] = {"set": True, "infinite": False, "number": 2}
    eda = slurm.parse_partitions(json.dumps(data))[0]
    assert (eda.max_time_s, eda.max_nodes) == (5400, 2)


def recorder() -> JobRecorder:
    return JobRecorder(cell="slurm-lab", collector="recorder@3f2c1ab")


def test_a_new_job_is_seen_once_at_its_submit_time():
    jobs = recorder()
    first = jobs.observe(slurm.parse_jobs(PINNED), observed_at=1798059400.0)
    assert [(record["kind"], record["subject"]["id"]) for record in first] == [
        ("job.seen", "40"),
        ("job.seen", "41"),
    ]
    seen = first[0]
    assert seen["ts"] == 1798059375
    assert seen["payload"]["reason_class"] == "required_nodes_unavailable"
    assert seen["payload"]["request"]["mem_mb"] == 800
    assert all(check_record(record) == [] for record in first)
    assert jobs.observe(slurm.parse_jobs(PINNED), observed_at=1798059405.0) == []


def test_a_change_of_state_or_reason_is_one_record_with_before_and_after():
    jobs = recorder()
    jobs.observe(slurm.parse_jobs(PINNED), observed_at=1798059400.0)
    running = with_job(
        PINNED,
        40,
        job_state=["RUNNING"],
        state_reason="None",
        nodes="compute-01",
        start_time={"set": True, "infinite": False, "number": 1798059409},
    )
    (change,) = jobs.observe(slurm.parse_jobs(running), observed_at=1798059410.0)
    assert change["kind"] == "job.state_change"
    assert change["subject"] == {"type": "job", "id": "40"}
    assert change["payload"]["before"] == {
        "state": "PENDING",
        "reason": "ReqNodeNotAvail",
        "reason_class": "required_nodes_unavailable",
    }
    assert change["payload"]["after"] == {"state": "RUNNING", "reason": None, "reason_class": None}
    assert change["payload"]["nodes"] == "compute-01"
    assert change["ts"] == 1798059409
    assert check_record(change) == []


def test_a_reason_change_while_pending_is_recorded_when_it_was_seen():
    jobs = recorder()
    jobs.observe(slurm.parse_jobs(PINNED), observed_at=1798059400.0)
    (change,) = jobs.observe(
        slurm.parse_jobs(with_job(PINNED, 40, state_reason="Priority")), observed_at=1798059420.0
    )
    assert change["payload"]["after"]["reason_class"] == "resources"
    assert change["ts"] == 1798059420.0
    assert change["payload"]["ts_source"] == "observed"


def test_jobs_already_seen_are_not_seen_again_after_a_restart():
    first = recorder()
    first.observe(slurm.parse_jobs(PINNED), observed_at=1798059400.0)
    second = recorder()
    second.restore(first.save())
    assert second.observe(slurm.parse_jobs(PINNED), observed_at=1798059460.0) == []


def test_a_job_that_left_the_queue_is_forgotten():
    jobs = recorder()
    jobs.observe(slurm.parse_jobs(PINNED), observed_at=1798059400.0)
    jobs.observe(slurm.parse_jobs(EMPTY), observed_at=1798059700.0)
    assert jobs.save() == {"jobs": {}}


def test_partitions_are_recorded_once_then_only_when_a_field_changes():
    partitions = PartitionRecorder(cell="slurm-lab", collector="recorder@3f2c1ab")
    first = partitions.observe(slurm.parse_partitions(PARTITIONS), observed_at=1000.0)
    assert [record["subject"]["id"] for record in first] == ["eda", "himem"]
    assert first[0]["payload"] == {
        "before": None,
        "after": {"state": "UP", "nodes": "compute-[01-02]", "max_time_s": None, "max_nodes": None},
        "ts_source": "observed",
    }
    assert partitions.observe(slurm.parse_partitions(PARTITIONS), observed_at=1005.0) == []
    data = json.loads(PARTITIONS)
    data["partitions"][0]["partition"]["state"] = ["DOWN"]
    (change,) = partitions.observe(slurm.parse_partitions(json.dumps(data)), observed_at=1010.0)
    assert change["payload"]["before"]["state"] == "UP"
    assert change["payload"]["after"]["state"] == "DOWN"
    assert all(check_record(record) == [] for record in [*first, change])


def test_the_collectors_run_one_batched_command_each_with_all():
    calls: list[list[str]] = []

    def run(argv: list[str], timeout: float) -> str:
        calls.append(argv)
        return PINNED if "squeue" in argv[0] else PARTITIONS

    adapter = slurm.SlurmAdapter(run=run, scontrol="/usr/bin/scontrol", squeue="/usr/bin/squeue")
    JobCollector(adapter, "slurm-lab", "3f2c1ab").poll(1798059400.0)
    PartitionCollector(adapter, "slurm-lab", "3f2c1ab").poll(1798059400.0)
    assert calls == [
        ["/usr/bin/squeue", "--json", "-a"],
        ["/usr/bin/scontrol", "-a", "show", "partition", "--json"],
    ]
