"""The evidence commands of the orbit CLI: status, timeline, show, export, token new.

The CLI is stdlib only. These tests give it a fake HTTP opener, so nothing opens a socket.
"""

from __future__ import annotations

import io
import json
import os
import stat
import urllib.error
from pathlib import Path

import pytest

from orbit.cli import main
from orbit.cli.api import Client
from orbit.core import evidence, tokens


class FakeResponse(io.BytesIO):
    status = 200

    def __enter__(self) -> FakeResponse:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


class FakeServer:
    """Answers by path. Records every request it was given."""

    def __init__(self, routes: dict[str, object]) -> None:
        self.routes = routes
        self.requests: list[object] = []

    def __call__(self, request, timeout):
        self.requests.append(request)
        path = request.full_url.split("://", 1)[1].split("/", 1)[1]
        path = "/" + path
        for prefix, answer in self.routes.items():
            if path.startswith(prefix):
                if isinstance(answer, Exception):
                    raise answer
                body = answer if isinstance(answer, str) else json.dumps(answer)
                return FakeResponse(body.encode())
        raise urllib.error.HTTPError(
            request.full_url, 404, "Not Found", {}, io.BytesIO(b'{"detail":"no such record"}')
        )


@pytest.fixture
def config(tmp_path, monkeypatch) -> Path:
    token_path = tmp_path / "operator.token"
    token_path.write_text(tokens.new_token() + "\n")
    token_path.chmod(0o600)
    path = tmp_path / "config.toml"
    path.write_text(
        f'server_url = "http://127.0.0.1:8080"\ntoken_file = "{token_path}"\ndefault_cell = "slurm-lab"\n'
    )
    monkeypatch.setenv("ORBIT_CONFIG", str(path))
    return path


def use(monkeypatch, server: FakeServer) -> None:
    monkeypatch.setattr(Client, "default_opener", staticmethod(server))


def node_record(ts: float, kind: str, payload: dict, subject: str = "compute-01") -> dict:
    return evidence.make_record(
        cell="slurm-lab",
        source="slurm.scontrol",
        kind=kind,
        subject=("node", subject),
        payload=payload,
        collector="recorder@3f2c1ab",
        observed_at=ts,
        ts=ts,
    )


def test_timeline_prints_one_line_per_record_with_its_id(config, monkeypatch, capsys):
    drained = node_record(
        1797981997,
        "node.out_of_service",
        {"mode": "closed", "busy": False, "note": "[HC] forced_failure", "native_state": "IDLE+DRAIN"},
    )
    back = node_record(1797982026, "node.in_service", {"native_state": "IDLE"})
    server = FakeServer({"/v1/cells/slurm-lab/timeline": {"records": [drained, back]}})
    use(monkeypatch, server)
    assert main.main(["timeline", "node", "compute-01"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 2
    assert lines[0].startswith("2026-12-22T23:26:37Z")
    assert drained["id"] in lines[0]
    assert "node.out_of_service" in lines[0]
    assert "[HC] forced_failure" in lines[0]
    assert back["id"] in lines[1]
    (request,) = server.requests
    assert "subject=node%3Acompute-01" in request.full_url
    assert request.get_header("Authorization").startswith("Bearer orbit_")


def test_timeline_for_a_job_asks_for_a_job_subject(config, monkeypatch, capsys):
    server = FakeServer({"/v1/cells/slurm-lab/timeline": {"records": []}})
    use(monkeypatch, server)
    assert main.main(["timeline", "job", "1234_7", "--since", "100", "--kinds", "job.seen"]) == 0
    url = server.requests[0].full_url
    assert "subject=job%3A1234_7" in url and "since=100" in url and "kinds=job.seen" in url
    assert "no records" in capsys.readouterr().err


def test_show_prints_the_record_as_json(config, monkeypatch, capsys):
    stored = node_record(1, "node.in_service", {"native_state": "IDLE"})
    use(monkeypatch, FakeServer({f"/v1/evidence/{stored['id']}": stored}))
    assert main.main(["show", stored["id"]]) == 0
    assert json.loads(capsys.readouterr().out) == stored


def test_show_an_unknown_id_is_an_error(config, monkeypatch, capsys):
    use(monkeypatch, FakeServer({}))
    assert main.main(["show", "ev-01M7Z7A5YCRCX73RRAZVPTJAX8"]) == 1
    assert "404" in capsys.readouterr().err


def test_status_lists_each_cell_with_its_ages(config, monkeypatch, capsys):
    cells = {
        "cells": [
            {
                "cell": "slurm-lab",
                "heartbeats": {"agent": {"age_s": 4.2, "body": {"version": "0.1.0"}}},
                "newest_evidence_age_s": 6.0,
                "evidence_count": 1234,
            }
        ]
    }
    use(monkeypatch, FakeServer({"/v1/cells": cells}))
    assert main.main(["status"]) == 0
    out = capsys.readouterr().out
    assert "slurm-lab" in out and "agent 4s ago" in out and "exec never" in out and "1234" in out


def test_export_writes_json_lines_to_a_file(config, monkeypatch, tmp_path):
    lines = [
        json.dumps(node_record(n, "node.in_service", {"native_state": "IDLE"}), sort_keys=True)
        for n in (1, 2)
    ]
    use(monkeypatch, FakeServer({"/v1/cells/slurm-lab/export": "\n".join(lines) + "\n"}))
    out = tmp_path / "export.jsonl"
    assert main.main(["export", "-o", str(out)]) == 0
    assert out.read_text().splitlines() == lines


def test_a_server_url_that_is_not_http_is_refused(config, monkeypatch, capsys):
    config.write_text(config.read_text().replace("http://127.0.0.1:8080", "file:///etc/hosts"))
    use(monkeypatch, FakeServer({"/v1/cells": {"cells": []}}))
    assert main.main(["status"]) == 1
    assert "http://" in capsys.readouterr().err


def test_an_unreachable_server_says_how_to_reach_it(config, monkeypatch, capsys):
    use(monkeypatch, FakeServer({"/v1/cells": urllib.error.URLError(ConnectionRefusedError(61, "refused"))}))
    assert main.main(["status"]) == 1
    assert "make tunnel" in capsys.readouterr().err


def test_a_token_file_others_can_read_is_refused(config, monkeypatch, capsys, tmp_path):
    (tmp_path / "operator.token").chmod(0o644)
    use(monkeypatch, FakeServer({"/v1/cells": {"cells": []}}))
    assert main.main(["status"]) == 1
    assert "chmod 600" in capsys.readouterr().err


def test_token_new_writes_a_private_file_and_prints_only_the_hash_entry(tmp_path, capsys):
    out = tmp_path / "agent.token"
    assert main.main(["token", "new", "--role", "agent", "--cell", "slurm-lab", "--out", str(out)]) == 0
    token = out.read_text().strip()
    assert tokens.looks_like_token(token)
    assert stat.S_IMODE(os.stat(out).st_mode) == 0o600
    printed = capsys.readouterr().out
    assert token not in printed
    assert f'sha256 = "{tokens.token_hash(token)}"' in printed
    assert 'role = "agent"' in printed and 'cell = "slurm-lab"' in printed


def test_token_new_never_overwrites(tmp_path, capsys):
    out = tmp_path / "operator.token"
    out.write_text("keep me")
    assert main.main(["token", "new", "--role", "operator", "--out", str(out)]) == 1
    assert out.read_text() == "keep me"


def test_token_new_checks_the_role_and_cell(tmp_path):
    assert main.main(["token", "new", "--role", "agent", "--out", str(tmp_path / "a")]) == 1
    assert main.main(["token", "new", "--role", "operator", "--cell", "x", "--out", str(tmp_path / "b")]) == 1
    assert not (tmp_path / "a").exists() and not (tmp_path / "b").exists()


def test_token_new_checks_the_cell_name(tmp_path):
    assert (
        main.main(["token", "new", "--role", "agent", "--cell", "Bad Cell", "--out", str(tmp_path / "a")])
        == 1
    )
    assert not (tmp_path / "a").exists()


def test_terminal_control_characters_from_the_server_are_not_printed(config, monkeypatch, capsys):
    hostile = node_record(
        1,
        "node.out_of_service",
        {"mode": "closed", "busy": False, "note": "ok\x1b]0;owned\x07\x1b[2J", "native_state": "IDLE+DRAIN"},
    )
    use(monkeypatch, FakeServer({"/v1/cells/slurm-lab/timeline": {"records": [hostile]}}))
    assert main.main(["timeline", "node", "compute-01"]) == 0
    out = capsys.readouterr().out
    assert "\x1b" not in out and "\x07" not in out


def test_the_cli_does_not_follow_redirects():
    from orbit.cli.api import NoRedirect

    with pytest.raises(urllib.error.HTTPError):
        NoRedirect().redirect_request(None, None, 302, "Found", {}, "http://elsewhere/")
