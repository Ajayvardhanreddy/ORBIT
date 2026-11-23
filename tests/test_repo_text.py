"""House style and secret checks, and a few promises the docs make about the repository."""

import importlib.util
import json
import re
from pathlib import Path

ROOT = Path(__file__).parent.parent


def load_script(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_no_em_dashes_and_no_secrets_in_text_files():
    findings, read = load_script("check_text").check()
    assert read > 20, "the text check read almost nothing, so it proves nothing"
    assert not findings, "\n".join(findings)


def test_the_legacy_allowlist_only_names_files_from_the_copied_farm():
    allowed = load_script("check_text").allowlist()
    assert allowed, "the allowlist should list the copied farm files that had em dashes"
    for name in allowed:
        assert name.startswith("farm/"), f"{name}: only files copied from the original lab may be listed"
        assert (ROOT / name).is_file(), f"{name}: listed but missing"


def test_the_approval_sample_is_in_step_with_the_plan_sample():
    refresh = load_script("refresh_examples")
    on_disk = json.loads((ROOT / "examples" / "approval.f1v1.json").read_text(encoding="utf-8"))
    assert on_disk == refresh.expected_approval()


def test_claude_md_stays_short_enough_to_be_followed():
    path = ROOT / "CLAUDE.md"
    if path.exists():
        assert len(path.read_text(encoding="utf-8").splitlines()) < 200


def test_cause_codes_agree_between_the_schema_and_the_contracts_doc():
    schema = json.loads((ROOT / "schemas" / "verdict.schema.json").read_text(encoding="utf-8"))
    in_schema = {code for code in schema["properties"]["cause_code"]["enum"] if code}
    text = (ROOT / "docs" / "DATA_CONTRACTS.md").read_text(encoding="utf-8")
    table = text.split("### 3.3 Cause codes")[1].split("### 3.4")[0]
    in_doc = set(re.findall(r"^\| `([a-z_]+)` \|", table, flags=re.MULTILINE)) - {"cause_code"}
    assert in_doc == in_schema


def test_reason_codes_agree_between_the_schema_and_the_contracts_doc():
    schema = json.loads((ROOT / "schemas" / "evidence.schema.json").read_text(encoding="utf-8"))
    in_schema = set(schema["$defs"]["reason_code"]["enum"])
    text = (ROOT / "docs" / "DATA_CONTRACTS.md").read_text(encoding="utf-8")
    table = text.split("### 6.2 Reason codes for a refusal")[1].split("### 6.3")[0]
    in_doc = set(re.findall(r"^\| `([a-z_]+)` \|", table, flags=re.MULTILINE))
    assert in_doc == in_schema


def test_evidence_kinds_agree_between_the_schema_and_the_contracts_doc():
    schema = json.loads((ROOT / "schemas" / "evidence.schema.json").read_text(encoding="utf-8"))
    in_schema = set(schema["properties"]["kind"]["enum"])
    text = (ROOT / "docs" / "DATA_CONTRACTS.md").read_text(encoding="utf-8")
    table = text.split("### 2.2 Kinds")[1].split("### 2.3")[0]
    in_doc = set(re.findall(r"^\| `([a-z_]+\.[a-z_]+)` \|", table, flags=re.MULTILINE))
    assert in_doc == in_schema


def test_every_cause_code_in_the_rule_map_exists():
    schema = json.loads((ROOT / "schemas" / "verdict.schema.json").read_text(encoding="utf-8"))
    known = {code for code in schema["properties"]["cause_code"]["enum"] if code}
    text = (ROOT / "docs" / "ARCHITECTURE.md").read_text(encoding="utf-8")
    section = text.split("## 7. How the rules reach a verdict")[1].split("## 8.")[0]
    named = set(re.findall(r"<br/>([a-z]+(?:_[a-z]+)+)(?:<br/>|\")", section))
    sub_domains = set(schema["properties"]["sub_domain"]["enum"])
    unknown = {name for name in named if name not in known and name not in sub_domains}
    assert named & known, "the rule map should name cause codes"
    assert not unknown, f"the rule map names cause codes the schema does not have: {sorted(unknown)}"


def test_fault_cases_in_the_docs_use_known_cause_codes():
    schema = json.loads((ROOT / "schemas" / "verdict.schema.json").read_text(encoding="utf-8"))
    known = {code for code in schema["properties"]["cause_code"]["enum"] if code}
    known |= set(schema["properties"]["sub_domain"]["enum"]) | set(
        schema["properties"]["terminal_state"]["enum"]
    )
    text = (ROOT / "docs" / "FAULT_LAB.md").read_text(encoding="utf-8")
    verdicts = re.findall(r"`([a-z_]+)` / `([a-z_]+)`(?: / `([a-z_]+)`)?", text)
    assert len(verdicts) >= 12
    for parts in verdicts:
        for part in parts:
            assert not part or part in known, f"FAULT_LAB.md names {part!r}, which no schema knows"
