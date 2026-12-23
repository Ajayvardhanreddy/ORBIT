"""Entry point of ``orbit-server``.

Settings come from the environment, set in ``deploy/compose/orbit.env``, which is never
committed:

- ``ORBIT_DB_PATH``: the SQLite evidence store. Default ``/var/lib/orbit/evidence.db``.
- ``ORBIT_TOKEN_FILE``: the token file, hashes only. Default ``/var/lib/orbit/tokens.toml``.
- ``ORBIT_LISTEN``: host and port. Default ``0.0.0.0:8080``. Port 8080 is reached only through
  the security group from the controller, or through an SSH tunnel.

One process writes the store. Run one replica only.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping

DEFAULTS = {
    "ORBIT_DB_PATH": "/var/lib/orbit/evidence.db",
    "ORBIT_TOKEN_FILE": "/var/lib/orbit/tokens.toml",
    "ORBIT_LISTEN": "0.0.0.0:8080",
}


def settings(environment: Mapping[str, str]) -> dict[str, str]:
    return {name: environment.get(name, default) for name, default in DEFAULTS.items()}


def main() -> int:
    import uvicorn

    from orbit.server.app import create_app
    from orbit.server.auth import TokenBook, TokenError
    from orbit.store import Store

    config = settings(os.environ)
    host, _, port = config["ORBIT_LISTEN"].rpartition(":")
    try:
        book = TokenBook.load(config["ORBIT_TOKEN_FILE"])
    except (OSError, TokenError) as error:
        print(
            f"orbit-server: cannot load the token file {config['ORBIT_TOKEN_FILE']}: {error}", file=sys.stderr
        )
        return 2
    store = Store(config["ORBIT_DB_PATH"])
    try:
        uvicorn.run(create_app(store, book), host=host, port=int(port), workers=1, access_log=False)
    finally:
        store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
