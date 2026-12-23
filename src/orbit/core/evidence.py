"""Evidence records: build one, and check one, with the standard library only.

An evidence record is one observed fact (docs/DATA_CONTRACTS.md, section 2). The agent
builds records with ``make_record``. The server checks every record it receives with
``check_record`` before storing it. Neither side can use jsonschema, so this module carries
the rules of ``schemas/evidence.schema.json`` by hand, and ``tests/test_evidence.py`` holds
the two to each other.

This module never stores, sends or prints a record.
"""

from __future__ import annotations

import math
import re
import time
from typing import Any

from orbit.core.ids import is_sortable_id, new_id

SCHEMA_NAME = "orbit.evidence/1"
RAW_LIMIT = 8192
SOURCES = (
    "slurm.scontrol", "slurm.squeue", "slurm.sacct", "slurm.sacctmgr", "slurm.conf",
    "lsf.bhosts", "lsf.bjobs", "lsf.badmin",
    "syslog", "journald", "probe", "orbit.agent", "orbit.exec", "orbit.server",
)  # fmt: skip
KINDS = (
    "node.out_of_service", "node.in_service",
    "job.seen", "job.state_change", "job.ended",
    "partition.changed",
    "health.check_run", "log.match", "config.revision", "accounting.node_event",
    "probe.node", "probe.health_check", "collector.gap",
    "exec.observed", "exec.action", "exec.refusal",
    "verify.check", "model.call",
)  # fmt: skip
SUBJECT_TYPES = ("node", "job", "partition", "config", "cell", "investigation", "plan")
REASON_CODES = (
    "no_approval", "not_canonical", "signature_invalid", "approval_expired", "plan_expired",
    "plan_hash_mismatch", "cell_mismatch", "nonce_reused", "unknown_action", "bad_node_name",
    "node_not_in_plan", "node_not_hc_drained", "state_changed", "scope_too_large", "not_acknowledged",
    "rollback_too_late", "no_forward_action",
)  # fmt: skip
FIELDS = (
    "schema",
    "id",
    "cell",
    "ts",
    "observed_at",
    "source",
    "kind",
    "subject",
    "payload",
    "raw",
    "collector",
)
REQUIRED = tuple(field for field in FIELDS if field != "raw")

_CELL = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
_COLLECTOR = re.compile(r"^[a-z_]+@[0-9a-z]{4,40}$")
_CHECK_NAME = re.compile(r"^[a-z][a-z0-9_]{0,47}$")


def make_record(
    *,
    cell: str,
    source: str,
    kind: str,
    subject: tuple[str, str],
    payload: dict[str, Any],
    collector: str,
    observed_at: float | None = None,
    ts: float | None = None,
    raw: str | None = None,
) -> dict[str, Any]:
    """Build a record with a new id. With no ``ts``, the time it was observed is used and
    ``payload.ts_source`` says ``"observed"``. ``raw`` is cut at 8192 characters."""
    seen = time.time() if observed_at is None else observed_at
    body = dict(payload)
    if ts is None:
        ts = seen
        body["ts_source"] = "observed"
    record: dict[str, Any] = {
        "schema": SCHEMA_NAME,
        "id": new_id("ev"),
        "cell": cell,
        "ts": ts,
        "observed_at": seen,
        "source": source,
        "kind": kind,
        "subject": {"type": subject[0], "id": subject[1]},
        "payload": body,
        "collector": collector,
    }
    if raw is not None:
        record["raw"] = raw[:RAW_LIMIT]
    return record


def _is_time(value: object) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value >= 0
    )


def _is_count(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _check_subject(subject: object) -> list[str]:
    if not isinstance(subject, dict):
        return ["subject: not an object"]
    problems = [f"subject: unknown field {name!r}" for name in sorted(set(subject) - {"type", "id"})]
    if subject.get("type") not in SUBJECT_TYPES:
        problems.append(f"subject: type must be one of {', '.join(SUBJECT_TYPES)}")
    subject_id = subject.get("id")
    if not isinstance(subject_id, str) or not 1 <= len(subject_id) <= 128:
        problems.append("subject: id must be 1 to 128 characters")
    return problems


def _check_out_of_service(payload: dict[str, Any]) -> list[str]:
    problems = [
        f"payload: {name} is required"
        for name in ("mode", "busy", "note", "native_state")
        if name not in payload
    ]
    if "mode" in payload and payload["mode"] not in ("closed", "lost", "rejected"):
        problems.append("payload: mode must be closed, lost or rejected")
    if "busy" in payload and not isinstance(payload["busy"], bool):
        problems.append("payload: busy must be true or false")
    for name in ("note", "set_by"):
        if name in payload and payload[name] is not None and not isinstance(payload[name], str):
            problems.append(f"payload: {name} must be text or null")
    if "native_state" in payload and not (
        isinstance(payload["native_state"], str) and payload["native_state"]
    ):
        problems.append("payload: native_state must be non-empty text")
    if "since" in payload and payload["since"] is not None and not _is_count(payload["since"]):
        problems.append("payload: since must be whole epoch seconds or null")
    lock_ids = payload.get("lock_ids", [])
    if not isinstance(lock_ids, list) or not all(isinstance(item, str) for item in lock_ids):
        problems.append("payload: lock_ids must be a list of text")
    if "before" in payload and payload["before"] is not None and not isinstance(payload["before"], dict):
        problems.append("payload: before must be an object or null")
    return problems


def _check_health(payload: dict[str, Any]) -> list[str]:
    problems = [f"payload: {name} is required" for name in ("ok", "checks") if name not in payload]
    if "ok" in payload and not isinstance(payload["ok"], bool):
        problems.append("payload: ok must be true or false")
    checks = payload.get("checks", [{}])
    if not isinstance(checks, list) or not checks:
        problems.append("payload: checks must be a non-empty list")
        checks = []
    for number, check in enumerate(checks):
        where = f"payload: checks[{number}]"
        if not isinstance(check, dict):
            problems.append(f"{where} is not an object")
            continue
        problems += [
            f"{where}: unknown field {name!r}" for name in sorted(set(check) - {"name", "ok", "detail"})
        ]
        if not (isinstance(check.get("name"), str) and _CHECK_NAME.match(check["name"])):
            problems.append(f"{where}: name must be lower-case letters, digits and underscores")
        if not isinstance(check.get("ok"), bool):
            problems.append(f"{where}: ok must be true or false")
        if "detail" in check and not isinstance(check["detail"], str):
            problems.append(f"{where}: detail must be text")
    if "action" in payload and payload["action"] not in ("none", "drain"):
        problems.append("payload: action must be none or drain")
    if "duration_ms" in payload and not _is_count(payload["duration_ms"]):
        problems.append("payload: duration_ms must be a whole number")
    if "on_demand" in payload and not isinstance(payload["on_demand"], bool):
        problems.append("payload: on_demand must be true or false")
    return problems


def _check_refusal(payload: dict[str, Any]) -> list[str]:
    problems = [
        f"payload: {name} is required" for name in ("reason_code", "checked_by") if name not in payload
    ]
    if "reason_code" in payload and payload["reason_code"] not in REASON_CODES:
        problems.append("payload: reason_code is not a known reason code")
    if "checked_by" in payload and payload["checked_by"] not in ("exec", "wrapper"):
        problems.append("payload: checked_by must be exec or wrapper")
    if "detail" in payload and not isinstance(payload["detail"], str):
        problems.append("payload: detail must be text")
    return problems


def check_record(record: object) -> list[str]:
    """Every way ``record`` breaks the evidence contract, as short sentences that name the
    field. An empty list means the record is valid. The record is not changed."""
    if not isinstance(record, dict):
        return ["record: not an object"]
    problems = [f"{name}: unknown field" for name in sorted(set(record) - set(FIELDS))]
    problems += [f"{name}: is required" for name in REQUIRED if name not in record]
    if "schema" in record and record["schema"] != SCHEMA_NAME:
        problems.append(f"schema: must be {SCHEMA_NAME}")
    if "id" in record and not is_sortable_id(record["id"], "ev"):
        problems.append("id: must be ev- and a 26 character ULID")
    if "cell" in record and not (isinstance(record["cell"], str) and _CELL.match(record["cell"])):
        problems.append("cell: 1 to 32 characters of a-z, 0-9 and -")
    for name in ("ts", "observed_at"):
        if name in record and not _is_time(record[name]):
            problems.append(f"{name}: must be epoch seconds, zero or more")
    if "source" in record and record["source"] not in SOURCES:
        problems.append("source: not a known source")
    if "kind" in record and record["kind"] not in KINDS:
        problems.append("kind: not a known kind")
    if "subject" in record:
        problems += _check_subject(record["subject"])
    if "raw" in record and not (isinstance(record["raw"], str) and len(record["raw"]) <= RAW_LIMIT):
        problems.append(f"raw: must be text of at most {RAW_LIMIT} characters")
    if "collector" in record and not (
        isinstance(record["collector"], str) and _COLLECTOR.match(record["collector"])
    ):
        problems.append("collector: must be name@commit")
    payload = record.get("payload")
    if "payload" in record and not isinstance(payload, dict):
        problems.append("payload: not an object")
        return problems
    kind = record.get("kind")
    subject_type = record["subject"].get("type") if isinstance(record.get("subject"), dict) else None
    if kind in ("node.out_of_service", "health.check_run", "probe.health_check") and subject_type != "node":
        problems.append("subject: type must be node for this kind")
    if isinstance(payload, dict):
        if kind == "node.out_of_service":
            problems += _check_out_of_service(payload)
        elif kind in ("health.check_run", "probe.health_check"):
            problems += _check_health(payload)
        elif kind == "exec.refusal":
            problems += _check_refusal(payload)
    return problems
