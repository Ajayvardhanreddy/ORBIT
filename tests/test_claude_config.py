"""The Claude Code configuration is part of how this project is built, so it is checked.

.claude/ may be kept out of version control. When it is absent these tests are skipped.
"""

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
CLAUDE = ROOT / ".claude"
pytestmark = pytest.mark.skipif(not CLAUDE.is_dir(), reason=".claude is not present")

SKILL_FIELDS = {
    "name", "description", "when_to_use", "argument-hint", "arguments", "disable-model-invocation",
    "user-invocable", "allowed-tools", "disallowed-tools", "model", "effort", "context", "agent",
    "background", "paths", "hooks", "shell", "metadata", "license", "compatibility",
}  # fmt: skip
AGENT_FIELDS = {
    "name", "description", "tools", "disallowedTools", "model", "permissionMode", "maxTurns", "skills",
    "memory", "effort", "color", "background", "isolation", "mcpServers", "hooks", "initialPrompt",
    "omitClaudeMd",
}  # fmt: skip
WRITE_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit", "Bash"}


def frontmatter(path: Path) -> tuple[dict[str, object], str]:
    """A small reader for the simple YAML this project uses: scalars and lists of strings."""
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---\n"):
        return {}, text
    head, _, body = text[4:].partition("\n---\n")
    fields: dict[str, object] = {}
    key = None
    for line in head.splitlines():
        if not line.strip():
            continue
        item = re.match(r"^\s+-\s+(.*)$", line)
        if item and key:
            fields.setdefault(key, [])
            assert isinstance(fields[key], list), f"{path}: {key} mixes a value and a list"
            fields[key].append(item.group(1).strip().strip("\"'"))
            continue
        pair = re.match(r"^([A-Za-z_][\w-]*):\s*(.*)$", line)
        assert pair, f"{path}: cannot read frontmatter line {line!r}"
        key = pair.group(1)
        value = pair.group(2).strip()
        if value:
            fields[key] = value.strip("\"'")
    return fields, body


def test_settings_is_valid_json_with_the_expected_shape():
    settings = json.loads((CLAUDE / "settings.json").read_text(encoding="utf-8"))
    permissions = settings["permissions"]
    for group in ("allow", "ask", "deny"):
        assert isinstance(permissions[group], list) and permissions[group]
        for rule in permissions[group]:
            assert re.fullmatch(r"[A-Za-z]+\(.+\)", rule), f"odd permission rule: {rule}"
    assert not set(permissions["allow"]) & set(permissions["ask"])
    assert not set(permissions["allow"]) & set(permissions["deny"])


def test_nothing_that_spends_money_or_publishes_is_pre_approved():
    allow = json.loads((CLAUDE / "settings.json").read_text(encoding="utf-8"))["permissions"]["allow"]
    risky = re.compile(
        r"terraform (apply|destroy|import|state)|git push|\baws\b|farm-up|farm-down|server-up|server-down"
        r"|lab-start|lab-stop|\bhelm\b|\bkubectl\b|\bdocker\b|\bssh\b|\bsudo\b|\brm\b|\bcurl\b"
        r"|Bash\(\*\)|^Bash$"
    )
    for rule in allow:
        assert not risky.search(rule), f"this must not be allowed without asking: {rule}"


def test_path_rules_use_edit_and_read_only():
    permissions = json.loads((CLAUDE / "settings.json").read_text(encoding="utf-8"))["permissions"]
    for rule in permissions["deny"]:
        tool = rule.split("(")[0]
        assert tool in {"Read", "Edit", "Bash"}, (
            f"{rule}: path rules for {tool} never match, use Edit or Read"
        )
    assert "Edit(/lab/scorecard/runs/**)" in permissions["deny"]
    assert any("tfstate" in rule for rule in permissions["deny"])


def test_every_hook_command_points_at_a_script_that_exists():
    settings = json.loads((CLAUDE / "settings.json").read_text(encoding="utf-8"))
    scripts = set()
    for event, groups in settings["hooks"].items():
        assert event in {"PreToolUse", "PostToolUse", "SessionStart", "Stop", "UserPromptSubmit"}
        for group in groups:
            for hook in group["hooks"]:
                assert hook["type"] == "command"
                assert hook["timeout"] <= 60
                found = re.search(r"\$\{CLAUDE_PROJECT_DIR\}/(\.claude/hooks/[\w.]+)", hook["command"])
                assert found, (
                    f"hook command does not use the project directory placeholder: {hook['command']}"
                )
                assert '"${CLAUDE_PROJECT_DIR}' in hook["command"], (
                    "quote the placeholder, paths can hold spaces"
                )
                scripts.add(found.group(1))
    for script in scripts:
        assert (ROOT / script).is_file(), f"{script} is missing"
    on_disk = {f".claude/hooks/{path.name}" for path in (CLAUDE / "hooks").glob("*.py")}
    assert on_disk == scripts, "a hook script exists that settings.json does not use, or the other way round"


def test_the_bash_and_write_guards_are_wired_to_the_right_tools():
    hooks = json.loads((CLAUDE / "settings.json").read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
    by_script = {
        re.search(r"hooks/(\w+)\.py", group["hooks"][0]["command"]).group(1): group["matcher"]
        for group in hooks
    }
    assert by_script["guard_bash"] == "Bash"
    assert {"Edit", "Write"} <= set(by_script["guard_write"].split("|"))


SKILLS = (
    sorted(path for path in (CLAUDE / "skills").iterdir() if path.is_dir())
    if (CLAUDE / "skills").is_dir()
    else []
)


def test_the_expected_skills_exist():
    assert {path.name for path in SKILLS} == {
        "build-day", "lab-session", "add-fault-case", "add-rule", "record-fixture",
        "scorecard-run", "scheduler-facts", "console-ui", "ship-check",
    }  # fmt: skip


@pytest.mark.parametrize("folder", SKILLS, ids=lambda folder: folder.name)
def test_each_skill_is_well_formed(folder):
    skill = folder / "SKILL.md"
    assert skill.is_file(), "a skill needs a file named exactly SKILL.md"
    fields, body = frontmatter(skill)
    assert fields.get("name") == folder.name
    assert set(fields) <= SKILL_FIELDS, f"unknown frontmatter fields: {set(fields) - SKILL_FIELDS}"
    description = str(fields.get("description", ""))
    assert 40 <= len(description) <= 1000, "a description says what the skill does and when to use it"
    assert len(skill.read_text(encoding="utf-8").splitlines()) < 500
    assert body.strip().startswith("# ")
    for link in re.findall(r"\]\(([^)#]+)\)", body):
        if not link.startswith("http"):
            assert (folder / link).is_file(), f"{folder.name} links to a missing file: {link}"
    stray = re.findall(r"(?<!\\)\$(?!ARGUMENTS\b)[A-Za-z0-9{]", body)
    assert not stray, f"an unescaped dollar sign would be read as a substitution: {stray}"


def test_skills_with_side_effects_are_started_by_the_owner_only():
    for name in ("lab-session", "scorecard-run"):
        fields, _ = frontmatter(CLAUDE / "skills" / name / "SKILL.md")
        assert fields.get("disable-model-invocation") == "true", (
            f"{name} costs money or produces the project's evidence"
        )


AGENTS = sorted((CLAUDE / "agents").glob("*.md")) if (CLAUDE / "agents").is_dir() else []


@pytest.mark.parametrize("path", AGENTS, ids=lambda path: path.stem)
def test_each_subagent_is_well_formed_and_cannot_write(path):
    fields, body = frontmatter(path)
    assert fields.get("name") == path.stem
    assert ":" not in str(fields["name"])
    assert len(str(fields.get("description", ""))) >= 40
    assert set(fields) <= AGENT_FIELDS, f"unknown frontmatter fields: {set(fields) - AGENT_FIELDS}"
    tools = {tool.strip() for tool in str(fields.get("tools", "")).split(",") if tool.strip()}
    assert tools, "list the tools explicitly, or the subagent inherits every tool"
    assert not tools & WRITE_TOOLS, (
        f"a reviewer must not be able to change what it reviews: {tools & WRITE_TOOLS}"
    )
    assert len(body.strip()) > 400


def test_the_two_reviewers_exist():
    assert {path.stem for path in AGENTS} == {"safety-reviewer", "results-auditor"}


RULES = sorted((CLAUDE / "rules").glob("*.md")) if (CLAUDE / "rules").is_dir() else []


@pytest.mark.parametrize("path", RULES, ids=lambda path: path.stem)
def test_each_rule_file_is_well_formed(path):
    fields, body = frontmatter(path)
    assert set(fields) <= {"paths"}
    assert body.strip().startswith("# ")
    assert len(path.read_text(encoding="utf-8").splitlines()) < 200
    for pattern in fields.get("paths", []):
        top = pattern.split("/")[0]
        if "*" not in top and top != "farm-lsf":
            assert (ROOT / top).exists(), (
                f"{path.name}: the path pattern {pattern} starts at a folder that does not exist"
            )


def test_only_the_writing_rule_is_always_loaded():
    always = [path.stem for path in RULES if not frontmatter(path)[0].get("paths")]
    assert always == ["writing-style"], "keep always-on rules few, scope the rest with paths"


def test_docs_named_in_claude_files_exist():
    names = set()
    sources = [ROOT / "CLAUDE.md", *CLAUDE.rglob("*.md")]
    for source in sources:
        if source.exists():
            names.update(
                re.findall(
                    r"`((?:docs|schemas|examples|scripts|lab|sbin|src|farm|tests|deploy)/[\w./-]+\.[a-z]+)`",
                    source.read_text(encoding="utf-8"),
                )
            )
    planned = re.compile(
        r"^(src/orbit/(?!core/|cli/|web/static/|__init__)|sbin/orbit-|lab/scorecard/(run|score|report)\.py|lab/faults/f\d|tests/fixtures/|deploy/(compose|site|aws|helm)/\w|farm/ORIGIN|lab/faults/<)"
    )
    missing = sorted(
        name for name in names if not (ROOT / name).exists() and not planned.search(name) and "<" not in name
    )
    assert not missing, f"Claude files point at paths that do not exist: {missing}"
