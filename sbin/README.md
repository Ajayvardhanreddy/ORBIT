# sbin: the two files that run with privilege or on a node

This is the contract each file is built to. `orbit-probe` was built on Day 1 and is tested
by `tests/test_orbit_probe.py`. It has not run on the lab yet. `orbit-run` is not built yet.
It arrives on Day 6 of [`docs/BUILD_PLAN.md`](../docs/BUILD_PLAN.md).

Both are single files that use the Python standard library only and import nothing from
`src/`. A person must be able to read each one in a sitting.

## orbit-run, the wrapper

The only code in ORBIT that changes a scheduler. Installed at `/usr/local/sbin/orbit-run`,
owned by root, mode 0755. Reached through one sudoers rule:

```
orbit-exec ALL=(root) NOPASSWD: /usr/local/sbin/orbit-run
```

First line: `#!/usr/bin/python3 -I`. The `-I` flag ignores environment variables and the
user's site directory.

### Call

```
sudo -n /usr/local/sbin/orbit-run ACTION < approval-and-signature
```

`ACTION` is one of `slurm-resume`, `slurm-redrain`, `lsf-open`, `lsf-reclose`. Standard input
carries the approval bytes, one newline byte (0x0A), then the armored signature. That is
whatever the executor pulled from the server, and the wrapper trusts none of it. The caller
passes no path, so the wrapper never opens a file its caller named. See
`docs/DECISIONS.md` D-26.

### Checks, in this order

Stop at the first failure and report its reason code
([`docs/DATA_CONTRACTS.md`](../docs/DATA_CONTRACTS.md), section 6.2).

1. The effective user is root. Who may get that far is decided by the sudoers rule, not by
   anything the caller says about itself.
2. `/etc/orbit/exec.toml` and `/etc/orbit/allowed_signers` are owned by root and not writable
   by group or others. Otherwise refuse.
3. `mode` is `approve` and `acknowledge_scheduler_actions` is true. Otherwise
   `not_acknowledged`.
4. Read standard input once, up to 80 KB and one byte, and work on the bytes in memory. The
   approval is everything before the first newline byte, at most 64 KB. The signature is
   everything after it, at most 16 KB. Canonical JSON never holds a raw newline byte, because
   the serializer escapes it, so the first newline always ends the approval. More than 80 KB,
   no newline, or an approval part over 64 KB: `not_canonical`. A signature part over 16 KB:
   `signature_invalid`.
5. The approval bytes are canonical JSON with exactly the ten fields of
   `schemas/approval.schema.json`. Otherwise `not_canonical`. The wrapper has its own copy
   of the canonical rules, tested against `examples/canonical-vectors.json`.
6. `cell` equals the cell in `exec.toml`. Otherwise `cell_mismatch`.
7. `ACTION` is the approval's `action`, or its inverse. Otherwise `unknown_action`.
8. The window from `issued_at` to `expires_at` is at most 900 seconds, and `issued_at` is not
   more than 60 seconds in the future. For a forward action, now also lies between
   `issued_at` and `expires_at`, with 60 seconds of skew. Otherwise `approval_expired`. For
   an inverse action the expiry does not apply. Its time limit is checked in step 11.
9. The signature verifies. The wrapper writes the signature part to a new file in a
   directory only root can read, because `ssh-keygen` reads a signature from a file:
   `/usr/bin/ssh-keygen -Y verify -f /etc/orbit/allowed_signers -I <approver> -n orbit-approval -s <signature>`
   with the approval bytes on standard input. Exit code 0 and the expected confirmation
   line, or `signature_invalid`.
10. Every node name matches `^[a-z0-9][a-z0-9-]{0,62}$`. Otherwise `bad_node_name`.
11. The nonce. For a forward action, create `/var/lib/orbit-run/nonces/<nonce>` with
    exclusive create. If it exists, `nonce_reused`. For an inverse action, that file must
    exist and show that the forward action ran, or `no_forward_action`. The inverse must not
    have run, or `nonce_reused`. At most 30 minutes may have passed since the forward action,
    by the time the wrapper wrote in that file, or `rollback_too_late`. Step 3 applies to the
    inverse as well: in `observe` mode, or with the switch off, no rollback runs.
12. Live state, read with the scheduler's client by absolute path. For a forward action
    every node must be closed with a note that starts with `[HC] `. Otherwise
    `node_not_hc_drained`. For an inverse action, a node that is already out of service is
    skipped and reported as left alone.

Only then:

13. Run the one command for the action, from the table in `docs/DATA_CONTRACTS.md` section
    6.1, as an argument list with absolute paths. No shell.
14. Record the outcome in the nonce file and write one line to syslog under the tag
    `orbit-run`: plan, approver, key fingerprint, action, nodes, result.

### Output and exit codes

One JSON object on standard output, always.

| Exit | Meaning | Output |
|---|---|---|
| 0 | The command ran and returned 0 | `{"outcome": "applied", "command": [...], "nodes": [...], "skipped": [...]}` |
| 10 | Refused | `{"outcome": "refused", "reason_code": "...", "detail": "..."}` |
| 20 | The scheduler command failed | `{"outcome": "failed", "command": [...], "exit_code": N, "stderr": "..."}` |
| 30 | The wrapper itself could not complete a check | `{"outcome": "refused", "reason_code": "...", "detail": "could not check: ..."}` |

"Could not check" is a refusal. It never means allowed.

A refusal's `detail` is fixed text, chosen from a table in the wrapper by the check that
failed. It never holds a byte of the input, and never the output of `ssh-keygen`. `stderr` on
exit 20 is the scheduler command's own error output, cut at 4 KB.

### What it must never do

- Use a shell, `eval`, or a string that a shell will read.
- Import from `src/` or from any third-party package.
- Read an environment variable to decide anything.
- Open a network connection.
- Accept a command, a flag or a path from its caller. Its only argument is `ACTION`.
- Put a byte of its input into its output.
- Retry.

### Tests it needs before Day 6 is done

The wrapper is tested with a fake `scontrol` and `ssh-keygen` on a temporary root, plus the
real ones on the lab.

- Each of the twelve checks, failing alone, gives its reason code and runs nothing.
- A forged approval built with full knowledge of the server's database and tokens, and
  without the signing key, is refused.
- Two calls at once with the same approval: exactly one runs.
- An inverse after the approval expired and within 30 minutes of the forward action runs.
- An inverse 30 minutes and one second after the forward action, an inverse with no forward
  action, and a second inverse are each refused with their reason code.
- A node name with a space, a semicolon, a quote or a leading dash is refused.
- Standard input with no newline, with an approval part over 64 KB, or with more than 80 KB
  in total is refused, and nothing runs.
- No output contains a byte of the input: each part carries a marker string, and no refusal
  output shows it.
- The canonical vectors give the published bytes and hashes.
- On the lab: `orbit` and `orbit-exec` cannot run `scontrol update` themselves.

### Known limit on Slurm

Between reading each node's state in step 12 and running the command in step 13, a person can
change that node. `scontrol update` has no compare-and-set on node state, so the wrapper
cannot close this window. Its length is not measured. If a person drains a node inside it,
the resume undoes that drain. The agent records both changes, so the node's timeline shows
what happened. On LSF, opening under the lock id `orbit_hc` is expected to leave a person's
lock in place, which would close the window there. Day 9 confirms it.

## orbit-probe, the node probe

A read-only script on every compute node at `/usr/local/sbin/orbit-probe`, owned by root.
The `orbit-probe` user's only key is installed with a forced command, so the key can run
this file and nothing else:

```
restrict,command="/usr/local/sbin/orbit-probe" ssh-ed25519 AAAA...
```

### Call

The agent connects with that key. The script reads `SSH_ORIGINAL_COMMAND` and accepts
exactly two values:

| Requested | Does |
|---|---|
| empty, or `node` | Prints the node probe |
| `health` | Runs the site health check with `--check-only` and prints its JSON line. That mode never writes to syslog, and gives the same result as the real check run by root. |

Anything else prints `{"error": "unknown request"}` and exits 2.

For `health`, exit 0 means the check ran. Whether it passed is the line's `ok`. On the lab a
failing check printed `"ok": false` and the probe exited 0.

### Node probe output

One JSON object:

```json
{
  "node": "compute-01",
  "daemon_unit": "slurmd.service",
  "daemon_active": true,
  "daemon_pid": 812,
  "daemon_process_state": "S",
  "port": 6818,
  "port_listening": true,
  "uptime_s": 86400,
  "probe_version": 1
}
```

`daemon_process_state` is the state letter from `/proc/<pid>/stat`. `T` means stopped, which
is what separates a hung daemon from a healthy one. Whether the admin host can reach the
port is measured by the agent from the admin host, not by this script.

### What it must never do

- Change anything: no restart, no write outside its own output, no `scontrol`.
- Take an argument that reaches a command line.
- Print anything that is not the one JSON object.
