"""The journal collectors: forwarded health check lines and slurmctld's journal, replayed from
lines recorded on the lab. No cluster is needed."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from orbit.agent.adapters.base import AdapterError, CommandError
from orbit.agent.collectors.journal import HealthLogCollector, JournalCollector, parse_health_line
from orbit.agent.collectors.patterns import PATTERNS, expand_hostlist, match_line
from orbit.core.evidence import check_record

FIXTURES = Path(__file__).parent / "fixtures" / "slurm-23.11"
PASSING = (FIXTURES / "remote-slurm-healthcheck.passing.compute-01.as-orbit.log").read_text().splitlines()
DRAINS = (FIXTURES / "remote-slurm-healthcheck.drain-lines.day1.log").read_text().splitlines()
DAY1_JOURNAL = (FIXTURES / "journalctl-slurmctld-json.day1-drills.as-orbit.jsonl").read_text().splitlines()
DRILL_JOURNAL = (
    (FIXTURES / "journalctl-slurmctld-json.hc-drain-down-by-person-pinned-job.as-orbit.jsonl")
    .read_text()
    .splitlines()
)


def test_a_passing_health_line_becomes_a_run_timed_by_the_node():
    payload, ts = parse_health_line(PASSING[-1], "compute-01")
    assert ts == 1798050379
    assert payload["ok"] is True
    assert payload["action"] == "none"
    assert payload["duration_ms"] == 9
    assert [check["name"] for check in payload["checks"]] == [
        "forced_failure",
        "root_disk_full",
        "tmp_not_writable",
    ]


def test_a_drain_line_names_the_failing_check():
    payload, ts = parse_health_line(DRAINS[0], "compute-02")
    assert (payload["ok"], payload["action"], ts) == (False, "drain", 1797982448)
    failing = [check for check in payload["checks"] if not check["ok"]]
    assert failing == [{"name": "root_disk_full", "ok": False, "detail": "root disk at 93%, limit 90%"}]


@pytest.mark.parametrize(
    ("line", "folder", "problem"),
    [
        (PASSING[-1], "compute-02", "host"),
        (PASSING[-1].replace('{"node": "compute-01"', '{"node": "compute-02"'), "compute-01", "node"),
        (PASSING[-1].replace(" slurm-healthcheck: ", " sshd: "), "compute-01", "not a health check line"),
        (PASSING[-1][:-20], "compute-01", "JSON"),
        (PASSING[-1].replace('"ok": true, "checks"', '"ok": "yes", "checks"'), "compute-01", "ok"),
    ],
    ids=["other-host", "other-node-in-body", "other-tag", "cut-short", "ok-not-boolean"],
)
def test_a_health_line_that_does_not_hold_together_is_refused(line, folder, problem):
    with pytest.raises(ValueError, match=problem):
        parse_health_line(line, folder)


def write_logs(root: Path, lines: dict[str, list[str]]) -> None:
    for node, node_lines in lines.items():
        folder = root / node
        folder.mkdir(parents=True, exist_ok=True)
        with open(folder / "slurm-healthcheck.log", "a", encoding="utf-8") as handle:
            handle.writelines(line + "\n" for line in node_lines)


def health(root: Path) -> HealthLogCollector:
    return HealthLogCollector(
        (str(root / "*" / "slurm-healthcheck.log"),), cell="slurm-lab", commit="3f2c1ab", owners={os.getuid()}
    )


def test_the_first_run_starts_at_the_end_and_then_records_every_new_run(tmp_path):
    write_logs(tmp_path, {"compute-01": PASSING[:3]})
    collector = health(tmp_path)
    assert collector.poll(1798060000.0) == []
    write_logs(tmp_path, {"compute-01": PASSING[3:]})
    records = collector.poll(1798060005.0)
    assert [record["ts"] for record in records] == [1798050349, 1798050379]
    assert all(record["kind"] == "health.check_run" and record["source"] == "syslog" for record in records)
    assert all(record["subject"] == {"type": "node", "id": "compute-01"} for record in records)
    assert all(check_record(record) == [] for record in records)
    assert records[0]["raw"] == PASSING[3]
    assert collector.poll(1798060010.0) == []


def test_a_node_folder_that_appears_later_is_read_from_its_start(tmp_path):
    write_logs(tmp_path, {"compute-01": PASSING[:1]})
    collector = health(tmp_path)
    collector.poll(1798060000.0)
    write_logs(tmp_path, {"compute-02": DRAINS[:1]})
    (record,) = collector.poll(1798060005.0)
    assert record["subject"]["id"] == "compute-02"
    assert record["payload"]["action"] == "drain"


def test_a_line_still_being_written_waits_for_its_end(tmp_path):
    write_logs(tmp_path, {"compute-01": PASSING[:1]})
    collector = health(tmp_path)
    collector.poll(1798060000.0)
    path = tmp_path / "compute-01" / "slurm-healthcheck.log"
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(PASSING[1][:50])
    assert collector.poll(1798060005.0) == []
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(PASSING[1][50:] + "\n")
    (record,) = collector.poll(1798060010.0)
    assert record["raw"] == PASSING[1]


def test_a_rotated_log_is_read_again_from_its_start(tmp_path):
    write_logs(tmp_path, {"compute-01": PASSING[:3]})
    collector = health(tmp_path)
    collector.poll(1798060000.0)
    path = tmp_path / "compute-01" / "slurm-healthcheck.log"
    os.replace(path, path.with_suffix(".log.1"))
    write_logs(tmp_path, {"compute-01": PASSING[3:4]})
    (record,) = collector.poll(1798060005.0)
    assert record["ts"] == 1798050349


def test_the_place_in_each_log_survives_a_restart(tmp_path):
    write_logs(tmp_path, {"compute-01": PASSING[:2]})
    first = health(tmp_path)
    first.poll(1798060000.0)
    write_logs(tmp_path, {"compute-01": PASSING[2:3]})
    second = health(tmp_path)
    second.restore(json.loads(json.dumps(first.save())))
    (record,) = second.poll(1798060005.0)
    assert record["raw"] == PASSING[2]


def test_a_bad_line_is_a_gap_record_and_the_good_lines_still_count(tmp_path):
    write_logs(tmp_path, {"compute-01": PASSING[:1]})
    collector = health(tmp_path)
    collector.poll(1798060000.0)
    write_logs(
        tmp_path,
        {"compute-01": ["2026-12-23T18:30:00+00:00 compute-01 slurm-healthcheck: {broken", PASSING[1]]},
    )
    run, gap = collector.poll(1798060005.0)
    assert gap["kind"] == "collector.gap"
    assert gap["payload"]["collector"] == "journal.health"
    assert "1 line(s) refused" in gap["payload"]["error"] and "JSON" in gap["payload"]["error"]
    assert check_record(gap) == []
    assert run["kind"] == "health.check_run"


def test_no_log_at_all_is_an_error_so_the_loop_writes_a_gap(tmp_path):
    with pytest.raises(AdapterError, match="no file matches"):
        health(tmp_path).poll(1798060000.0)


@pytest.mark.parametrize(
    ("text", "nodes"),
    [
        ("compute-01", ["compute-01"]),
        ("compute-[01-04]", ["compute-01", "compute-02", "compute-03", "compute-04"]),
        ("compute-[01,03-04]", ["compute-01", "compute-03", "compute-04"]),
        ("a[1-2],b7", ["a1", "a2", "b7"]),
        ("rack[1-2]-n[1-2]", ["rack1-n1", "rack1-n2", "rack2-n1", "rack2-n2"]),
    ],
)
def test_a_slurm_hostlist_expands_to_each_node(text, nodes):
    assert expand_hostlist(text) == nodes


@pytest.mark.parametrize("text", ["compute-[01-", "compute-[04-01]", "x[1-99999]", "compute-[a-b]"])
def test_a_hostlist_that_cannot_be_read_or_is_too_long_is_refused(text):
    with pytest.raises(ValueError):
        expand_hostlist(text)


def journal_messages(lines: list[str]) -> list[str]:
    messages = []
    for line in lines:
        message = json.loads(line)["MESSAGE"]
        messages.append(bytes(message).decode() if isinstance(message, list) else message)
    return messages


def test_every_pattern_matches_a_line_recorded_on_the_lab():
    recorded = journal_messages(DAY1_JOURNAL) + journal_messages(DRILL_JOURNAL)
    for pattern in PATTERNS:
        assert any(match_line(pattern, line) is not None for line in recorded), pattern.id


def test_not_responding_names_each_node_of_both_recorded_forms():
    recorded = journal_messages(DAY1_JOURNAL)
    (pattern,) = [item for item in PATTERNS if item.id == "slurmctld.node_not_responding"]
    hits = [match_line(pattern, line) for line in recorded]
    assert [hit for hit in hits if hit is not None] == [
        ["compute-01", "compute-02", "compute-03", "compute-04"],
        ["compute-04"],
    ]
    assert match_line(pattern, "slurmctld: Node compute-01 now responding") is None


class Journal:
    """Answers journalctl with recorded entries after the cursor it is given."""

    def __init__(self, lines: list[str]) -> None:
        self.lines = lines
        self.calls: list[list[str]] = []
        self.fail: str | None = None

    def __call__(self, argv: list[str], timeout: float) -> str:
        self.calls.append(argv)
        if isinstance(self.fail, Exception):
            raise self.fail
        if self.fail:
            raise AdapterError(self.fail)
        given = [item for item in argv if item.startswith("--after-cursor=")]
        if given:
            cursor = given[0].split("=", 1)[1]
            cursors = [json.loads(line)["__CURSOR"] if line.startswith("{") else None for line in self.lines]
            return "".join(line + "\n" for line in self.lines[cursors.index(cursor) + 1 :])
        return ""


def test_the_slurmctld_journal_is_read_after_its_cursor_and_matched(tmp_path):
    first_cursor = json.loads(DAY1_JOURNAL[0])["__CURSOR"]
    journal = Journal(DAY1_JOURNAL)
    collector = JournalCollector(
        "slurmctld", run=journal, journalctl="/usr/bin/journalctl", cell="slurm-lab", commit="3f2c1ab"
    )
    collector.restore({"cursor": first_cursor})
    records = collector.poll(1797990000.0)
    assert journal.calls[0] == [
        "/usr/bin/journalctl",
        "-u",
        "slurmctld",
        "-o",
        "json",
        "--no-pager",
        f"--after-cursor={first_cursor}",
    ]
    assert [record["subject"]["id"] for record in records] == [
        "compute-01",
        "compute-02",
        "compute-03",
        "compute-04",
        "compute-04",
    ]
    first = records[0]
    assert first["kind"] == "log.match" and first["source"] == "journald"
    assert first["payload"] == {"pattern": "slurmctld.node_not_responding", "unit": "slurmctld"}
    assert first["ts"] == pytest.approx(1797981904.001323)
    assert first["raw"] == "slurmctld: error: Nodes compute-[01-04] not responding"
    assert all(check_record(record) == [] for record in records)
    assert collector.save()["cursor"] == json.loads(DAY1_JOURNAL[-1])["__CURSOR"]
    assert collector.poll(1797990005.0) == []


def test_a_first_start_reads_only_what_comes_after_it():
    journal = Journal(DAY1_JOURNAL)
    collector = JournalCollector(
        "slurmctld", run=journal, journalctl="journalctl", cell="slurm-lab", commit="x1y2"
    )
    assert collector.poll(1797990000.0) == []
    assert journal.calls[0][-2:] == ["--since", "@1797990000"]


def test_an_entry_from_another_unit_is_not_matched():
    entry = json.loads(DAY1_JOURNAL[0])
    entry.update(
        _SYSTEMD_UNIT="user@1000.service", MESSAGE="slurmctld: error: Nodes compute-01 not responding"
    )
    forged = json.dumps(entry)
    journal = Journal([DAY1_JOURNAL[0], forged])
    collector = JournalCollector(
        "slurmctld", run=journal, journalctl="journalctl", cell="slurm-lab", commit="x1y2"
    )
    collector.restore({"cursor": json.loads(DAY1_JOURNAL[0])["__CURSOR"]})
    assert collector.poll(1797990000.0) == []


def test_a_cursor_the_journal_no_longer_has_is_a_gap_that_names_the_skipped_window():
    journal = Journal(DAY1_JOURNAL)
    journal.fail = CommandError(
        "/usr/bin/journalctl -u slurmctld --after-cursor=s=gone: exit 1: "
        "Failed to seek to cursor: Invalid argument",
        1,
        "Failed to seek to cursor: Invalid argument\n",
    )
    collector = JournalCollector(
        "slurmctld", run=journal, journalctl="journalctl", cell="slurm-lab", commit="x1y2"
    )
    collector.restore({"cursor": "s=gone"})
    with pytest.raises(AdapterError, match="skipped"):
        collector.poll(1797990000.0)
    assert collector.save() == {"cursor": None, "since": 1797990000}


@pytest.mark.parametrize(
    "failure",
    [
        AdapterError("/usr/bin/journalctl -u slurmctld -o json --after-cursor=s=abc: timed out after 120 s"),
        CommandError(
            "/usr/bin/journalctl --after-cursor=s=abc: exit 1: busy", 1, "Failed to open journal: busy"
        ),
    ],
    ids=["timeout", "other-exit"],
)
def test_any_other_journal_failure_keeps_the_cursor(failure):
    journal = Journal(DAY1_JOURNAL)
    journal.fail = failure
    collector = JournalCollector(
        "slurmctld", run=journal, journalctl="journalctl", cell="slurm-lab", commit="x1y2"
    )
    collector.restore({"cursor": "s=abc"})
    with pytest.raises(AdapterError):
        collector.poll(1797990000.0)
    assert collector.save()["cursor"] == "s=abc"


def test_an_entry_that_cannot_be_read_leaves_the_cursor_where_it_was():
    lines = [*DAY1_JOURNAL[:5], "not json", *DAY1_JOURNAL[5:]]
    journal = Journal(lines)
    first_cursor = json.loads(DAY1_JOURNAL[0])["__CURSOR"]
    collector = JournalCollector(
        "slurmctld", run=journal, journalctl="journalctl", cell="slurm-lab", commit="x1y2"
    )
    collector.restore({"cursor": first_cursor})
    with pytest.raises(AdapterError, match="not JSON"):
        collector.poll(1797990000.0)
    assert collector.save()["cursor"] == first_cursor


def test_a_hostlist_that_cannot_be_read_is_a_gap_not_a_cell_wide_match():
    entry = next(
        json.loads(line) for line in DAY1_JOURNAL[1:] if '"_SYSTEMD_UNIT":"slurmctld.service"' in line
    )
    entry["MESSAGE"] = "slurmctld: error: Nodes compute-[01- not responding"
    journal = Journal([DAY1_JOURNAL[0], json.dumps(entry)])
    collector = JournalCollector(
        "slurmctld", run=journal, journalctl="journalctl", cell="slurm-lab", commit="x1y2"
    )
    collector.restore({"cursor": json.loads(DAY1_JOURNAL[0])["__CURSOR"]})
    (gap,) = collector.poll(1797990000.0)
    assert gap["kind"] == "collector.gap"
    assert "hostlist" in gap["payload"]["error"]
    assert check_record(gap) == []


def test_a_health_log_that_is_a_symlink_is_not_followed(tmp_path):
    write_logs(tmp_path, {"compute-01": PASSING[:1]})
    collector = health(tmp_path)
    collector.poll(1798060000.0)
    secret = tmp_path / "secret"
    secret.write_text("orbit_" + "s" * 40 + "\n")
    log = tmp_path / "compute-02" / "slurm-healthcheck.log"
    log.parent.mkdir()
    log.symlink_to(secret)
    (gap,) = collector.poll(1798060005.0)
    assert gap["kind"] == "collector.gap"
    assert "orbit_" not in json.dumps(gap)


def test_a_health_log_owned_by_someone_else_is_refused(tmp_path):
    write_logs(tmp_path, {"compute-01": PASSING[:1]})
    collector = HealthLogCollector(
        (str(tmp_path / "*" / "slurm-healthcheck.log"),),
        cell="slurm-lab",
        commit="x1y2",
        owners={os.getuid() + 1},
    )
    collector.poll(1798060000.0)
    write_logs(tmp_path, {"compute-01": PASSING[1:2]})
    (gap,) = collector.poll(1798060005.0)
    assert gap["kind"] == "collector.gap"
    assert "owned by" in gap["payload"]["error"]


def test_a_flood_of_bad_lines_is_one_gap_with_a_count_and_a_short_sample(tmp_path):
    write_logs(tmp_path, {"compute-01": PASSING[:1]})
    collector = health(tmp_path)
    collector.poll(1798060000.0)
    write_logs(tmp_path, {"compute-01": ["garbage " + "g" * 600] + ["garbage " + "g" * 160] * 4999})
    (gap,) = collector.poll(1798060005.0)
    assert "5000 line(s) refused" in gap["payload"]["error"]
    assert len(gap["raw"]) <= 200


@pytest.mark.parametrize("ts", ["1" * 310, "-5", "true", "17979824480000"])
def test_a_health_line_with_a_time_out_of_range_is_refused_not_fatal(ts):
    line = DRAINS[0].replace('"ts": 1797982448', f'"ts": {ts}')
    with pytest.raises(ValueError, match="ts"):
        parse_health_line(line, "compute-02")


def test_a_long_check_detail_is_cut():
    line = DRAINS[0].replace("root disk at 93%, limit 90%", "x" * 5000)
    payload, _ = parse_health_line(line, "compute-02")
    assert max(len(check["detail"]) for check in payload["checks"]) <= 500


def test_a_health_line_timed_well_after_it_was_read_is_refused(tmp_path):
    write_logs(tmp_path, {"compute-01": PASSING[:1]})
    collector = health(tmp_path)
    collector.poll(1798050000.0)
    write_logs(tmp_path, {"compute-01": [PASSING[1].replace('"ts": 1798050289', '"ts": 1798090289')]})
    (gap,) = collector.poll(1798050300.0)
    assert gap["kind"] == "collector.gap"
    assert "after it was read" in gap["payload"]["error"]
