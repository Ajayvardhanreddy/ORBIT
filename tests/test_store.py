"""orbit.store: the append-only evidence store, on a temporary SQLite file."""

from __future__ import annotations

import json
import sqlite3

import pytest

from orbit.core import evidence
from orbit.store import Store, StoreError


def record(subject: str = "compute-01", ts: float = 100.0, kind: str = "node.in_service", **payload) -> dict:
    return evidence.make_record(
        cell="slurm-lab",
        source="slurm.scontrol",
        kind=kind,
        subject=("node", subject),
        payload=payload or {"native_state": "IDLE"},
        collector="recorder@3f2c1ab",
        observed_at=ts + 0.5,
        ts=ts,
        raw=f"NodeName={subject}",
    )


@pytest.fixture
def store(tmp_path):
    with Store(tmp_path / "evidence.db", clock=lambda: 1000.0) as opened:
        yield opened


def test_a_new_batch_is_stored_and_counted(store):
    batch = [record(ts=1), record(ts=2)]
    assert store.add_evidence(batch) == (2, 0)
    assert store.get(batch[0]["id"]) == batch[0]


def test_a_record_sent_twice_is_stored_once(store):
    first = record()
    assert store.add_evidence([first]) == (1, 0)
    assert store.add_evidence([first, record()]) == (1, 1)
    assert store.count() == 2


def test_a_duplicate_id_never_replaces_the_first_copy(store):
    first = record()
    changed = dict(first, payload={"native_state": "DOWN"})
    store.add_evidence([first])
    assert store.add_evidence([changed]) == (0, 1)
    assert store.get(first["id"])["payload"] == {"native_state": "IDLE"}


def test_an_invalid_record_stops_the_whole_batch(store):
    good = record()
    bad = dict(record(), kind="node.broken")
    with pytest.raises(StoreError, match="kind"):
        store.add_evidence([good, bad])
    assert store.count() == 0


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE evidence SET kind = 'node.out_of_service'",
        "UPDATE evidence SET record = '{}' WHERE id = ?",
        "DELETE FROM evidence",
        "DELETE FROM evidence WHERE id = ?",
    ],
)
def test_update_and_delete_on_the_evidence_table_fail(tmp_path, statement):
    """The acceptance check: evidence is append-only, enforced in the database itself."""
    path = tmp_path / "evidence.db"
    stored = record()
    with Store(path) as opened:
        opened.add_evidence([stored])
    connection = sqlite3.connect(path)
    try:
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            connection.execute(statement, (stored["id"],) if "?" in statement else ())
    finally:
        connection.close()
    with Store(path) as reopened:
        assert reopened.get(stored["id"]) == stored


def test_the_triggers_survive_reopening(tmp_path):
    path = tmp_path / "evidence.db"
    Store(path).close()
    Store(path).close()
    names = {
        row[0]
        for row in sqlite3.connect(path).execute("SELECT name FROM sqlite_master WHERE type = 'trigger'")
    }
    assert {"evidence_no_update", "evidence_no_delete"} <= names


def test_an_unknown_id_gives_none(store):
    assert store.get("ev-01M7Z7A5YCRCX73RRAZVPTJAX8") is None


def test_the_timeline_is_one_subject_in_time_order(store):
    late, early, other = record(ts=30), record(ts=10), record(subject="compute-02", ts=20)
    store.add_evidence([late, other, early])
    ids = [item["id"] for item in store.timeline("slurm-lab", ("node", "compute-01"))]
    assert ids == [early["id"], late["id"]]


def test_records_with_the_same_time_keep_the_order_they_were_made_in(store):
    first, second = record(ts=10), record(ts=10)
    store.add_evidence([second, first])
    assert [item["id"] for item in store.timeline("slurm-lab", ("node", "compute-01"))] == [
        first["id"],
        second["id"],
    ]


def test_the_timeline_filters_by_window_and_kind(store):
    inside = record(ts=20)
    health = record(ts=20, kind="health.check_run", ok=True, checks=[{"name": "forced_failure", "ok": True}])
    store.add_evidence([record(ts=5), inside, health, record(ts=50)])
    window = store.timeline("slurm-lab", ("node", "compute-01"), since=10, until=40)
    assert [item["id"] for item in window] == sorted([inside["id"], health["id"]])
    only = store.timeline("slurm-lab", ("node", "compute-01"), kinds=["health.check_run"])
    assert [item["id"] for item in only] == [health["id"]]


def test_the_timeline_keeps_cells_apart(store):
    mine = record()
    theirs = dict(record(), cell="lsf-lab")
    store.add_evidence([mine, theirs])
    assert [item["id"] for item in store.timeline("slurm-lab", ("node", "compute-01"))] == [mine["id"]]


def test_export_then_replay_into_an_empty_store_gives_the_same_export(store, tmp_path):
    store.add_evidence([record(ts=3), record(subject="compute-02", ts=1), record(ts=2)])
    exported = list(store.export("slurm-lab"))
    assert all(line == json.dumps(json.loads(line), sort_keys=True, ensure_ascii=False) for line in exported)
    with Store(tmp_path / "replay.db") as empty:
        assert empty.replay(exported) == (3, 0)
        assert list(empty.export("slurm-lab")) == exported
        assert empty.replay(exported) == (0, 3)


def test_export_honours_the_window(store):
    store.add_evidence([record(ts=1), record(ts=2), record(ts=3)])
    assert [json.loads(line)["ts"] for line in store.export("slurm-lab", since=2, until=2)] == [2]


def test_a_heartbeat_is_kept_per_cell_and_role(store):
    store.record_heartbeat("slurm-lab", "agent", {"version": "0.1.0", "collectors": {"recorder": "ok"}})
    store.record_heartbeat("slurm-lab", "agent", {"version": "0.1.1", "collectors": {}})
    cells = store.cells()
    assert cells == [
        {
            "cell": "slurm-lab",
            "heartbeats": {"agent": {"received_at": 1000.0, "body": {"version": "0.1.1", "collectors": {}}}},
            "newest_evidence_observed_at": None,
            "evidence_count": 0,
        }
    ]


def test_cells_report_their_newest_evidence(store):
    store.add_evidence([record(ts=10), record(ts=30)])
    (cell,) = store.cells()
    assert cell["cell"] == "slurm-lab"
    assert cell["newest_evidence_observed_at"] == 30.5
    assert cell["evidence_count"] == 2
    assert cell["heartbeats"] == {}
