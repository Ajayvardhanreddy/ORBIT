# deploy/compose: the server in a container

Not built. Arrives on Day 2.

What will live here:

| File | Purpose |
|---|---|
| `Dockerfile` | Builds the image from this repository with the `server` extra. Runs as a non-root user. |
| `compose.yaml` | One service, `orbit-server`, listening on 8080, with a named volume for `/var/lib/orbit`. |
| `orbit.env.example` | Every setting the server reads, with safe sample values |
| `tokens.example.toml` | The shape of the token file: a SHA-256 hash, a role and a cell per entry |

`orbit.env` and the real token file are created on the host and never committed.

The server's settings: the database path, the token file, and for the optional model stage
the backend, the model name, the base URL, the key file and the limits. With no key file the
model stage is skipped.

One process writes the database. Do not scale the service above one replica.
