"""The node probe, with the probe's own output recorded on the lab and a fake ssh."""

from __future__ import annotations

from pathlib import Path

import pytest

from orbit.agent.adapters.base import AdapterError, CommandError
from orbit.agent.collectors.nodeprobe import NodeProbeCollector
from orbit.core.evidence import check_record, make_record

FIXTURES = Path(__file__).parent / "fixtures" / "slurm-23.11"
STOPPED = (FIXTURES / "orbit-probe-node.slurmd-stopped.compute-04.json").read_text()
RUNNING = (FIXTURES / "orbit-probe-node.running.compute-01.json").read_text()
HEALTH = (FIXTURES / "orbit-probe-health.root-disk-full.compute-02.json").read_text()


class FakeSsh:
    """Answers ``ssh ... orbit-probe@NODE MODE`` from a table, or raises what it is told to."""

    def __init__(self, answers: dict[tuple[str, str], str | Exception]) -> None:
        self.answers = answers
        self.calls: list[list[str]] = []

    def __call__(self, argv: list[str], timeout: float) -> str:
        self.calls.append(argv)
        node, mode = argv[-2].split("@", 1)[1], argv[-1]
        answer = self.answers[(node, mode)]
        if isinstance(answer, Exception):
            raise answer
        return answer


def out_of_service(node: str) -> dict:
    return make_record(
        cell="slurm-lab", source="slurm.scontrol", kind="node.out_of_service", subject=("node", node),
        payload={"mode": "lost", "busy": False, "note": "Not responding", "set_by": "slurm",
                 "since": 1797983541, "native_state": "DOWN+NOT_RESPONDING", "before": None},
        collector="recorder@3f2c1ab", observed_at=1797983545.0, ts=1797983541,
    )  # fmt: skip


def in_service(node: str) -> dict:
    return make_record(
        cell="slurm-lab", source="slurm.scontrol", kind="node.in_service", subject=("node", node),
        payload={"native_state": "IDLE", "before": None}, collector="recorder@3f2c1ab",
        observed_at=1797983600.0,
    )  # fmt: skip


def probe(tmp_path: Path, ssh: FakeSsh, port_open: bool = False) -> NodeProbeCollector:
    key = tmp_path / "probe_key"
    key.write_text("not a real key\n")
    return NodeProbeCollector(
        run=ssh,
        ssh="/usr/bin/ssh",
        user="orbit-probe",
        key=key,
        known_hosts=tmp_path / "known_hosts",
        cell="slurm-lab",
        commit="3f2c1ab",
        connect=lambda host, port, timeout: port_open,
    )


def test_nothing_is_probed_while_every_node_is_in_service(tmp_path):
    ssh = FakeSsh({})
    collector = probe(tmp_path, ssh)
    collector.notice([in_service("compute-01")])
    assert collector.poll(1000.0) == []
    assert ssh.calls == []


def test_a_node_that_leaves_service_is_probed_with_the_forced_command_key(tmp_path):
    ssh = FakeSsh(
        {
            ("compute-04", "node"): STOPPED,
            ("compute-04", "health"): HEALTH.replace("compute-02", "compute-04"),
        }
    )
    collector = probe(tmp_path, ssh)
    collector.notice([out_of_service("compute-04")])
    node, health = collector.poll(1797983546.0)
    assert ssh.calls[0] == [
        "/usr/bin/ssh", "-F", "none", "-n", "-i", str(tmp_path / "probe_key"), "-o", "IdentitiesOnly=yes",
        "-o", "BatchMode=yes", "-o", f"UserKnownHostsFile={tmp_path / 'known_hosts'}",
        "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=5", "-o", "LogLevel=ERROR",
        "orbit-probe@compute-04", "node",
    ]  # fmt: skip
    assert node["kind"] == "probe.node" and node["source"] == "probe"
    assert node["subject"] == {"type": "node", "id": "compute-04"}
    assert node["payload"] == {
        "reachable": True,
        "daemon_active": False,
        "daemon_process_state": None,
        "port_listening": False,
        "port_reachable_from_admin_host": False,
        "uptime_s": 2007,
        "ts_source": "observed",
    }
    assert node["raw"] == STOPPED
    assert health["kind"] == "probe.health_check"
    assert health["payload"]["on_demand"] is True
    assert health["payload"]["action"] == "none"
    assert health["ts"] == 1797982450
    assert all(check_record(record) == [] for record in (node, health))


def test_a_running_daemon_with_its_port_open(tmp_path):
    ssh = FakeSsh(
        {("compute-01", "node"): RUNNING, ("compute-01", "health"): AdapterError("ssh: exit 1: busy")}
    )
    collector = probe(tmp_path, ssh, port_open=True)
    collector.notice([out_of_service("compute-01")])
    node, gap = collector.poll(1000.0)
    assert node["payload"]["daemon_active"] is True
    assert node["payload"]["port_reachable_from_admin_host"] is True
    assert gap["kind"] == "collector.gap"
    assert gap["payload"]["collector"] == "nodeprobe"
    assert "health" in gap["payload"]["error"] and "compute-01" in gap["payload"]["error"]
    assert check_record(gap) == []


def test_a_host_that_does_not_answer_is_unreachable_not_an_error(tmp_path):
    stderr = "ssh: connect to host compute-04 port 22: Connection timed out"
    down = CommandError(f"/usr/bin/ssh ...: exit 255: {stderr}", 255, stderr)
    ssh = FakeSsh({("compute-04", "node"): down})
    collector = probe(tmp_path, ssh)
    collector.notice([out_of_service("compute-04")])
    (node,) = collector.poll(1000.0)
    assert node["payload"]["reachable"] is False
    assert node["payload"]["daemon_active"] is None
    assert "Connection timed out" in node["raw"]
    assert check_record(node) == []


LONG_BANNER = "Authorized use only.\n" * 200
FAILURES = [
    CommandError("ssh: exit 255: Host key verification failed.", 255, "Host key verification failed."),
    CommandError(
        "ssh: exit 255: denied", 255, LONG_BANNER + "orbit-probe@compute-04: Permission denied (publickey)."
    ),
    CommandError(
        "ssh: exit 255: no name", 255, "ssh: Could not resolve hostname compute-04: Name or service not known"
    ),
    CommandError("ssh: exit 1: probe failed", 1, '{"error": "probe failed"}'),
    AdapterError("/usr/bin/ssh ...: program not found"),
    AdapterError("/usr/bin/ssh ...: timed out after 30.0 s"),
]


@pytest.mark.parametrize(
    "failure",
    FAILURES,
    ids=["host-key", "denied-after-a-long-banner", "dns", "probe-exit-1", "no-ssh", "hung"],
)
def test_a_failure_that_is_not_a_silent_host_is_a_gap_never_an_unreachable_node(tmp_path, failure):
    ssh = FakeSsh({("compute-04", "node"): failure})
    collector = probe(tmp_path, ssh)
    collector.notice([out_of_service("compute-04")])
    (gap,) = collector.poll(1000.0)
    assert gap["kind"] == "collector.gap"
    assert "compute-04" in gap["payload"]["error"]
    assert check_record(gap) == []


def test_an_answer_that_is_not_about_the_node_is_a_gap(tmp_path):
    ssh = FakeSsh({("compute-04", "node"): RUNNING})
    collector = probe(tmp_path, ssh)
    collector.notice([out_of_service("compute-04")])
    (gap,) = collector.poll(1000.0)
    assert gap["kind"] == "collector.gap"


def test_a_missing_key_is_an_error_before_any_probe(tmp_path):
    ssh = FakeSsh({})
    collector = probe(tmp_path, ssh)
    (tmp_path / "probe_key").unlink()
    collector.notice([out_of_service("compute-04")])
    with pytest.raises(AdapterError, match="probe key"):
        collector.poll(1000.0)
    assert ssh.calls == []


def test_a_node_name_that_could_be_an_ssh_option_is_never_passed_to_ssh(tmp_path):
    ssh = FakeSsh({})
    collector = probe(tmp_path, ssh)
    collector.notice([out_of_service("-oProxyCommand=id")])
    assert collector.poll(1000.0) == []
    assert ssh.calls == []


def test_a_node_still_out_is_probed_again_every_five_minutes_and_not_after_it_returns(tmp_path):
    ssh = FakeSsh({("compute-04", "node"): STOPPED, ("compute-04", "health"): AdapterError("ssh: exit 1")})
    collector = probe(tmp_path, ssh)
    collector.notice([out_of_service("compute-04")])

    def probes(records: list[dict]) -> int:
        return sum(record["kind"] == "probe.node" for record in records)

    assert probes(collector.poll(1000.0)) == 1
    assert collector.poll(1100.0) == []
    assert probes(collector.poll(1300.0)) == 1
    collector.notice([in_service("compute-04")])
    assert collector.poll(1700.0) == []


def test_at_most_two_nodes_are_probed_in_one_poll(tmp_path):
    answers = {}
    for number in range(1, 5):
        node = f"compute-0{number}"
        answers[(node, "node")] = RUNNING.replace("compute-01", node)
        answers[(node, "health")] = AdapterError("ssh: exit 1")
    collector = probe(tmp_path, FakeSsh(answers))
    collector.notice([out_of_service(f"compute-0{number}") for number in range(1, 5)])

    def probed(records: list[dict]) -> list[str]:
        return [record["subject"]["id"] for record in records if record["kind"] == "probe.node"]

    assert probed(collector.poll(1000.0)) == ["compute-01", "compute-02"]
    assert probed(collector.poll(1005.0)) == ["compute-03", "compute-04"]


@pytest.mark.parametrize("port", ["true", "70000", "0", '"6818"'])
def test_a_port_out_of_range_from_the_probe_falls_back_to_the_daemon_default(tmp_path, port):
    asked: list[int] = []
    answer = RUNNING.replace('"port": 6818', f'"port": {port}')
    ssh = FakeSsh({("compute-01", "node"): answer, ("compute-01", "health"): AdapterError("ssh: exit 1")})
    collector = probe(tmp_path, ssh)
    collector._connect = lambda host, port, timeout: asked.append(port) or False
    collector.notice([out_of_service("compute-01")])
    collector.poll(1000.0)
    assert asked == [6818]
