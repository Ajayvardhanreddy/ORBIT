"""orbit.server: the HTTP API for evidence, with bearer tokens and roles.

Runs the real app in-process with FastAPI's test client and a temporary store.
"""

from __future__ import annotations

import json

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient

from orbit.core import evidence, tokens
from orbit.server.app import create_app
from orbit.server.auth import TokenBook
from orbit.store import Store

AGENT = tokens.new_token()
OTHER_AGENT = tokens.new_token()
OPERATOR = tokens.new_token()
VIEWER = tokens.new_token()
EXEC = tokens.new_token()


def token_file_text() -> str:
    entries = [
        (AGENT, "agent", "slurm-lab"),
        (OTHER_AGENT, "agent", "lsf-lab"),
        (EXEC, "exec", "slurm-lab"),
        (OPERATOR, "operator", None),
        (VIEWER, "viewer", None),
    ]
    lines = []
    for token, role, cell in entries:
        lines += ["[[token]]", f'sha256 = "{tokens.token_hash(token)}"', f'role = "{role}"']
        if cell:
            lines.append(f'cell = "{cell}"')
    return "\n".join(lines) + "\n"


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def record(subject: str = "compute-01", ts: float = 100.0, cell: str = "slurm-lab") -> dict:
    made = evidence.make_record(
        cell=cell,
        source="slurm.scontrol",
        kind="node.in_service",
        subject=("node", subject),
        payload={"native_state": "IDLE"},
        collector="recorder@3f2c1ab",
        observed_at=ts + 1,
        ts=ts,
    )
    return made


@pytest.fixture
def client(tmp_path):
    token_path = tmp_path / "tokens.toml"
    token_path.write_text(token_file_text(), encoding="utf-8")
    with Store(tmp_path / "evidence.db", clock=lambda: 5000.0) as store:
        app = create_app(store, TokenBook.load(token_path), clock=lambda: 5010.0)
        with TestClient(app) as test_client:
            yield test_client


def test_healthz_needs_no_token_and_says_nothing_else(client):
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"ok": True}


@pytest.mark.parametrize("header", [{}, {"Authorization": "Bearer nope"}, {"Authorization": "Basic x"}])
def test_a_missing_or_unknown_token_is_401(client, header):
    response = client.get("/v1/cells", headers=header)
    assert response.status_code == 401
    assert "WWW-Authenticate" in response.headers


def test_the_agent_sends_a_batch_and_a_resend_is_counted_as_duplicates(client):
    batch = [record(ts=1), record(ts=2)]
    first = client.post("/v1/cells/slurm-lab/evidence", json={"records": batch}, headers=auth(AGENT))
    assert first.status_code == 200
    assert first.json() == {"new": 2, "duplicate": 0}
    again = client.post("/v1/cells/slurm-lab/evidence", json={"records": batch}, headers=auth(AGENT))
    assert again.json() == {"new": 0, "duplicate": 2}


def test_an_agent_can_only_write_to_its_own_cell(client):
    response = client.post(
        "/v1/cells/slurm-lab/evidence", json={"records": [record()]}, headers=auth(OTHER_AGENT)
    )
    assert response.status_code == 403


def test_a_record_for_another_cell_is_refused_even_in_the_right_path(client):
    response = client.post(
        "/v1/cells/slurm-lab/evidence", json={"records": [record(cell="lsf-lab")]}, headers=auth(AGENT)
    )
    assert response.status_code == 422
    assert "cell" in json.dumps(response.json())


@pytest.mark.parametrize("token", [OPERATOR, VIEWER])
def test_people_cannot_write_evidence(client, token):
    response = client.post("/v1/cells/slurm-lab/evidence", json={"records": [record()]}, headers=auth(token))
    assert response.status_code == 403


def test_an_invalid_record_refuses_the_batch_and_names_the_field(client):
    bad = dict(record(), kind="node.broken")
    response = client.post(
        "/v1/cells/slurm-lab/evidence", json={"records": [record(), bad]}, headers=auth(AGENT)
    )
    assert response.status_code == 422
    assert "kind" in json.dumps(response.json())
    timeline = client.get(
        "/v1/cells/slurm-lab/timeline", params={"subject": "node:compute-01"}, headers=auth(VIEWER)
    )
    assert timeline.json()["records"] == []


def test_an_oversized_batch_is_refused(client):
    batch = [record(ts=n) for n in range(1001)]
    response = client.post("/v1/cells/slurm-lab/evidence", json={"records": batch}, headers=auth(AGENT))
    assert response.status_code == 413


def test_the_timeline_returns_one_subject_in_order(client):
    late, early, other = record(ts=30), record(ts=10), record(subject="compute-02", ts=20)
    client.post("/v1/cells/slurm-lab/evidence", json={"records": [late, other, early]}, headers=auth(AGENT))
    response = client.get(
        "/v1/cells/slurm-lab/timeline", params={"subject": "node:compute-01"}, headers=auth(VIEWER)
    )
    assert response.status_code == 200
    assert [item["id"] for item in response.json()["records"]] == [early["id"], late["id"]]


def test_the_timeline_takes_a_window_and_kinds(client):
    batch = [record(ts=5), record(ts=20), record(ts=50)]
    client.post("/v1/cells/slurm-lab/evidence", json={"records": batch}, headers=auth(AGENT))
    response = client.get(
        "/v1/cells/slurm-lab/timeline",
        params={"subject": "node:compute-01", "since": 10, "until": 40, "kinds": "node.in_service,job.seen"},
        headers=auth(OPERATOR),
    )
    assert [item["ts"] for item in response.json()["records"]] == [20]


@pytest.mark.parametrize("subject", ["compute-01", "host:compute-01", "node:"])
def test_a_bad_subject_is_a_400(client, subject):
    response = client.get("/v1/cells/slurm-lab/timeline", params={"subject": subject}, headers=auth(VIEWER))
    assert response.status_code == 400


def test_one_record_by_id(client):
    stored = record()
    client.post("/v1/cells/slurm-lab/evidence", json={"records": [stored]}, headers=auth(AGENT))
    assert client.get(f"/v1/evidence/{stored['id']}", headers=auth(VIEWER)).json() == stored
    assert client.get("/v1/evidence/ev-01M7Z7A5YCRCX73RRAZVPTJAX8", headers=auth(VIEWER)).status_code == 404


def test_the_agent_cannot_read_evidence_back(client):
    assert client.get("/v1/cells", headers=auth(AGENT)).status_code == 403
    assert (
        client.get(
            "/v1/cells/slurm-lab/timeline", params={"subject": "node:x"}, headers=auth(AGENT)
        ).status_code
        == 403
    )


def test_export_is_json_lines_for_the_operator_only(client):
    batch = [record(ts=2), record(ts=1)]
    client.post("/v1/cells/slurm-lab/evidence", json={"records": batch}, headers=auth(AGENT))
    assert client.get("/v1/cells/slurm-lab/export", headers=auth(VIEWER)).status_code == 403
    response = client.get("/v1/cells/slurm-lab/export", headers=auth(OPERATOR))
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/x-ndjson")
    lines = response.text.splitlines()
    assert [json.loads(line)["ts"] for line in lines] == [1, 2]


def test_a_heartbeat_shows_in_the_cell_list_with_its_age(client):
    beat = {"version": "0.1.0", "collectors": {"recorder": "ok"}}
    assert client.post("/v1/cells/slurm-lab/heartbeat", json=beat, headers=auth(AGENT)).status_code == 200
    client.post("/v1/cells/slurm-lab/evidence", json={"records": [record(ts=4000)]}, headers=auth(AGENT))
    (cell,) = client.get("/v1/cells", headers=auth(VIEWER)).json()["cells"]
    assert cell["cell"] == "slurm-lab"
    assert cell["heartbeats"]["agent"]["age_s"] == 10.0
    assert cell["heartbeats"]["agent"]["body"] == beat
    assert cell["newest_evidence_age_s"] == 1009.0
    assert cell["evidence_count"] == 1


def test_a_heartbeat_role_comes_from_the_token(client):
    client.post("/v1/cells/slurm-lab/heartbeat", json={"mode": "observe"}, headers=auth(EXEC))
    (cell,) = client.get("/v1/cells", headers=auth(VIEWER)).json()["cells"]
    assert set(cell["heartbeats"]) == {"exec"}


def test_no_token_or_its_hash_appears_in_any_response(client):
    client.post("/v1/cells/slurm-lab/heartbeat", json={"version": "x"}, headers=auth(AGENT))
    text = client.get("/v1/cells", headers=auth(OPERATOR)).text
    for token in (AGENT, OPERATOR):
        assert token not in text
        assert tokens.token_hash(token) not in text


def test_the_server_reads_its_settings_from_the_environment():
    from orbit.server.__main__ import settings

    assert settings({}) == {
        "ORBIT_DB_PATH": "/var/lib/orbit/evidence.db",
        "ORBIT_TOKEN_FILE": "/var/lib/orbit/tokens.toml",
        "ORBIT_LISTEN": "0.0.0.0:8080",
    }
    assert settings({"ORBIT_LISTEN": "127.0.0.1:9000"})["ORBIT_LISTEN"] == "127.0.0.1:9000"


def kind_record(kind: str, source: str, payload: dict, subject=("node", "compute-01")) -> dict:
    return evidence.make_record(
        cell="slurm-lab",
        source=source,
        kind=kind,
        subject=subject,
        payload=payload,
        collector="spoof@3f2c1ab",
        observed_at=1.0,
        ts=1.0,
    )


FORGED_BY_AGENT = [
    kind_record(
        "verify.check",
        "orbit.server",
        {"check": "health_check_passes", "passed": True},
        ("plan", "PLAN-0001"),
    ),
    kind_record("model.call", "orbit.server", {"outcome": "ok"}, ("investigation", "INV-0001")),
    kind_record("exec.action", "orbit.exec", {"action": "resume"}, ("plan", "PLAN-0001")),
    kind_record(
        "exec.refusal",
        "orbit.exec",
        {"reason_code": "state_changed", "checked_by": "exec"},
        ("plan", "PLAN-0001"),
    ),
    kind_record("node.in_service", "orbit.exec", {"native_state": "IDLE"}),
]


@pytest.mark.parametrize("forged", FORGED_BY_AGENT, ids=lambda r: f"{r['kind']}-from-{r['source']}")
def test_an_agent_token_cannot_write_what_only_the_executor_or_the_server_writes(client, forged):
    """A stolen agent token must not be able to forge a passed verification or an action."""
    response = client.post("/v1/cells/slurm-lab/evidence", json={"records": [forged]}, headers=auth(AGENT))
    assert response.status_code == 403
    assert forged["kind"] in response.text or forged["source"] in response.text


@pytest.mark.parametrize(
    "forged",
    [
        kind_record("node.in_service", "slurm.scontrol", {"native_state": "IDLE"}),
        kind_record("verify.check", "orbit.server", {"check": "x", "passed": True}, ("plan", "PLAN-0001")),
        kind_record("exec.action", "orbit.server", {"action": "resume"}, ("plan", "PLAN-0001")),
    ],
    ids=["node-state", "verify-check", "exec-action-as-server"],
)
def test_an_exec_token_writes_only_its_own_kinds_from_its_own_source(client, forged):
    response = client.post("/v1/cells/slurm-lab/evidence", json={"records": [forged]}, headers=auth(EXEC))
    assert response.status_code == 403


def test_an_exec_token_may_write_its_own_records(client):
    allowed = kind_record(
        "exec.refusal",
        "orbit.exec",
        {"reason_code": "state_changed", "checked_by": "exec"},
        ("plan", "PLAN-0001"),
    )
    response = client.post("/v1/cells/slurm-lab/evidence", json={"records": [allowed]}, headers=auth(EXEC))
    assert response.status_code == 200


def test_a_request_body_over_the_limit_is_refused_before_it_is_read(client):
    from orbit.server.app import MAX_BODY_BYTES

    big = b'{"records": [' + b" " * (MAX_BODY_BYTES + 1) + b"]}"
    response = client.post(
        "/v1/cells/slurm-lab/evidence",
        content=big,
        headers={**auth(AGENT), "Content-Type": "application/json"},
    )
    assert response.status_code == 413


def test_a_heartbeat_over_its_limit_is_refused(client):
    response = client.post("/v1/cells/slurm-lab/heartbeat", json={"pad": "x" * 20000}, headers=auth(AGENT))
    assert response.status_code == 413
