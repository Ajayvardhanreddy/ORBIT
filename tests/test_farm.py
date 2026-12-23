"""Promises the farm's Terraform makes about EC2 user data.

Any local user on an instance can read its user data through IMDS, so user data must never
hold a secret (docs/DECISIONS.md D-22). These tests pin what the bootstrap templates may be
given: hostnames, addresses, and files from the repository. They also render the templates
the way Terraform does, so the size limit is checked without a cloud account.

The last tests pin two slurm.conf settings that the lab showed are needed.
"""

from __future__ import annotations

import gzip
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
FARM = ROOT / "farm"
TERRAFORM = FARM / "infra" / "terraform"
BOOTSTRAP = FARM / "bootstrap"

# EC2 rejects user data over 16 KB before base64 encoding. The farm sends it gzipped
# (base64gzip in main.tf), so the limit applies to the compressed bytes. The budget leaves
# room for Go's gzip to differ a little from Python's.
USER_DATA_LIMIT = 16 * 1024
USER_DATA_BUDGET = 12 * 1024

# Every input a bootstrap template may receive, and the only expressions that may feed it.
# A new input needs a line here, and a reason it is not a secret.
ALLOWED_INPUTS = {
    "hostname": {"local.controller.name", "each.key"},
    "hosts_lines": {"local.hosts_lines"},
    "slurm_conf": {"local.slurm_conf"},
    "cgroup_conf": {"local.cgroup_conf"},
    "healthcheck": {"local.healthcheck"},
    "slurmdbd_conf": {"local.slurmdbd_conf"},
    "mariadb_cnf": {"local.mariadb_cnf"},
    "rsyslog_remote": {"local.rsyslog_remote"},
    "rsyslog_forward": {"local.rsyslog_forward"},
    "orbit_probe": {"local.orbit_probe"},
}

# The repository files a template may carry, by the local that reads them.
REPO_FILES = {
    "slurm_conf": "config/slurm.conf",
    "cgroup_conf": "config/cgroup.conf",
    "healthcheck": "scripts/slurm-healthcheck.sh",
    "slurmdbd_conf": "config/slurmdbd.conf",
    "mariadb_cnf": "config/mariadb-farm.cnf",
    "rsyslog_remote": "config/rsyslog-remote.conf",
    "rsyslog_forward": "config/rsyslog-forward.conf",
    "orbit_probe": "../sbin/orbit-probe",
}

TEMPLATEFILE_CALL = re.compile(
    r'templatefile\("\$\{local\.farm_dir\}/bootstrap/([\w.-]+)",\s*\{(.*?)\}\)', re.S
)
ARGUMENT = re.compile(r"^\s*(\w+)\s*=\s*(\S+)\s*$", re.M)
FILE_LOCAL = re.compile(
    r'^\s*(\w+)\s*=\s*trimsuffix\(file\("\$\{local\.farm_dir\}/([\w./-]+)"\), "\\n"\)\s*$', re.M
)
INTERPOLATION = re.compile(r"(?<!\$)\$\{([^}]*)\}")
TRACED_SHELL = re.compile(r"^\s*set\s+-[a-z]*x|\bbash\s+-[a-z]*x|^#!.*\s-[a-z]*x", re.M)
HEREDOC = re.compile(r"<<-?'?(\w+)'?")


def terraform_source() -> str:
    return "\n".join(path.read_text(encoding="utf-8") for path in sorted(TERRAFORM.glob("*.tf")))


def templatefile_calls() -> list[tuple[str, dict[str, str]]]:
    calls = [
        (name, dict(ARGUMENT.findall(body))) for name, body in TEMPLATEFILE_CALL.findall(terraform_source())
    ]
    assert calls, "no templatefile() call found in farm/infra/terraform"
    return calls


def hosts_lines() -> str:
    """The same text as local.hosts_lines in main.tf."""
    source = terraform_source()
    controller = re.search(r'controller\s*=\s*\{\s*name\s*=\s*"([\w-]+)",\s*ip\s*=\s*"([\d.]+)"\s*\}', source)
    compute = re.search(r"compute\s*=\s*\{(.*?)\}", source, re.S)
    assert controller and compute
    hosts = dict(re.findall(r'"([\w-]+)"\s*=\s*"([\d.]+)"', compute.group(1)))
    hosts[controller.group(1)] = controller.group(2)
    return "\n".join(f"{hosts[name]} {name}" for name in sorted(hosts))


def render(template: str, hostname: str) -> str:
    """Render a bootstrap template as templatefile() does. The templates use plain
    interpolation only, which test_templates_use_plain_interpolation_only holds them to."""
    values = {
        "hostname": hostname,
        "hosts_lines": hosts_lines(),
        **{
            key: (FARM / path).read_text(encoding="utf-8").removesuffix("\n")
            for key, path in REPO_FILES.items()
        },
    }
    text = (BOOTSTRAP / template).read_text(encoding="utf-8")
    return INTERPOLATION.sub(lambda match: values[match.group(1)], text)


def test_templates_get_only_hostnames_addresses_and_repository_files():
    for template, arguments in templatefile_calls():
        for name, expression in arguments.items():
            assert name in ALLOWED_INPUTS, f"{template}: input {name} is not on the allowed list"
            assert expression in ALLOWED_INPUTS[name], f"{template}: {name} = {expression} is not allowed"


def test_file_inputs_read_only_the_listed_repository_files():
    read = dict(FILE_LOCAL.findall(terraform_source()))
    assert read == REPO_FILES


def test_file_inputs_are_tracked_by_git():
    """A file git ignores could hold anything, including a key someone dropped there."""
    git = shutil.which("git")
    if git is None:
        pytest.skip("git is not installed")
    tracked = subprocess.run(
        [git, "ls-files", "--error-unmatch", *REPO_FILES.values()],
        cwd=FARM,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    if "not a git repository" in tracked.stderr:
        pytest.skip("not a git checkout")
    assert tracked.returncode == 0, tracked.stderr


def test_templates_use_only_their_declared_inputs():
    for template, arguments in templatefile_calls():
        used = set(INTERPOLATION.findall((BOOTSTRAP / template).read_text(encoding="utf-8")))
        assert used <= set(arguments), f"{template} uses {sorted(used - set(arguments))}"


def test_templates_use_plain_interpolation_only():
    for path in BOOTSTRAP.glob("*.tftpl"):
        text = path.read_text(encoding="utf-8")
        assert "%{" not in text, f"{path.name}: template directives are not used here"
        assert "$${" not in text, f"{path.name}: write shell variables without braces"


def test_no_bootstrap_runs_a_traced_shell():
    """set -x would copy the commands around the MUNGE key into the cloud-init log."""
    for path in BOOTSTRAP.glob("*.tftpl"):
        assert not TRACED_SHELL.search(path.read_text(encoding="utf-8")), f"{path.name} traces its shell"


def test_no_embedded_file_can_close_its_heredoc_early():
    for path in BOOTSTRAP.glob("*.tftpl"):
        delimiters = set(HEREDOC.findall(path.read_text(encoding="utf-8")))
        for relative in REPO_FILES.values():
            lines = set((FARM / relative).read_text(encoding="utf-8").splitlines())
            assert not lines & delimiters, f"{relative} contains a heredoc delimiter used in {path.name}"


@pytest.mark.parametrize(
    ("template", "hostname"), [("controller.sh.tftpl", "controller"), ("compute.sh.tftpl", "compute-04")]
)
def test_rendered_user_data_fits_the_ec2_limit(template, hostname):
    compressed = gzip.compress(render(template, hostname).encode("utf-8"), mtime=0)
    assert len(compressed) < USER_DATA_BUDGET < USER_DATA_LIMIT


def test_every_host_sends_gzipped_user_data():
    source = terraform_source()
    assert "user_data =" not in source
    assert source.count("user_data_base64 = base64gzip(templatefile(") == 2


@pytest.mark.skipif(shutil.which("shellcheck") is None, reason="shellcheck is not installed")
@pytest.mark.parametrize(
    ("template", "hostname"), [("controller.sh.tftpl", "controller"), ("compute.sh.tftpl", "compute-01")]
)
def test_rendered_bootstrap_passes_shellcheck(template, hostname, tmp_path):
    script = tmp_path / "user-data.sh"
    script.write_text(render(template, hostname), encoding="utf-8")
    result = subprocess.run(
        [shutil.which("shellcheck"), str(script)], capture_output=True, text=True, check=False, timeout=60
    )
    assert result.returncode == 0, result.stdout


RELAY = FARM / "scripts" / "distribute-secrets.sh"


def test_the_relay_never_traces_its_shell():
    assert not TRACED_SHELL.search(RELAY.read_text(encoding="utf-8"))


def test_the_relay_reads_the_munge_key_only_into_a_pipe():
    """The key may pass from one SSH session to the other. It must never be held in a shell
    variable, written on the laptop, or printed. Its hash may be."""
    lines = RELAY.read_text(encoding="utf-8").splitlines()
    reads = [line for line in lines if re.search(r'\bcat\s+"?\$MUNGE_KEY"?(\s|$)', line)]
    assert reads == ['        on "$controller" sudo cat "$MUNGE_KEY" |']
    for line in lines:
        if "$MUNGE_KEY" in line and "=" in line.split("$MUNGE_KEY")[0] and "$(" in line:
            assert "sha256sum" in line, line


@pytest.mark.skipif(shutil.which("shellcheck") is None, reason="shellcheck is not installed")
def test_the_relay_passes_shellcheck_with_no_warnings():
    result = subprocess.run(
        [shutil.which("shellcheck"), str(RELAY)], capture_output=True, text=True, check=False, timeout=60
    )
    assert result.returncode == 0, result.stdout


def relay_accepts_probe_key(text: str) -> bool:
    """Run the relay's own probe key check, copied from the script, on one candidate."""
    source = RELAY.read_text(encoding="utf-8")
    pattern = re.search(r"^probe_key_pattern='([^']*)'$", source, re.M)
    assert pattern, "the relay's probe key pattern line moved"
    check = (
        f"probe_key_pattern='{pattern.group(1)}'\n"
        'probe_key="$(cat)"\n'
        'if [[ "$probe_key" == *$\'\\n\'* ]] || ! [[ "$probe_key" =~ $probe_key_pattern ]]; then exit 1; fi\n'
        'printf "%s" "${BASH_REMATCH[1]}"\n'
    )
    result = subprocess.run(
        [shutil.which("bash") or "bash", "-c", check], input=text, capture_output=True, text=True, timeout=10
    )
    return result.returncode == 0


GOOD_KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIF+4OtvJyhpUX3j6DrDJ+8bbwTBGgxQ6zxfJ6MTUVGRJ"


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash is not installed")
@pytest.mark.parametrize("text", [GOOD_KEY, GOOD_KEY + " orbit probe key"])
def test_the_relay_accepts_one_ed25519_key(text):
    assert relay_accepts_probe_key(text)


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash is not installed")
@pytest.mark.parametrize(
    "text",
    [
        GOOD_KEY + "\n" + GOOD_KEY,
        GOOD_KEY + " probe\nssh-ed25519 AAAAattacker",
        'command="/bin/sh" ' + GOOD_KEY,
        "ssh-rsa AAAAB3NzaC1yc2E",
        GOOD_KEY + " comment\twith a tab",
        "",
    ],
)
def test_the_relay_refuses_anything_but_one_ed25519_key(text):
    """A second line in the probe public key would become a key with no forced command."""
    assert not relay_accepts_probe_key(text)


FAKE_TERRAFORM = """#!/bin/sh
case "$*" in
  *controller_public_ip*) echo 192.0.2.10 ;;
  *compute_public_ips*) echo '{"compute-01": "192.0.2.11"}' ;;
esac
"""


def run_relay_with_fake_ssh(tmp_path: Path, ssh_body: str) -> tuple[subprocess.CompletedProcess[str], int]:
    """Run the relay against a fake terraform and a fake ssh. Returns the result and the
    number of ssh calls."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    calls = tmp_path / "ssh-calls"
    (bin_dir / "terraform").write_text(FAKE_TERRAFORM, encoding="utf-8")
    (bin_dir / "ssh").write_text(
        f'#!/bin/sh\necho x >> "{calls}"\nn=$(wc -l < "{calls}")\n{ssh_body}\n', encoding="utf-8"
    )
    for tool in bin_dir.iterdir():
        tool.chmod(0o755)
    env = {
        "PATH": f"{bin_dir}:/usr/bin:/bin",
        "HOME": str(tmp_path),
        "XDG_STATE_HOME": str(tmp_path / "state"),
        "SSH_KEY": str(tmp_path / "no-key"),
        "SSH_RETRY_INTERVAL_S": "0",
        "SSH_WAIT_S": "10",
    }
    result = subprocess.run(
        [shutil.which("bash") or "bash", str(RELAY)], env=env, capture_output=True, text=True, timeout=60
    )
    count = len(calls.read_text(encoding="utf-8").splitlines()) if calls.exists() else 0
    return result, count


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash is not installed")
def test_the_relay_waits_for_a_new_host_to_accept_ssh(tmp_path):
    """Right after terraform apply, sshd on a new instance refuses connections. On the lab the
    relay gave up on the first refusal. Here ssh is refused twice, then every command fails,
    so the relay must get past SSH and stop at the cloud-init step instead."""
    refused_twice = (
        'if [ "$n" -le 2 ]; then echo "ssh: connect to host 192.0.2.10 port 22: Connection refused" >&2; '
        "exit 255; fi\nexit 1"
    )
    result, calls = run_relay_with_fake_ssh(tmp_path, refused_twice)
    assert result.returncode == 1
    assert "controller: cloud-init failed" in result.stderr, result.stderr
    assert calls >= 3


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash is not installed")
def test_the_relay_stops_at_once_on_a_changed_host_key(tmp_path):
    """Waiting does not fix a changed host key, so the relay names the way out and stops."""
    result, calls = run_relay_with_fake_ssh(tmp_path, 'echo "Host key verification failed." >&2\nexit 255')
    assert result.returncode == 1
    assert "--forget-hosts" in result.stderr
    assert calls == 1


SERVER = ROOT / "deploy" / "aws"


def test_the_server_host_is_not_in_the_farm_security_group():
    """The server holds no network path into a cell (D-15, D-27)."""
    source = "\n".join(path.read_text(encoding="utf-8") for path in sorted(SERVER.glob("*.tf")))
    groups = re.findall(r"vpc_security_group_ids\s*=\s*\[([^\]]*)\]", source)
    assert groups == ["aws_security_group.server.id"]
    assert "var.security_group_id" not in source


def test_the_server_admits_8080_from_the_controller_only():
    source = (SERVER / "main.tf").read_text(encoding="utf-8")
    rules = re.findall(r'resource "aws_vpc_security_group_ingress_rule" "(\w+)" \{(.*?)\n\}', source, re.S)
    ports = {name: re.search(r"from_port\s*=\s*(\d+)", body).group(1) for name, body in rules}
    assert ports == {"api_from_controller": "8080", "ssh": "22"}
    api = dict(rules)["api_from_controller"]
    assert 'cidr_ipv4   = "${var.controller_ip}/32"' in api
    assert "referenced_security_group_id" not in source


def slurm_settings() -> dict[str, str]:
    text = (FARM / "config" / "slurm.conf").read_text(encoding="utf-8")
    lines = (line.split("#", 1)[0].strip() for line in text.splitlines())
    return dict(line.split("=", 1) for line in lines if "=" in line and " " not in line.split("=", 1)[0])


def test_a_user_with_no_association_cannot_submit():
    """AllowGroups alone let orbit's sbatch through on the lab: the job was accepted and stayed
    pending. ORBIT's users have no association, so association enforcement refuses them."""
    assert slurm_settings().get("AccountingStorageEnforce") == "associations"


def test_over_limit_jobs_are_still_accepted_and_left_pending():
    """EnforcePartLimits=ALL would also refuse them at submit, and the fault lab needs a job
    that asks for more than its partition allows to sit pending."""
    assert slurm_settings().get("EnforcePartLimits", "NO") == "NO"


# AWS accepts only these characters in a security group or rule description. terraform validate
# does not check them, so a bad one fails only at apply time, as the server host's did.
AWS_SG_DESCRIPTION = re.compile(r"[a-zA-Z0-9. _\-:/()#,@\[\]+=&;{}!$*]{0,255}")
SG_RESOURCE = re.compile(
    r'resource "(aws_security_group|aws_vpc_security_group_\w+_rule)" "\w+" \{(.*?)\n\}', re.S
)


@pytest.mark.parametrize("folder", [TERRAFORM, SERVER])
def test_every_security_group_description_uses_only_characters_aws_accepts(folder):
    source = "\n".join(path.read_text(encoding="utf-8") for path in sorted(folder.glob("*.tf")))
    descriptions = [
        text
        for _, body in SG_RESOURCE.findall(source)
        for text in re.findall(r'^\s*description\s*=\s*"([^"]*)"', body, re.M)
    ]
    assert descriptions
    for text in descriptions:
        assert AWS_SG_DESCRIPTION.fullmatch(text), text
