"""orbit.core.evidence: building and checking evidence records with the standard library.

The agent builds records with it and the server checks them on ingest. Neither can use
jsonschema, so these tests hold the stdlib checker to the schema in schemas/.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from orbit.core import evidence, ids

ROOT = Path(__file__).parent.parent
SCHEMA = json.loads((ROOT / "schemas" / "evidence.schema.json").read_text(encoding="utf-8"))
SAMPLES = sorted((ROOT / "examples").glob("evidence.*.json"))


def schema_errors(record: dict) -> list[str]:
    return [error.message for error in Draft202012Validator(SCHEMA).iter_errors(record)]


def a_record(**changes: object) -> dict:
    record = evidence.make_record(
        cell="slurm-lab",
        source="slurm.scontrol",
        kind="node.in_service",
        subject=("node", "compute-01"),
        payload={"native_state": "IDLE", "before": {"native_state": "IDLE+DRAIN"}},
        collector="recorder@3f2c1ab",
        observed_at=1797981997.5,
        ts=1797981997.0,
        raw="NodeName=compute-01 State=IDLE",
    )
    record.update(changes)
    return record


def test_the_lists_match_the_schema():
    properties = SCHEMA["properties"]
    assert list(evidence.SOURCES) == properties["source"]["enum"]
    assert list(evidence.KINDS) == properties["kind"]["enum"]
    assert list(evidence.SUBJECT_TYPES) == SCHEMA["$defs"]["subject"]["properties"]["type"]["enum"]
    assert properties["raw"]["maxLength"] == evidence.RAW_LIMIT
    assert properties["schema"]["const"] == evidence.SCHEMA_NAME
    assert list(evidence.REASON_CODES) == SCHEMA["$defs"]["reason_code"]["enum"]
    assert set(evidence.FIELDS) == set(properties)
    assert set(evidence.REQUIRED) == set(SCHEMA["required"])


@pytest.mark.parametrize("path", SAMPLES, ids=lambda path: path.name)
def test_every_sample_record_passes(path):
    assert evidence.check_record(json.loads(path.read_text(encoding="utf-8"))) == []


def test_a_made_record_passes_both_checks():
    record = a_record()
    assert evidence.check_record(record) == []
    assert schema_errors(record) == []
    assert ids.is_sortable_id(record["id"], "ev")


def test_a_made_record_with_no_scheduler_time_says_so():
    record = evidence.make_record(
        cell="slurm-lab",
        source="probe",
        kind="probe.node",
        subject=("node", "compute-04"),
        payload={"reachable": True},
        collector="nodeprobe@3f2c1ab",
        observed_at=100.25,
    )
    assert record["ts"] == 100.25
    assert record["payload"]["ts_source"] == "observed"


def test_raw_text_is_cut_at_the_limit():
    record = a_record()
    long = evidence.make_record(
        cell="slurm-lab",
        source="syslog",
        kind="log.match",
        subject=("cell", "slurm-lab"),
        payload={"pattern": "x", "unit": "slurmctld"},
        collector="journal@3f2c1ab",
        observed_at=1.0,
        raw="é" * 9000,
    )
    assert len(long["raw"]) == evidence.RAW_LIMIT
    assert evidence.check_record(record) == []


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        ({"schema": "orbit.evidence/2"}, "schema"),
        ({"id": "ev-not-a-ulid"}, "id"),
        ({"id": "pl-01M7Z7A5YCRCX73RRAZVPTJAX8"}, "id"),
        ({"cell": "Slurm Lab"}, "cell"),
        ({"ts": -1}, "ts"),
        ({"ts": True}, "ts"),
        ({"observed_at": "now"}, "observed_at"),
        ({"source": "slurm.rest"}, "source"),
        ({"kind": "node.broken"}, "kind"),
        ({"subject": {"type": "host", "id": "compute-01"}}, "subject"),
        ({"subject": {"type": "node", "id": ""}}, "subject"),
        ({"subject": {"type": "node", "id": "compute-01", "extra": 1}}, "subject"),
        ({"payload": []}, "payload"),
        ({"raw": "x" * 8193}, "raw"),
        ({"collector": "Recorder@3f2c1ab"}, "collector"),
        ({"surprise": 1}, "surprise"),
    ],
)
def test_a_bad_record_is_refused_with_the_field_named(change, problem):
    record = a_record(**change)
    problems = evidence.check_record(record)
    assert problems, change
    assert any(problem in text for text in problems), problems
    assert schema_errors(record), "the schema should refuse it too"


@pytest.mark.parametrize("field", ["id", "cell", "ts", "observed_at", "source", "kind", "subject", "payload"])
def test_a_missing_field_is_refused(field):
    record = a_record()
    del record[field]
    assert any(field in text for text in evidence.check_record(record))


def test_a_node_out_of_service_record_needs_its_payload_fields():
    record = a_record(kind="node.out_of_service", payload={"mode": "closed"})
    problems = evidence.check_record(record)
    assert any("busy" in text for text in problems)
    assert schema_errors(record)


def test_checking_does_not_change_the_record():
    record = a_record()
    before = copy.deepcopy(record)
    evidence.check_record(record)
    assert record == before


def test_a_record_that_is_not_an_object_is_refused():
    assert evidence.check_record(["not", "a", "record"]) == ["record: not an object"]
