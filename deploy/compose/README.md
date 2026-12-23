# deploy/compose: the server in a container

Built, not yet run on the lab. `make server-deploy` ships HEAD to `orbit-01` and runs
`deploy-on-host.sh` there. `make server-token < entry.toml` adds one token hash entry.

| File | Purpose |
|---|---|
| `Dockerfile` | Builds the image from this repository with the `server` extra. Runs as the user `orbit`, uid 10001. |
| `compose.yaml` | One service, `orbit-server`, on 8080, with a named volume for `/var/lib/orbit`. Read-only root, no capabilities, `no-new-privileges`. |
| `deploy-on-host.sh` | Swaps in the new copy, makes sure the env file and the token file exist, rebuilds, waits for `/healthz` |
| `add-token.sh` | Checks one `[[token]]` entry on standard input and appends it to `/etc/orbit-server/tokens.toml` |
| `add-token.py` | The check and the write that `add-token.sh` runs. It reads the entry on standard input |
| `orbit.env.example` | Every setting the server reads, with safe sample values |
| `tokens.example.toml` | The shape of the token file: a SHA-256 hash, a role and a cell per entry |

`orbit.env` and the real token file are created on the host and never committed.

The server's settings: the database path, the token file, and for the optional model stage
the backend, the model name, the base URL, the key file and the limits. With no key file the
model stage is skipped.

One process writes the database. Do not scale the service above one replica.
