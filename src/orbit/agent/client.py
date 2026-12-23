"""The agent's HTTP client to orbit-server. Standard library only.

The agent opens every connection; the server never connects into the cell. Two kinds of
failure matter to the shipper:

- ``ServerUnavailable``: the server could not take the batch now (no answer, a 5xx, or a
  token it does not accept yet). The batch stays in the spool and is tried again later.
- ``Rejected``: the server read the batch and refused it (422, 413). Sending it again would
  fail again, so it is set aside.

The token goes in a header only. It is never logged or printed.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any


class ServerUnavailable(RuntimeError):
    """Try again later. The batch stays in the spool."""


class Rejected(RuntimeError):
    """The server refused the batch itself. Sending it again would not help."""


REJECTED_STATUSES = {400, 413, 422}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse every redirect, so the bearer token is never sent on to another address."""

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        raise urllib.error.HTTPError(newurl, code, f"redirect refused: {msg}", headers, fp)


_OPENER = urllib.request.build_opener(NoRedirect)


class Client:
    def __init__(
        self,
        server_url: str,
        token: str,
        timeout: float = 10.0,
        opener: Callable[..., Any] = _OPENER.open,
    ) -> None:
        if not server_url.startswith(("http://", "https://")):
            raise ValueError("server_url must start with http:// or https://")
        self._base = server_url.rstrip("/")
        self._token = token
        self._timeout = timeout
        self._opener = opener

    def _post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        request = urllib.request.Request(  # noqa: S310 the scheme is checked in __init__
            self._base + path,
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={"Authorization": f"Bearer {self._token}", "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with self._opener(request, timeout=self._timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", "replace")[:500]
            if error.code in REJECTED_STATUSES:
                raise Rejected(f"{error.code}: {detail}") from None
            raise ServerUnavailable(f"{error.code}: {detail}") from None
        except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
            raise ServerUnavailable(str(getattr(error, "reason", error))) from None
        except ValueError:
            raise ServerUnavailable("the server's reply was not JSON") from None

    def post_evidence(self, cell: str, records: list[dict[str, Any]]) -> tuple[int, int]:
        answer = self._post(f"/v1/cells/{cell}/evidence", {"records": records})
        return int(answer.get("new", 0)), int(answer.get("duplicate", 0))

    def post_heartbeat(self, cell: str, body: dict[str, Any]) -> None:
        self._post(f"/v1/cells/{cell}/heartbeat", body)
