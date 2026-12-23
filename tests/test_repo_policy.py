"""Promises the lab makes about its own files. They pass trivially today and guard later work."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

ROOT = Path(__file__).parent.parent
FIXTURES = ROOT / "tests" / "fixtures"
FAULTS = ROOT / "lab" / "faults"
RUNS = ROOT / "lab" / "scorecard" / "runs"
HELD_OUT = re.compile(r"(?<![a-z0-9])(f[1-9]v3|t4|t5)(?![a-z0-9])")
DOC_LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")


def test_no_held_out_case_is_used_as_a_fixture():
    """Variant 3 of each family and traps t4 and t5 are scored once, in the full run. A rule
    test built from one of them would mean the rule was tuned against it."""
    if not FIXTURES.is_dir():
        pytest.skip("no fixtures recorded yet")
    for path in (FIXTURES / "runs").rglob("*") if (FIXTURES / "runs").is_dir() else []:
        assert not HELD_OUT.search(path.name), f"{path.relative_to(ROOT)} is a held-out case"


def test_every_recorded_fixture_says_where_it_came_from():
    if not FIXTURES.is_dir():
        pytest.skip("no fixtures recorded yet")
    for path in FIXTURES.rglob("*"):
        if not path.is_file() or path.name.endswith(".meta.json") or path.name in {"README.md", ".gitkeep"}:
            continue
        stem = path.name
        for suffix in (".evidence.jsonl", ".jsonl", ".json", ".txt", ".log"):
            if stem.endswith(suffix):
                stem = stem[: -len(suffix)]
                break
        meta = path.with_name(f"{stem}.meta.json")
        assert meta.is_file(), f"{path.relative_to(ROOT)} has no {meta.name} beside it"
        described = json.loads(meta.read_text(encoding="utf-8"))
        assert {"recorded_at", "scheduler"} <= set(described) or {"session", "case"} <= set(described)


def test_every_fixture_manifest_has_its_recording_and_git_keeps_both():
    """A manifest alone describes a file nobody else will get. A broad ignore rule such as
    *.log once kept two recordings out of a commit while their manifests went in."""
    git = shutil.which("git")
    if git is None or not (ROOT / ".git").exists():
        pytest.skip("git or the repository folder is not available")
    if not FIXTURES.is_dir():
        pytest.skip("no fixtures recorded yet")
    files = [path for path in FIXTURES.rglob("*") if path.is_file()]
    for meta in (path for path in files if path.name.endswith(".meta.json")):
        stem = meta.name.removesuffix(".meta.json")
        recordings = [
            path
            for path in files
            if path.parent == meta.parent
            and path != meta
            and path.name.startswith(stem + ".")
            and not path.name.endswith(".meta.json")
        ]
        assert recordings, f"{meta.relative_to(ROOT)} describes a recording that is not there"
    ignored = subprocess.run(
        [git, "-C", str(ROOT), "check-ignore", "--no-index", *(str(path) for path in files)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert ignored.returncode in (0, 1), ignored.stderr
    assert ignored.stdout == "", f"git ignores these fixtures:\n{ignored.stdout}"


def test_every_truth_file_matches_the_schema_and_its_folder():
    schema = json.loads((ROOT / "schemas" / "truth.schema.json").read_text(encoding="utf-8"))
    validator = Draft202012Validator(schema)
    for path in sorted(FAULTS.glob("*/truth.json")):
        truth = json.loads(path.read_text(encoding="utf-8"))
        if path.parent.name == "_template":
            continue
        errors = sorted(validator.iter_errors(truth), key=str)
        assert not errors, f"{path.relative_to(ROOT)}: " + "; ".join(error.message for error in errors)
        assert truth["case"] == path.parent.name
        assert truth["held_out"] == bool(HELD_OUT.fullmatch(truth["case"])), (
            f"{truth['case']}: held_out is wrong"
        )


def test_every_case_folder_has_the_three_scripts_and_a_truth_file():
    for folder in sorted(path for path in FAULTS.iterdir() if path.is_dir()):
        for name in ("inject.sh", "clear.sh", "cleanup.sh", "truth.json"):
            assert (folder / name).is_file(), f"{folder.relative_to(ROOT)} is missing {name}"


def test_committed_scorecard_rows_match_the_schema():
    schema = json.loads((ROOT / "schemas" / "run.schema.json").read_text(encoding="utf-8"))
    validator = Draft202012Validator(schema)
    for path in sorted(RUNS.glob("*/summary.json")):
        rows = json.loads(path.read_text(encoding="utf-8"))
        assert isinstance(rows, list) and rows, f"{path.relative_to(ROOT)} has no rows"
        for row in rows:
            errors = sorted(validator.iter_errors(row), key=str)
            assert not errors, f"{path.relative_to(ROOT)}: " + "; ".join(error.message for error in errors)
            assert row["session"] == path.parent.name
            if not row["root_cause"]:
                assert row["miss_reason"], (
                    f"{path.relative_to(ROOT)}: a miss without a reason ({row['case']})"
                )


def markdown_files() -> list[Path]:
    """Every Markdown file of the project. Skips the copied farm and folders that tools create."""
    skip_top = {
        "farm",
        "node_modules",
        ".venv",
        "venv",
        ".git",
        ".pytest_cache",
        ".ruff_cache",
        "site",
        "reports",
    }
    files = [path for path in ROOT.rglob("*.md") if path.relative_to(ROOT).parts[0] not in skip_top]
    return sorted(files)


@pytest.mark.parametrize("path", markdown_files(), ids=lambda path: str(path.relative_to(ROOT)))
def test_relative_links_in_markdown_resolve(path):
    text = re.sub(r"```.*?```", "", path.read_text(encoding="utf-8"), flags=re.DOTALL)
    for target in DOC_LINK.findall(text):
        if re.match(r"^[a-z]+:", target) or target.startswith("#"):
            continue
        file_part = target.split("#")[0]
        assert (path.parent / file_part).exists(), (
            f"{path.relative_to(ROOT)} links to {target}, which does not exist"
        )


def test_docs_refer_to_sections_that_exist():
    """Catches a renumbered section: "DATA_CONTRACTS.md section 6.1" must still be there."""
    headings: dict[str, set[str]] = {}
    for doc in (ROOT / "docs").glob("*.md"):
        numbers = re.findall(
            r"^#{2,4} (\d+(?:\.\d+)*)\.? ", doc.read_text(encoding="utf-8"), flags=re.MULTILINE
        )
        headings[doc.name] = set(numbers)
    reference = re.compile(
        r"`?(?:docs/)?([A-Z_]+\.md)`?,? sections? (\d+(?:\.\d+)*)(?: (?:to|and) (\d+(?:\.\d+)*))?"
    )
    problems = []
    for path in [*markdown_files(), *(ROOT / "src").rglob("*.py"), *(ROOT / ".claude").rglob("*.md")]:
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8").replace("\n", " ")
        for name, first, last in reference.findall(re.sub(r"\s+", " ", text)):
            for number in filter(None, (first, last)):
                if name in headings and number not in headings[name]:
                    problems.append(
                        f"{path.relative_to(ROOT)} cites {name} section {number}, which does not exist"
                    )
    assert not problems, "\n".join(sorted(set(problems)))
