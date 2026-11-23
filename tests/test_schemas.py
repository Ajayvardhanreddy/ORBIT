"""The schemas, the samples and the JSON shown in the docs must agree with each other."""

import copy
import json
import re
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from orbit.core import canonical

ROOT = Path(__file__).parent.parent
SCHEMAS = {
    path.name.removesuffix(".schema.json"): json.loads(path.read_text(encoding="utf-8"))
    for path in sorted((ROOT / "schemas").glob("*.schema.json"))
}
EXAMPLES = sorted(path for path in (ROOT / "examples").glob("*.json") if path.name.split(".")[0] in SCHEMAS)
JSON_BLOCK = re.compile(r"^```json\n(.*?)^```", re.DOTALL | re.MULTILINE)


def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def validator(name: str) -> Draft202012Validator:
    return Draft202012Validator(SCHEMAS[name], format_checker=Draft202012Validator.FORMAT_CHECKER)


def test_there_is_a_schema_for_every_document_type():
    assert set(SCHEMAS) == {"evidence", "verdict", "plan", "approval", "truth", "run"}


@pytest.mark.parametrize("name", sorted(SCHEMAS))
def test_each_schema_is_a_valid_schema(name):
    Draft202012Validator.check_schema(SCHEMAS[name])
    assert SCHEMAS[name]["$id"] == f"urn:orbit:schema:{name}:1"
    assert SCHEMAS[name]["additionalProperties"] is False


def test_every_schema_has_at_least_one_sample():
    assert {path.name.split(".")[0] for path in EXAMPLES} == set(SCHEMAS)


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda path: path.name)
def test_each_sample_matches_its_schema(path):
    errors = sorted(validator(path.name.split(".")[0]).iter_errors(load(path)), key=str)
    assert not errors, "\n".join(f"{list(error.absolute_path)}: {error.message}" for error in errors)


def test_the_approval_sample_names_the_real_hash_of_the_plan_sample():
    plan = load(ROOT / "examples" / "plan.f1v1.json")
    approval = load(ROOT / "examples" / "approval.f1v1.json")
    assert approval["plan"] == plan["id"]
    assert approval["plan_sha256"] == canonical.sha256_hex(plan)
    assert approval["nodes"] == sorted(plan["action"]["nodes"])
    assert approval["action"] == plan["action"]["name"]
    assert 0 < approval["expires_at"] - approval["issued_at"] <= 900


def test_hashed_and_signed_samples_have_a_canonical_form():
    for name in ("plan.f1v1.json", "approval.f1v1.json"):
        data = canonical.dumps(load(ROOT / "examples" / name))
        assert canonical.loads(data) == load(ROOT / "examples" / name)


def test_every_evidence_id_cited_by_the_samples_is_well_formed():
    pattern = re.compile(r"ev-[0-9A-Za-z]+")
    for path in EXAMPLES:
        for found in pattern.findall(path.read_text(encoding="utf-8")):
            assert re.fullmatch(r"ev-[0-7][0-9A-HJKMNP-TV-Z]{25}", found), f"{path.name}: {found}"


# What must be refused. Each entry changes one thing in a valid sample.
BROKEN = [
    ("evidence.node-out-of-service.json", lambda doc: doc.update(id="ev-123"), "a malformed id"),
    (
        "evidence.node-out-of-service.json",
        lambda doc: doc["payload"].update(mode="drained"),
        "a scheduler word used as a mode",
    ),
    ("evidence.node-out-of-service.json", lambda doc: doc.update(kind="node.drained"), "an unknown kind"),
    (
        "evidence.health-check-run.json",
        lambda doc: doc["payload"].update(checks=[]),
        "a health check run with no checks",
    ),
    ("verdict.f1v1.json", lambda doc: doc["claims"][0].update(evidence=[]), "a claim that cites nothing"),
    (
        "verdict.f1v1.json",
        lambda doc: doc.update(sub_domain="ambiguous"),
        "an abstention that still names a cause",
    ),
    (
        "verdict.f1v1.json",
        lambda doc: doc.update(next_step={"kind": "playbook"}),
        "a playbook step with no playbook name",
    ),
    ("verdict.f1v1.json", lambda doc: doc.update(action="scontrol update"), "an extra field"),
    (
        "plan.f1v1.json",
        lambda doc: doc["action"].update(name="slurm-reboot"),
        "an action that does not exist",
    ),
    (
        "plan.f1v1.json",
        lambda doc: doc["expected_state"][0].update(note="maintenance"),
        "a node that a person drained",
    ),
    (
        "plan.f1v1.json",
        lambda doc: doc["preconditions"][0].update(ok=False),
        "a plan with a failed precondition",
    ),
    (
        "plan.f1v1.json",
        lambda doc: doc["action"].update(nodes=["compute-01; rm -rf /"]),
        "a node name with shell characters",
    ),
    ("approval.f1v1.json", lambda doc: doc.update(note="please"), "an eleventh field"),
    ("approval.f1v1.json", lambda doc: doc.update(nonce="short"), "a short nonce"),
    ("approval.f1v1.json", lambda doc: doc.update(expires_at=1.5), "a float in a signed document"),
    ("approval.f1v1.json", lambda doc: doc.update(approver="aj,sam"), "two names in one approver"),
    (
        "truth.f1v1.json",
        lambda doc: doc.update(accept_instead=[{"sub_domain": "unattributed"}]),
        "a decidable case that accepts an abstention",
    ),
    ("run.f1v1.json", lambda doc: doc.update(evidence_precision=1.2), "a precision above 1"),
    (
        "truth.f1v1.json",
        lambda doc: doc["role_pools"].update(target_node=["compute-01; reboot"]),
        "a node pool with a malformed node name",
    ),
    ("truth.f1v1.json", lambda doc: doc["role_pools"].update(target_node=[]), "an empty node pool"),
    ("run.f1v1.json", lambda doc: doc.update(order=0), "a run with no position in its session"),
    ("run.f1v1.json", lambda doc: doc.update(applied=None, verified=True), "a verification with no action"),
    (
        "run.f1v1.json",
        lambda doc: doc.update(applied=False, verified=False),
        "a verification of a plan never applied",
    ),
    ("run.f1v1.json", lambda doc: doc["bindings"].update(target_node=None), "a binding with no value"),
]


@pytest.mark.parametrize("name, change, why", BROKEN, ids=[why for _, _, why in BROKEN])
def test_schemas_refuse(name, change, why):
    doc = copy.deepcopy(load(ROOT / "examples" / name))
    change(doc)
    assert list(validator(name.split(".")[0]).iter_errors(doc)), f"the schema accepted {why}"


TRUTH_FILES = sorted(
    [*(ROOT / "examples").glob("truth.*.json"), *(ROOT / "lab" / "faults").glob("*/truth.json")]
)


@pytest.mark.parametrize("path", TRUTH_FILES, ids=lambda path: str(path.relative_to(ROOT)))
def test_a_pooled_role_is_bound_only_at_run_time(path):
    """A role chosen from a pool must be null in roles, or the runner could not rotate it."""
    truth = load(path)
    for role in truth.get("role_pools", {}):
        assert role in truth["roles"], f"{role} has a pool but is not a role"
        assert truth["roles"][role] is None, f"{role} has a pool, so its fixed value must be null"


@pytest.mark.parametrize("path", TRUTH_FILES, ids=lambda path: str(path.relative_to(ROOT)))
def test_a_health_check_case_names_the_check_it_fails(path):
    """Preflight needs the check to keep two episodes of it on one node out of one flap window."""
    truth = load(path)
    if truth["family"] == "F1":
        assert truth.get("target_check"), "an F1 case must name its target_check"


def doc_blocks():
    text = (ROOT / "docs" / "DATA_CONTRACTS.md").read_text(encoding="utf-8")
    for index, match in enumerate(JSON_BLOCK.finditer(text), start=1):
        try:
            value = json.loads(match.group(1))
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict) and str(value.get("schema", "")).startswith("orbit."):
            yield pytest.param(value, id=f"block {index}: {value['schema']}")


@pytest.mark.parametrize("value", list(doc_blocks()))
def test_json_shown_in_the_contracts_doc_matches_the_schemas(value):
    name = value["schema"].removeprefix("orbit.").split("/")[0]
    errors = sorted(validator(name).iter_errors(value), key=str)
    assert not errors, "\n".join(f"{list(error.absolute_path)}: {error.message}" for error in errors)


def test_the_contracts_doc_shows_all_four_core_documents():
    shown = {param.values[0]["schema"] for param in doc_blocks()}
    assert shown == {"orbit.evidence/1", "orbit.verdict/1", "orbit.plan/1", "orbit.approval/1"}


def test_the_approval_shown_in_the_doc_approves_the_plan_shown_in_the_doc():
    blocks = {param.values[0]["schema"]: param.values[0] for param in doc_blocks()}
    assert blocks["orbit.approval/1"]["plan_sha256"] == canonical.sha256_hex(blocks["orbit.plan/1"])
