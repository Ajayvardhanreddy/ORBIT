"""The config watcher, on the lab's slurm.conf as orbit read it."""

from __future__ import annotations

import hashlib
import json
import tempfile
from pathlib import Path

import pytest

from orbit.agent.collectors.confwatch import ConfigCollector, parse_slurm_conf
from orbit.core.evidence import check_record

# The lab's /etc/slurm/slurm.conf, read as orbit on 2026-12-23, was byte-identical to this file
# (cmp, scheduler-facts 1.4).
LAB_CONF = (Path(__file__).parent.parent / "farm" / "config" / "slurm.conf").read_text()


def test_the_lab_conf_reads_as_scoped_keys():
    keys = parse_slurm_conf(LAB_CONF)
    assert keys[("global", "ReturnToService")] == "2"
    assert keys[("global", "SlurmctldHost")] == "controller"
    assert keys[("NodeName=compute-[03-04]", "RealMemory")] == "800"
    assert keys[("PartitionName=eda", "Nodes")] == "compute-[01-02]"
    assert keys[("global", "HealthCheckNodeState")] == "ANY,CYCLE"
    assert not any("#" in value for value in keys.values())


@pytest.fixture
def tmp_path():
    """A short folder: the watched path becomes the subject id, which holds 128 characters,
    and pytest's own temporary folders on macOS are longer than that."""
    with tempfile.TemporaryDirectory(prefix="orbit-cw-", dir="/tmp") as folder:
        yield Path(folder)


def watcher(tmp_path: Path) -> tuple[ConfigCollector, Path]:
    conf = tmp_path / "etc" / "slurm.conf"
    conf.parent.mkdir()
    conf.write_text(LAB_CONF)
    return ConfigCollector((str(conf),), tmp_path / "state", cell="slurm-lab", commit="3f2c1ab"), conf


def test_the_first_look_is_a_baseline_revision_with_nothing_before(tmp_path):
    collector, conf = watcher(tmp_path)
    (record,) = collector.poll(1000.0)
    assert record["kind"] == "config.revision"
    assert record["source"] == "slurm.conf"
    assert record["subject"] == {"type": "config", "id": str(conf)}
    assert record["payload"]["sha256"] == hashlib.sha256(LAB_CONF.encode()).hexdigest()
    assert record["payload"]["previous_sha256"] is None
    assert record["payload"]["diff"] is None
    assert record["payload"]["changed_keys"] is None
    assert record["raw"] == LAB_CONF
    assert check_record(record) == []
    assert collector.poll(1010.0) == []


def test_a_real_memory_change_is_one_revision_with_its_diff_and_scoped_key(tmp_path):
    collector, conf = watcher(tmp_path)
    collector.poll(1000.0)
    changed = LAB_CONF.replace(
        "NodeName=compute-[03-04] CPUs=2 RealMemory=800", "NodeName=compute-[03-04] CPUs=2 RealMemory=4000"
    )
    conf.write_text(changed)
    (record,) = collector.poll(1010.0)
    payload = record["payload"]
    assert payload["previous_sha256"] == hashlib.sha256(LAB_CONF.encode()).hexdigest()
    assert payload["changed_keys"] == [
        {"scope": "NodeName=compute-[03-04]", "key": "RealMemory", "before": "800", "after": "4000"}
    ]
    assert "-NodeName=compute-[03-04] CPUs=2 RealMemory=800" in payload["diff"]
    assert "+NodeName=compute-[03-04] CPUs=2 RealMemory=4000" in payload["diff"]
    assert check_record(record) == []


def test_an_added_and_a_removed_key_have_null_on_the_missing_side(tmp_path):
    collector, conf = watcher(tmp_path)
    collector.poll(1000.0)
    conf.write_text(LAB_CONF.replace("SlurmdTimeout=30\n", "") + "MaxJobCount=5000\n")
    (record,) = collector.poll(1010.0)
    assert record["payload"]["changed_keys"] == [
        {"scope": "global", "key": "MaxJobCount", "before": None, "after": "5000"},
        {"scope": "global", "key": "SlurmdTimeout", "before": "30", "after": None},
    ]


def test_a_restart_compares_against_the_copy_it_kept(tmp_path):
    first, conf = watcher(tmp_path)
    first.poll(1000.0)
    conf.write_text(LAB_CONF.replace("ReturnToService=2", "ReturnToService=1"))
    second = ConfigCollector((str(conf),), tmp_path / "state", cell="slurm-lab", commit="3f2c1ab")
    second.restore(json.loads(json.dumps(first.save())))
    (record,) = second.poll(1010.0)
    assert record["payload"]["changed_keys"] == [
        {"scope": "global", "key": "ReturnToService", "before": "2", "after": "1"}
    ]


def test_only_the_current_copy_is_kept(tmp_path):
    collector, conf = watcher(tmp_path)
    collector.poll(1000.0)
    conf.write_text(LAB_CONF + "MaxJobCount=5000\n")
    collector.poll(1010.0)
    kept = list((tmp_path / "state" / "confwatch").iterdir())
    assert [path.name for path in kept] == [hashlib.sha256(conf.read_bytes()).hexdigest()]


def test_a_config_that_cannot_be_read_is_a_gap_naming_it(tmp_path):
    collector = ConfigCollector(
        (str(tmp_path / "missing.conf"),), tmp_path / "state", cell="slurm-lab", commit="x1y2"
    )
    (gap,) = collector.poll(1000.0)
    assert gap["kind"] == "collector.gap"
    assert "missing.conf" in gap["payload"]["error"]
    assert check_record(gap) == []


def test_a_hash_in_the_state_file_that_is_not_a_hash_is_ignored(tmp_path):
    collector, conf = watcher(tmp_path)
    secret = tmp_path / "secret"
    secret.write_text("orbit_" + "s" * 40)
    collector.restore({"hashes": {str(conf): str(secret)}})
    (record,) = collector.poll(1000.0)
    assert record["payload"]["previous_sha256"] is None
    assert "orbit_" not in json.dumps(record)
    assert secret.exists()


def test_a_kept_copy_that_does_not_match_its_name_is_not_used_as_before(tmp_path):
    collector, conf = watcher(tmp_path)
    collector.poll(1000.0)
    (copy,) = (tmp_path / "state" / "confwatch").iterdir()
    copy.write_text("")
    conf.write_text(LAB_CONF + "MaxJobCount=5000\n")
    (record,) = collector.poll(1010.0)
    assert record["payload"]["previous_sha256"] == copy.name
    assert record["payload"]["diff"] is None
    assert record["payload"]["changed_keys"] is None


def test_a_file_that_cannot_be_read_costs_no_other_file_its_revision(tmp_path):
    conf = tmp_path / "slurm.conf"
    conf.write_text(LAB_CONF)
    missing = tmp_path / "gres.conf"
    collector = ConfigCollector(
        (str(conf), str(missing)), tmp_path / "state", cell="slurm-lab", commit="x1y2"
    )
    collector.poll(1000.0)
    conf.write_text(LAB_CONF + "MaxJobCount=5000\n")
    revision, *rest = collector.poll(1010.0)
    assert revision["kind"] == "config.revision"
    assert rest == []
    third = ConfigCollector((str(conf), str(missing)), tmp_path / "other", cell="slurm-lab", commit="x1y2")
    kinds = [record["kind"] for record in third.poll(1000.0)]
    assert kinds == ["config.revision", "collector.gap"]
    assert [record["kind"] for record in third.poll(1010.0)] == []


def test_a_rewrite_that_changes_many_keys_is_cut_and_says_so(tmp_path):
    collector, conf = watcher(tmp_path)
    collector.poll(1000.0)
    conf.write_text(LAB_CONF + "".join(f"Key{number}=1\n" for number in range(800)))
    (record,) = collector.poll(1010.0)
    assert len(record["payload"]["changed_keys"]) == 500
    assert record["payload"]["truncated"] is True


def test_a_password_in_the_config_never_leaves_the_host(tmp_path):
    collector, conf = watcher(tmp_path)
    conf.write_text(LAB_CONF + "AccountingStoragePass=hunter2\n")
    (baseline,) = collector.poll(1000.0)
    assert "hunter2" not in json.dumps(baseline)
    conf.write_text(LAB_CONF + "AccountingStoragePass=correct-horse\n")
    (record,) = collector.poll(1010.0)
    text = json.dumps(record)
    assert "hunter2" not in text and "correct-horse" not in text
    assert record["payload"]["changed_keys"] == [
        {"scope": "global", "key": "AccountingStoragePass", "before": "REDACTED", "after": "REDACTED"}
    ]
