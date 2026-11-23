# The lab

Everything here exists to test ORBIT from the outside. Nothing under `src/` may import from
this folder, and a test enforces that.

| Folder | What it holds |
|---|---|
| `faults/` | One folder per fault case or trap: the scripts that inject it and the file that says what is actually wrong |
| `scorecard/` | The runner, the scorer and the report builder, and every run they have written |

The method is in [`docs/FAULT_LAB.md`](../docs/FAULT_LAB.md). Read it before adding a case or
quoting a number.

## Status

No fault case is built and no run exists. `faults/_template/` is the starting point for
Day 3 of [`docs/BUILD_PLAN.md`](../docs/BUILD_PLAN.md).

## Ground rules

- A truth file is written before any diagnoser sees its case.
- Scripts are idempotent, and every wait has a timeout.
- The harness runs on the laptop, injects over SSH as an admin user, and talks to ORBIT only
  through its public API. ORBIT never reads a truth file.
- Run artifacts are written by the runner and never edited by hand.
- Variant 3 of each family and traps t4 and t5 are held out until the full run.
