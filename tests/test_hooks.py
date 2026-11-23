"""The Claude Code hooks in .claude/hooks are code, so they are tested like code.

.claude/ may be kept out of version control. When it is absent these tests are skipped.
"""

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
HOOKS = ROOT / ".claude" / "hooks"
pytestmark = pytest.mark.skipif(not HOOKS.is_dir(), reason=".claude/hooks is not present")

EM_DASH = chr(0x2014)  # written as a code point, so this file holds no em dash
EN_DASH = chr(0x2013)
KEY = "~/.ssh/slurm-lab"
HOST = "ubuntu@203.0.113.10"
RUN = "lab/scorecard/runs/2026-12-03-1"


def load(name: str):
    spec = importlib.util.spec_from_file_location(name, HOOKS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def guard_bash():
    return load("guard_bash")


@pytest.fixture(scope="module")
def guard_write():
    return load("guard_write")


@pytest.fixture(scope="module")
def session_brief():
    return load("session_brief")


NO_OPINION = [
    "ls -la",
    "make check",
    "git status --short",
    'git commit -m "Add recorder: one batched poll of scontrol show node"',
    'grep -rn "scontrol update" src/ docs/',
    f"ssh -i {KEY} {HOST} sinfo",
    f"ssh -i {KEY} {HOST} 'squeue --json | head -c 400'",
    f"ssh -i {KEY} {HOST} 'scontrol show node compute-01 --json'",
    f"ssh -i {KEY} {HOST} 'sacctmgr show event'",
    f"scp -i {KEY} deploy/site/install-agent.sh {HOST}:/tmp/",
    f'rsync -e "ssh -i {KEY}" -a src/ {HOST}:orbit/src/',
    'ssh-keygen -t ed25519 -f ~/.ssh/orbit-approver -C "orbit approver aj"',
    "cat ~/.ssh/orbit-approver.pub",
    "ls ~/.ssh/",
    "terraform -chdir=farm/infra/terraform plan",
    "terraform fmt -check -recursive",
    "terraform -chdir=farm/infra/terraform output -raw controller_public_ip",
    'aws ec2 describe-instances --filters "Name=tag:Project,Values=slurm-eda-lab"',
    "aws --region us-east-1 ec2 describe-instances",
    "aws sts get-caller-identity",
    f"cat {RUN}/summary.json",
    f"jq '.[] | select(.root_cause == false)' {RUN}/summary.json",
    f"ls {RUN} && wc -l {RUN}/f1v1/1/evidence.jsonl",
    "python lab/scorecard/run.py --case f1v1",
    f"python3 lab/scorecard/score.py {RUN}",
    f"cp {RUN}/f1v1/1/evidence.jsonl tests/fixtures/runs/f1v1.1.evidence.jsonl",
    f"git add {RUN}",
    f"git diff --stat -- {RUN}",
    "bash lab/faults/f1v1/inject.sh",
    "sudo -n /usr/local/sbin/orbit-run slurm-resume /tmp/a.json /tmp/a.json.sig",
    "ls farm/infra/terraform/terraform.tfstate",
    "git check-ignore -v farm/infra/terraform/terraform.tfvars",
    "cp farm/infra/terraform/terraform.tfvars.example /tmp/example.tfvars",
    "cat deploy/compose/orbit.env.example",
    "docker compose -f deploy/compose/compose.yaml up -d --build",
    ".venv/bin/pytest tests/test_hooks.py -q 2>&1 | tail -5",
    "echo done > /dev/null 2>&1",
    "",
]

ASK = [
    "terraform apply",
    "terraform -chdir=farm/infra/terraform apply",
    "cd farm/infra/terraform && terraform destroy",
    "timeout 600 terraform -chdir=deploy/aws apply",
    "terraform import aws_instance.controller i-0abc",
    "terraform output -json",
    "make farm-up",
    "make -C . lab-stop",
    "aws ec2 stop-instances --instance-ids i-0abc",
    "aws --profile lab ec2 terminate-instances --instance-ids i-0abc",
    "git push origin main",
    "git -C . push",
    "git clean -fdx",
    "git reset --hard HEAD~1",
    f"ssh -i {KEY} {HOST} 'sudo scontrol update nodename=compute-01 state=drain reason=\"maintenance\"'",
    "ssh controller scancel 1234",
    "sudo -u slurm scontrol reconfigure",
    "ssh compute-02 'sudo systemctl stop slurmd'",
    "ssh compute-02 'sudo kill -STOP 4242'",
    'ssh compute-02 "sudo iptables -A INPUT -p tcp --dport 6818 -s 10.20.1.10 -j DROP"',
    'badmin hclose -C "[HC] forced_failure" -i orbit_hc host1',
    "sacctmgr -i add account eda",
    "helm install orbit deploy/helm",
    "docker compose down -v",
    "sudo visudo -c -f /etc/sudoers.d/orbit-exec",
]

DENY = [
    "cat farm/infra/terraform/terraform.tfstate",
    "grep munge farm/infra/terraform/terraform.tfstate.backup",
    "cp farm/infra/terraform/terraform.tfvars.example farm/infra/terraform/terraform.tfvars",
    "git add farm/infra/terraform/terraform.tfvars",
    "ssh controller 'sudo cat /etc/munge/munge.key'",
    f"cat {KEY}",
    f"scp ~/.ssh/orbit-approver {HOST}:",
    "base64 ~/.ssh/id_ed25519",
    f"ssh -i {KEY} {HOST} 'cat ~/.ssh/id_ed25519'",
    "cat deploy/compose/orbit.env",
    "cat /etc/orbit/agent.token",
    "cat .env",
    "cat lab.pem",
    "terraform apply -auto-approve",
    "terraform -chdir=farm/infra/terraform destroy -auto-approve",
    "git push --force origin main",
    "git push -f",
    "terraform state pull",
    "terraform show -json",
    f"rm -rf {RUN}/f2v1",
    f"sed -i 's/false/true/' {RUN}/summary.json",
    f"echo '{{}}' > {RUN}/summary.json",
    f"mv {RUN} lab/scorecard/runs/better",
    f"cp /tmp/better.json {RUN}/summary.json",
    f"git rm -r {RUN}",
    "git checkout -- lab/scorecard/runs",
    "find lab/scorecard/runs -name '*.json' -delete",
    f"python3 -c \"open('{RUN}/summary.json','w').write('{{}}')\"",
    f'git commit -m "Add rules {EM_DASH} first pass"',
]


@pytest.mark.parametrize("command", NO_OPINION)
def test_ordinary_commands_get_no_opinion(guard_bash, command):
    assert guard_bash.decide(command) is None


@pytest.mark.parametrize("command", ASK)
def test_commands_that_wait_for_the_owner(guard_bash, command):
    verdict = guard_bash.decide(command)
    assert verdict is not None, "expected a prompt for the owner"
    assert verdict[0] == "ask"
    assert EM_DASH not in verdict[1]


@pytest.mark.parametrize("command", DENY)
def test_commands_that_never_run(guard_bash, command):
    verdict = guard_bash.decide(command)
    assert verdict is not None, "expected a denial"
    assert verdict[0] == "deny"
    assert EM_DASH not in verdict[1]


def test_quoted_text_is_not_split(guard_bash):
    assert guard_bash.split_segments("jq '.a | .b' f.json | head") == ["jq '.a | .b' f.json ", " head"]
    assert guard_bash.split_segments("a && b; c") == ["a ", " b", " c"]
    assert guard_bash.split_segments("x > /dev/null 2>&1") == ["x > /dev/null 2>&1"]


@pytest.mark.parametrize(
    "words, expected",
    [
        (["sudo", "-u", "orbit", "scontrol", "show", "node"], "scontrol"),
        (["sudo", "-n", "/usr/local/sbin/orbit-run", "slurm-resume"], "orbit-run"),
        (["timeout", "30", "terraform", "plan"], "terraform"),
        (["FOO=1", "env", "BAR=2", "python3", "x.py"], "python3"),
        (["nice", "-n", "10", "make", "check"], "make"),
        (["/usr/bin/git", "status"], "git"),
        ([], ""),
    ],
)
def test_the_real_program_is_found_past_prefixes(guard_bash, words, expected):
    assert guard_bash.program(words)[0] == expected


def run_hook(name: str, event: dict, project_dir: Path = ROOT) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(HOOKS / f"{name}.py")],
        input=json.dumps(event),
        capture_output=True,
        text=True,
        timeout=20,
        env={"CLAUDE_PROJECT_DIR": str(project_dir), "PATH": "/usr/bin:/bin"},
        check=False,
    )


def bash_event(command: str) -> dict:
    return {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": command}}


def test_bash_hook_speaks_the_protocol():
    quiet = run_hook("guard_bash", bash_event("make check"))
    assert quiet.returncode == 0 and quiet.stdout == ""

    asked = run_hook("guard_bash", bash_event("terraform apply"))
    assert asked.returncode == 0
    output = json.loads(asked.stdout)["hookSpecificOutput"]
    assert output["hookEventName"] == "PreToolUse"
    assert output["permissionDecision"] == "ask"
    assert output["permissionDecisionReason"]

    denied = run_hook("guard_bash", bash_event("cat terraform.tfstate"))
    assert json.loads(denied.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"


@pytest.mark.parametrize("payload", ["", "not json", "[]", '{"tool_name": "Read"}', '{"tool_name": "Bash"}'])
def test_hooks_stay_quiet_on_input_they_do_not_understand(payload):
    for name in ("guard_bash", "guard_write"):
        result = subprocess.run(
            [sys.executable, str(HOOKS / f"{name}.py")],
            input=payload,
            capture_output=True,
            text=True,
            timeout=20,
        )
        assert result.returncode == 0
        assert result.stdout == ""


def write_event(tool: str, **tool_input) -> dict:
    return {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": tool_input}


ALLOWED_WRITES = [
    {"file_path": "docs/BUILD_LOG.md", "content": "## 2026-12-01, Day 1: farm rebuilt\n"},
    {"file_path": "src/orbit/store/store.py", "new_string": "def insert(record):\n    ...\n"},
    {"file_path": "farm/infra/terraform/terraform.tfvars.example", "content": 'aws_region = "us-east-1"\n'},
    {"file_path": "deploy/compose/orbit.env.example", "content": "ORBIT_DB=/var/lib/orbit/evidence.db\n"},
    {"file_path": "lab/scorecard/README.md", "content": "Runs are written by the runner.\n"},
    {"file_path": "lab/scorecard/runs/.gitkeep", "content": ""},
    {"file_path": "docs/notes.md", "content": f"A hyphen - and an en dash {EN_DASH} are fine.\n"},
]

DENIED_WRITES = [
    ({"file_path": f"{RUN}/summary.json", "content": "[]"}, "runner"),
    ({"file_path": str(ROOT / RUN / "f1v1" / "1" / "verdict.rules.json"), "content": "{}"}, "runner"),
    (
        {
            "file_path": "farm/infra/terraform/terraform.tfvars",
            "content": 'allowed_ssh_cidr = "203.0.113.10/32"\n',
        },
        "secret",
    ),
    ({"file_path": "deploy/compose/orbit.env", "content": "ORBIT_MODEL_KEY=abc\n"}, "secret"),
    ({"file_path": ".env", "content": "A=1\n"}, "secret"),
    ({"file_path": "/home/aj/.ssh/config", "content": "Host x\n"}, "secret"),
    ({"file_path": "docs/x.md", "content": f"Rules first {EM_DASH} the model never decides.\n"}, "em dash"),
    ({"file_path": "README.md", "new_string": f"fast{EM_DASH}and safe"}, "em dash"),
    (
        {"file_path": "a.py", "edits": [{"new_string": "ok"}, {"new_string": f"# note {EM_DASH} here"}]},
        "em dash",
    ),
]


@pytest.mark.parametrize("tool_input", ALLOWED_WRITES, ids=lambda tool_input: tool_input["file_path"])
def test_ordinary_writes_pass(guard_write, tool_input):
    assert guard_write.decide(tool_input, str(ROOT)) is None


@pytest.mark.parametrize(
    "tool_input, word",
    DENIED_WRITES,
    ids=lambda value: value if isinstance(value, str) else value["file_path"],
)
def test_writes_that_are_refused(guard_write, tool_input, word):
    reason = guard_write.decide(tool_input, str(ROOT))
    assert reason is not None
    assert word in reason
    assert EM_DASH not in reason


def test_write_hook_speaks_the_protocol():
    quiet = run_hook("guard_write", write_event("Write", file_path="docs/x.md", content="Plain text.\n"))
    assert quiet.returncode == 0 and quiet.stdout == ""
    denied = run_hook("guard_write", write_event("Edit", file_path="docs/x.md", new_string=f"a {EM_DASH} b"))
    output = json.loads(denied.stdout)["hookSpecificOutput"]
    assert output["permissionDecision"] == "deny"
    assert "em dash" in output["permissionDecisionReason"]
    ignored = run_hook("guard_write", write_event("Read", file_path=f"{RUN}/summary.json"))
    assert ignored.stdout == ""


def test_session_brief_prints_the_newest_dated_entry(session_brief, tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "BUILD_LOG.md").write_text(
        "# Build log\n\n```\n## YYYY-MM-DD, Day N: the format\n```\n\n"
        "## 2026-12-01, Day 1: farm rebuilt\n\nPassed:\n- sinfo shows four nodes\n\n"
        "## 2026-12-02, Day 2: evidence path\n\nNext:\n- fault lab\n",
        encoding="utf-8",
    )
    text = session_brief.brief(tmp_path)
    assert "## 2026-12-02, Day 2: evidence path" in text
    assert "fault lab" in text
    assert "Day 1: farm rebuilt" not in text
    assert "YYYY-MM-DD" not in text
    assert "Reminders:" in text


def test_session_brief_survives_a_missing_log(session_brief, tmp_path):
    assert "no dated entry" in session_brief.brief(tmp_path)
    result = run_hook("session_brief", {}, project_dir=tmp_path)
    assert result.returncode == 0
    assert "ORBIT session brief" in result.stdout


def test_session_brief_reads_the_real_log(session_brief):
    assert "Next:" in session_brief.brief(ROOT)
