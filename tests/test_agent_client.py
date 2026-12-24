"""The agent's HTTP client: which failures mean "try again later" and which mean "set aside"."""

from __future__ import annotations

import io
import json
import urllib.error

import pytest

from orbit.agent.client import Client, Rejected, ServerUnavailable


class Reply(io.BytesIO):
    def __enter__(self) -> Reply:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


def opener_raising(error: Exception):
    def opener(request, timeout):
        raise error

    return opener


def http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("http://x", code, "x", {}, io.BytesIO(b'{"detail": "why"}'))


def test_a_good_reply_gives_the_counts_and_sends_the_token_in_a_header_only():
    seen = []

    def opener(request, timeout):
        seen.append(request)
        return Reply(json.dumps({"new": 3, "duplicate": 1}).encode())

    client = Client("http://10.20.1.20:8080", "orbit_secret", opener=opener)
    assert client.post_evidence("slurm-lab", [{"id": "x"}]) == (3, 1)
    (request,) = seen
    assert request.full_url == "http://10.20.1.20:8080/v1/cells/slurm-lab/evidence"
    assert request.get_header("Authorization") == "Bearer orbit_secret"
    assert b"orbit_secret" not in request.data


@pytest.mark.parametrize("code", [400, 413, 422])
def test_a_refused_batch_is_rejected(code):
    client = Client("http://x:1", "t", opener=opener_raising(http_error(code)))
    with pytest.raises(Rejected, match=str(code)):
        client.post_evidence("slurm-lab", [])


@pytest.mark.parametrize(
    "error",
    [
        http_error(500),
        http_error(503),
        http_error(401),
        http_error(403),
        urllib.error.URLError(ConnectionRefusedError(111, "refused")),
        TimeoutError("timed out"),
    ],
)
def test_anything_else_keeps_the_batch_for_later(error):
    client = Client("http://x:1", "t", opener=opener_raising(error))
    with pytest.raises(ServerUnavailable):
        client.post_evidence("slurm-lab", [])


def test_only_http_urls_are_accepted():
    with pytest.raises(ValueError, match="http"):
        Client("file:///etc/hosts", "t")


def test_the_agent_does_not_follow_redirects():
    from orbit.agent.client import NoRedirect

    with pytest.raises(urllib.error.HTTPError):
        NoRedirect().redirect_request(None, None, 307, "Temporary Redirect", {}, "http://elsewhere/")
