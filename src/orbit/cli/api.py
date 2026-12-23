"""The CLI's view of the server: its config, its token and a small HTTP client.

Standard library only. The config is ``~/.config/orbit/config.toml`` (or the file named by
``ORBIT_CONFIG``). The token is read from ``token_file``, which must be readable by its owner
only, as SSH insists for a private key. The token is sent in a header and never printed.
"""

from __future__ import annotations

import json
import os
import stat
import tomllib
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_CONFIG = "~/.config/orbit/config.toml"


class CliError(Exception):
    """Something the person at the keyboard can fix. The message says what."""


@dataclass(frozen=True)
class Settings:
    server_url: str
    token: str
    default_cell: str | None


def load_settings(environment: dict[str, str] | None = None) -> Settings:
    environment = dict(os.environ) if environment is None else environment
    path = Path(environment.get("ORBIT_CONFIG", DEFAULT_CONFIG)).expanduser()
    try:
        with open(path, "rb") as handle:
            config = tomllib.load(handle)
    except FileNotFoundError:
        raise CliError(f"no config at {path}. See docs/DATA_CONTRACTS.md section 9.") from None
    except tomllib.TOMLDecodeError as error:
        raise CliError(f"{path} is not valid TOML: {error}") from None
    for field in ("server_url", "token_file"):
        if not isinstance(config.get(field), str):
            raise CliError(f"{path}: {field} is required")
    if not config["server_url"].startswith(("http://", "https://")):
        raise CliError(f"{path}: server_url must start with http:// or https://")
    token_path = Path(config["token_file"]).expanduser()
    try:
        mode = stat.S_IMODE(token_path.stat().st_mode)
        token = token_path.read_text(encoding="utf-8").strip()
    except OSError as error:
        raise CliError(f"cannot read the token file {token_path}: {error.strerror}") from None
    if mode & 0o077:
        raise CliError(f"{token_path} can be read by others. Run: chmod 600 {token_path}")
    return Settings(config["server_url"].rstrip("/"), token, config.get("default_cell"))


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse every redirect, so the bearer token is never sent on to another address."""

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        raise urllib.error.HTTPError(newurl, code, f"redirect refused: {msg}", headers, fp)


class Client:
    """GET requests to the server with the bearer token. Redirects are refused."""

    default_opener: Callable[..., Any] = staticmethod(urllib.request.build_opener(NoRedirect).open)

    def __init__(self, settings: Settings, timeout: float = 15.0) -> None:
        self._settings = settings
        self._timeout = timeout

    def _open(self, path: str, params: dict[str, Any] | None) -> Any:
        query = {name: value for name, value in (params or {}).items() if value is not None}
        url = self._settings.server_url + path + (("?" + urllib.parse.urlencode(query)) if query else "")
        headers = {"Authorization": f"Bearer {self._settings.token}"}
        request = urllib.request.Request(url, headers=headers)  # noqa: S310 load_settings allows only http and https
        try:
            return type(self).default_opener(request, timeout=self._timeout)
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", "replace")[:500]
            raise CliError(f"the server answered {error.code}: {detail}") from None
        except urllib.error.URLError as error:
            raise CliError(
                f"cannot reach the server at {self._settings.server_url} ({error.reason}). "
                "Is the tunnel up? Run make tunnel in another terminal."
            ) from None

    def get_json(self, path: str, params: dict[str, Any] | None = None) -> Any:
        with self._open(path, params) as response:
            return json.loads(response.read().decode("utf-8"))

    def get_lines(self, path: str, params: dict[str, Any] | None = None) -> Iterator[str]:
        with self._open(path, params) as response:
            for raw in response.read().decode("utf-8").splitlines():
                if raw.strip():
                    yield raw
