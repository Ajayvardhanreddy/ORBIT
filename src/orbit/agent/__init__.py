"""orbit-agent: the read-only collector that runs next to a scheduler.

Runs on the admin host of a cell as the unix user ``orbit``. It has no sudo rule and no
scheduler admin right, and a test proves that ``scontrol update`` fails for that user.

What it does:

- Runs the scheduler's own client commands with JSON output, in one batched poll.
- Reads forwarded syslog, hashes scheduler config files, and probes nodes through a
  forced-command SSH key that can run one fixed script.
- Gives each record its id at observation time, pushes batches to orbit-server, and spools
  to disk when the server is down. Replay cannot create duplicates.

Rules for this package:

- Standard library and orbit.core only. tests/test_import_rules.py enforces it.
- No code path writes to the scheduler. There is no function here that could.
- Scheduler specifics live behind the SchedulerAdapter interface, one module per scheduler.

Planned files: adapters/base.py, adapters/slurm.py, adapters/lsf.py, collectors/recorder.py,
collectors/journal.py, collectors/confwatch.py, collectors/accounting.py,
collectors/nodeprobe.py, spool.py, client.py. Built on Day 2 of docs/BUILD_PLAN.md. LSF on
Days 9 to 11.
"""
