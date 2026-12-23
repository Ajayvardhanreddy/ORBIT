"""The agent's spool and shipper: when the server is down, batches wait on disk and are
replayed in order, and replay never creates a duplicate."""

from __future__ import annotations

import json

import pytest

from orbit.agent.client import Rejected, ServerUnavailable
from orbit.agent.shipper import Shipper
from orbit.agent.spool import Spool
from orbit.core import evidence


def record(n: int) -> dict:
    return evidence.make_record(
        cell="slurm-lab",
        source="probe",
        kind="probe.node",
        subject=("node", "compute-01"),
        payload={"n": n},
        collector="nodeprobe@3f2c1ab",
        observed_at=float(n),
    )


class FakeServer:
    """Stores records by id like the real one. Can be down, or refuse a batch."""

    def __init__(self) -> None:
        self.down = False
        self.refuse_with: str | None = None
        self.stored: dict[str, dict] = {}
        self.order: list[str] = []

    def post_evidence(self, cell: str, records: list[dict]) -> tuple[int, int]:
        if self.down:
            raise ServerUnavailable("connection refused")
        if self.refuse_with and any(r["payload"].get("n") == self.refuse_with for r in records):
            raise Rejected("422: kind")
        new = 0
        for item in records:
            if item["id"] not in self.stored:
                self.stored[item["id"]] = item
                self.order.append(item["id"])
                new += 1
        return new, len(records) - new


def test_batches_are_kept_in_the_order_they_were_written(tmp_path):
    spool = Spool(tmp_path)
    for n in range(3):
        assert spool.append([record(n)])
    names = [path.name for path in spool.pending()]
    assert names == sorted(names)
    assert [spool.read(path)[0]["payload"]["n"] for path in spool.pending()] == [0, 1, 2]


def test_a_new_spool_on_the_same_folder_continues_the_order(tmp_path):
    Spool(tmp_path).append([record(0)])
    again = Spool(tmp_path)
    again.append([record(1)])
    assert [again.read(path)[0]["payload"]["n"] for path in again.pending()] == [0, 1]


def test_a_half_written_file_is_never_read_as_a_batch(tmp_path):
    spool = Spool(tmp_path)
    (tmp_path / ".tmp-000000000001.jsonl").write_text('{"half": ')
    assert spool.pending() == []


def test_a_full_spool_refuses_new_batches_instead_of_filling_the_disk(tmp_path):
    spool = Spool(tmp_path, max_files=2)
    assert spool.append([record(0)]) and spool.append([record(1)])
    assert not spool.append([record(2)])
    assert len(spool.pending()) == 2


def test_a_big_batch_is_split_to_fit_the_server_limit(tmp_path):
    spool = Spool(tmp_path, batch_limit=2)
    spool.append([record(n) for n in range(5)])
    assert [len(spool.read(path)) for path in spool.pending()] == [2, 2, 1]


def shipper(tmp_path, server: FakeServer, **spool_options) -> Shipper:
    return Shipper(Spool(tmp_path / "spool", **spool_options), server, cell="slurm-lab", commit="3f2c1ab")


def test_with_the_server_up_a_batch_is_sent_and_nothing_stays_on_disk(tmp_path):
    server = FakeServer()
    ship = shipper(tmp_path, server)
    ship.ship([record(1), record(2)])
    assert len(server.stored) == 2
    assert ship.spool.pending() == []


def test_two_minutes_down_then_everything_arrives_in_order_with_no_duplicate(tmp_path):
    """The Day 2 acceptance check, without a cluster: 24 polls of 5 seconds while the
    server is down, then it returns."""
    server = FakeServer()
    ship = shipper(tmp_path, server)
    sent = []
    server.down = True
    for n in range(24):
        batch = [record(n)]
        sent += batch
        ship.ship(batch)
    assert server.stored == {}
    assert len(ship.spool.pending()) == 24
    server.down = False
    final = [record(99)]
    sent += final
    ship.ship(final)
    assert server.order == [item["id"] for item in sent]
    assert ship.spool.pending() == []


def test_a_crash_after_sending_but_before_the_ack_resends_without_a_duplicate(tmp_path, monkeypatch):
    server = FakeServer()
    ship = shipper(tmp_path, server)
    monkeypatch.setattr(Spool, "ack", lambda self, path: None)
    ship.ship([record(1)])
    monkeypatch.undo()
    ship.flush()
    assert len(server.stored) == 1
    assert ship.spool.pending() == []


def test_a_batch_the_server_refuses_is_set_aside_and_does_not_block_the_rest(tmp_path):
    server = FakeServer()
    server.refuse_with = 2
    ship = shipper(tmp_path, server)
    for n in (1, 2, 3):
        ship.ship([record(n)])
    assert sorted(item["payload"]["n"] for item in server.stored.values()) == [1, 3]
    (aside,) = (tmp_path / "spool" / "rejected").glob("*.jsonl")
    assert json.loads(aside.read_text().splitlines()[0])["payload"]["n"] == 2
    assert "422" in aside.with_suffix(".reason").read_text()


def test_records_dropped_by_a_full_spool_are_reported_as_a_gap(tmp_path):
    server = FakeServer()
    server.down = True
    ship = shipper(tmp_path, server, max_files=1)
    ship.ship([record(1)])
    ship.ship([record(2), record(3)])
    assert ship.dropped == 2
    server.down = False
    ship.flush()
    ship.ship([record(4)])
    gaps = [item for item in server.stored.values() if item["kind"] == "collector.gap"]
    (gap,) = gaps
    assert gap["subject"] == {"type": "cell", "id": "slurm-lab"}
    assert gap["payload"]["collector"] == "spool"
    assert "2 records" in gap["payload"]["error"]
    assert evidence.check_record(gap) == []
    assert ship.dropped == 0


@pytest.mark.parametrize("bad", ["not json", '{"a": 1}\n[1]'])
def test_a_corrupt_spool_file_is_set_aside(tmp_path, bad):
    server = FakeServer()
    ship = shipper(tmp_path, server)
    ship.spool.append([record(1)])
    corrupt = ship.spool.directory / "000000000000.jsonl"
    corrupt.write_text(bad)
    ship.flush()
    assert len(server.stored) == 1
    assert list((tmp_path / "spool" / "rejected").glob("000000000000.jsonl"))


def test_the_spool_also_has_a_limit_in_bytes(tmp_path):
    spool = Spool(tmp_path, max_bytes=2000)
    assert spool.append([record(1)])
    big = dict(record(2), raw="x" * 3000)
    assert not spool.append([big])
    assert len(spool.pending()) == 1


def test_set_aside_batches_are_pruned_oldest_first_so_a_refusing_server_cannot_fill_the_disk(tmp_path):
    spool = Spool(tmp_path, rejected_max_bytes=1500)
    for n in range(6):
        spool.append([dict(record(n), raw="y" * 400)])
    for path in spool.pending():
        spool.reject(path, "422: refused")
    aside = sorted((tmp_path / "rejected").glob("*.jsonl"))
    total = sum(path.stat().st_size for path in (tmp_path / "rejected").iterdir())
    assert total <= 1500
    assert aside, "the newest set-aside batches are kept"
    assert spool.read(aside[-1])[0]["payload"]["n"] == 5
    assert spool.pruned > 0
    assert not any(
        path.suffix == ".reason" and not path.with_suffix(".jsonl").exists()
        for path in (tmp_path / "rejected").iterdir()
    )
