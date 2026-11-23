# deploy/site: what goes onto a scheduler admin host

Not built. The agent's part arrives on Day 2, the executor's and the wrapper's on Day 6.

What will live here:

| File | Purpose | Day |
|---|---|---|
| `install-agent.sh` | Installs the package for the `orbit` user, writes `/etc/orbit/agent.toml`, enables the unit | 2 |
| `orbit-agent.service` | systemd unit. `User=orbit`, no extra capabilities, restarts on failure | 2 |
| `agent.toml.example` | Sample config | 2 |
| `install-exec.sh` | Installs the executor, the wrapper, the sudoers rule and the root-owned config | 6 |
| `orbit-exec.service` | systemd unit. `User=orbit-exec` | 6 |
| `orbit-exec.sudoers` | The one rule. Checked with `visudo -c` before it is installed | 6 |
| `exec.toml.example` | Sample config. `mode = "observe"` and the acknowledgement switch off | 6 |
| `allowed_signers.example` | The line format for an approver's public key | 6 |

## Owners and modes after install

| Path | Owner | Mode | Why |
|---|---|---|---|
| `/usr/local/sbin/orbit-run` | root | 0755 | The only privileged code |
| `/etc/orbit/exec.toml` | root | 0644 | Holds the mode. The executor reads it and cannot change it. |
| `/etc/orbit/allowed_signers` | root | 0644 | Says whose signature counts |
| `/etc/orbit/agent.toml` | root | 0644 | |
| `/etc/orbit/agent.token` | orbit | 0600 | |
| `/etc/orbit/exec.token` | orbit-exec | 0600 | |
| `/var/lib/orbit-agent/` | orbit | 0750 | Spool and the probe key |
| `/var/lib/orbit-run/nonces/` | root | 0700 | Used approvals. Only the wrapper writes here. |

A fresh install acts on nothing: the mode is `observe` until a person with root on the admin
host changes it.

The wrapper's contract and its test list are in [`sbin/README.md`](../../sbin/README.md).
