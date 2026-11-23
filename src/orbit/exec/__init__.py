"""orbit-exec: the executor that may ask the wrapper to change a scheduler.

Runs on the admin host of a cell as the unix user ``orbit-exec``. Its only privilege is one
sudoers rule for /usr/local/sbin/orbit-run.

For each approved plan it pulls from the server it checks, in this order: the mode and the
acknowledgement switch in its own config, the plan hash against the approved hash, the cell,
the expiry, the operator's signature, live scheduler state against the state the plan
expects, and the share of each partition the plan touches. Any failed check is a recorded
refusal with a reason code. Only then does it call the wrapper.

Rules for this package:

- Standard library and orbit.core only. tests/test_import_rules.py enforces it.
- The mode is read from /etc/orbit/exec.toml on this host. The server cannot set it.
- It never builds a scheduler command line itself. It passes the approval to the wrapper,
  which verifies everything again.

Built on Day 6 of docs/BUILD_PLAN.md. Reason codes are listed in docs/DATA_CONTRACTS.md.
"""
