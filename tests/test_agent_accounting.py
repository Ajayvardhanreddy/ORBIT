"""The accounting collectors: ended jobs from sacct and node events from sacctmgr, replayed from
output recorded on the lab as orbit (Slurm 23.11.4)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from orbit.agent.adapters import slurm
from orbit.agent.adapters.base import AdapterError
from orbit.agent.collectors.accounting import EndedJobCollector, NodeEventCollector
from orbit.core.evidence import check_record

FIXTURES = Path(__file__).parent / "fixtures" / "slurm-23.11"
SACCT = (FIXTURES / "sacct-json.day1-drill-jobs.as-orbit.json").read_text()
EVENTS_DAY1 = (FIXTURES / "sacctmgr-show-event.day1-drills.as-orbit.txt").read_text()
EVENTS_DRILLS = (FIXTURES / "sacctmgr-show-event.hc-drain-and-down-by-person.as-orbit.txt").read_text()


def test_a_failed_job_ends_with_its_exit_code_memory_and_times():
    jobs = {job["id"]: job for job in slurm.parse_ended_jobs(SACCT)}
    job = jobs["33"]
    assert job["state"] == "FAILED"
    assert (job["exit_code"], job["signal"]) == (1, None)
    assert job["nodes"] == "compute-04"
    assert (job["start"], job["end"]) == (1797983432, 1797983437)
    assert job["req_mem_mb"] == 800
    assert job["max_rss_mb"] == pytest.approx(335872 / 1048576, abs=0.01)
    assert job["oom_killed"] is False


def test_every_recorded_job_ended_and_parses():
    jobs = slurm.parse_ended_jobs(SACCT)
    assert len(jobs) == 37
    assert {job["state"] for job in jobs} == {"COMPLETED", "FAILED"}
    assert all(job["end"] and job["end"] >= job["start"] for job in jobs)


def test_a_job_killed_for_memory_is_marked_oom_killed():
    data = json.loads(SACCT)
    data["jobs"][0]["state"]["current"] = ["OUT_OF_MEMORY"]
    (first, *_) = slurm.parse_ended_jobs(json.dumps(data))
    assert first["oom_killed"] is True


def test_a_job_still_running_is_not_ended():
    data = json.loads(SACCT)
    data["jobs"][0]["time"]["end"] = 0
    data["jobs"][0]["state"]["current"] = ["RUNNING"]
    assert "1" not in {job["id"] for job in slurm.parse_ended_jobs(json.dumps(data))}


def test_node_events_read_with_their_header_and_utc_times():
    events = slurm.parse_node_events(EVENTS_DRILLS)
    assert events == [
        {
            "node": "compute-02",
            "state": "DOWN",
            "reason": "orbit drill: down by hand",
            "start": 1798059376,
            "end": 1798059380,
            "user": "root(0)",
        },
        {
            "node": "compute-01",
            "state": "DRAIN",
            "reason": "[HC] forced_failure",
            "start": 1798059229,
            "end": 1798059406,
            "user": "root(0)",
        },
    ]


def test_an_event_still_open_has_no_end():
    text = EVENTS_DAY1.replace("2026-12-22T23:27:06", "Unknown")
    (first, *_) = slurm.parse_node_events(text)
    assert first["node"] == "compute-01" and first["end"] is None


@pytest.mark.parametrize("text", ["", "Cluster|NodeName\nx|y\n", "nonsense"])
def test_event_output_without_the_expected_header_is_an_error(text):
    with pytest.raises(AdapterError):
        slurm.parse_node_events(text)


class Recorded:
    def __init__(self, output: str) -> None:
        self.output = output
        self.calls: list[list[str]] = []

    def __call__(self, argv: list[str], timeout: float) -> str:
        self.calls.append(argv)
        return self.output


def adapter(run: Recorded) -> slurm.SlurmAdapter:
    return slurm.SlurmAdapter(
        run=run, scontrol="scontrol", sacct="/usr/bin/sacct", sacctmgr="/usr/bin/sacctmgr"
    )


def test_ended_jobs_are_recorded_once_each_at_their_end_time():
    run = Recorded(SACCT)
    collector = EndedJobCollector(adapter(run), cell="slurm-lab", commit="3f2c1ab")
    records = collector.poll(1797990000.0)
    assert run.calls == [["/usr/bin/sacct", "--json", "-a", "-S", "2026-12-22T01:40:00"]]
    assert len(records) == 37
    failed = next(record for record in records if record["subject"]["id"] == "33")
    assert failed["kind"] == "job.ended" and failed["source"] == "slurm.sacct"
    assert failed["ts"] == 1797983437
    assert failed["payload"]["exit_code"] == 1
    assert all(check_record(record) == [] for record in records)
    assert collector.poll(1797990060.0) == []
    assert run.calls[1][-1] == "2026-12-23T01:35:00"


def test_jobs_already_recorded_are_not_recorded_again_after_a_restart():
    first = EndedJobCollector(adapter(Recorded(SACCT)), cell="slurm-lab", commit="3f2c1ab")
    first.poll(1797990000.0)
    second = EndedJobCollector(adapter(Recorded(SACCT)), cell="slurm-lab", commit="3f2c1ab")
    second.restore(json.loads(json.dumps(first.save())))
    assert second.poll(1797990060.0) == []


def test_node_events_are_recorded_when_new_and_again_when_they_end():
    open_text = EVENTS_DRILLS.replace("2026-12-23T20:56:46", "Unknown")
    run = Recorded(open_text)
    collector = NodeEventCollector(adapter(run), cell="slurm-lab", commit="3f2c1ab")
    records = collector.poll(1798059500.0)
    assert run.calls[0] == ["/usr/bin/sacctmgr", "show", "event", "Start=2026-12-22T20:58:20", "-P"]
    assert [(record["subject"]["id"], record["payload"]["end"]) for record in records] == [
        ("compute-02", 1798059380),
        ("compute-01", None),
    ]
    assert records[1]["kind"] == "accounting.node_event"
    assert records[1]["source"] == "slurm.sacctmgr"
    assert records[1]["ts"] == 1798059229
    assert all(check_record(record) == [] for record in records)
    run.output = EVENTS_DRILLS
    (ended,) = collector.poll(1798059600.0)
    assert (ended["subject"]["id"], ended["payload"]["end"]) == ("compute-01", 1798059406)
    assert collector.poll(1798059700.0) == []
