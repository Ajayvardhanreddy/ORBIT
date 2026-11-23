# Deploy

How ORBIT gets onto machines. Nothing here is built yet. Each folder says which day of
[`docs/BUILD_PLAN.md`](../docs/BUILD_PLAN.md) fills it.

| Folder | Holds | Day |
|---|---|---|
| `aws/` | Terraform for `orbit-01`, the server host | 1 |
| `compose/` | The server's Dockerfile and compose file | 2 |
| `site/` | What goes onto a scheduler admin host: install scripts, systemd units, the sudoers rule, config samples | 2 and 6 |
| `helm/` | A chart for the server | 12, optional |

The farm itself is built from `farm/infra/terraform`.

## What goes where

```
operator laptop         orbit CLI, the signing key, the lab harness
orbit-01                orbit-server in a container, the evidence database in a volume
scheduler admin host    orbit-agent and orbit-exec as systemd units, orbit-run owned by root
compute nodes           orbit-probe, one read-only script
```

The reasons are in [`docs/ARCHITECTURE.md`](../docs/ARCHITECTURE.md), section 2.

## Rules for everything in this folder

- One command installs, and running it twice changes nothing.
- No secret is committed. Samples end in `.example`.
- No secret is placed in EC2 user data, on a command line, in Terraform state or in a
  traced shell (`set -x`). A host generates its own secrets, or receives them over SSH on
  standard input. See `docs/DECISIONS.md`, D-22.
- Files under `/etc/orbit` that decide what may act (`exec.toml`, `allowed_signers`) are
  owned by root and not writable by anyone else.
- The server's port is reached through an SSH tunnel. It is never opened to the internet.
- A change to a sudoers rule, a file owner or a unit's user is a design change. It needs an
  entry in `docs/DECISIONS.md` and the owner's approval.
