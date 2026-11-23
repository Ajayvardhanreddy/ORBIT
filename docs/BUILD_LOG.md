# Build log

One entry per working session, newest last. Keep entries short and factual. Write what
passed, what did not, what the lab showed that the docs did not expect, and what comes next.
Numbers appear here only with the path of the run artifact they come from.

Entry format:

```
## YYYY-MM-DD, Day N: one-line summary

Passed:
- acceptance check, and how it was shown

Not passed:
- acceptance check, and what happened instead

Seen on the lab:
- anything that differs from the docs, with where it was recorded

Next:
- the first thing to do in the next session
```

The session-start hook prints the last entry, so a new session begins where the last one
stopped.

## 2026-11-22, before Day 0: design and handoff

Passed:
- The design is written: `ARCHITECTURE.md`, `DATA_CONTRACTS.md`, `FAULT_LAB.md`, `BUILD_PLAN.md`.
- `orbit.core` (ids, canonical JSON, SSH signature calls) and the `orbit` command skeleton
  exist with tests. `make check` passes.
- The SSH signature flow was tested with OpenSSH 9.9p2 and a throwaway key.

Not passed:
- Nothing else is built. No collector, no server, no rule, no fault case, no result.

Seen on the lab:
- The lab has not been touched in this revision. Every scheduler state and reason string in
  the docs is an expectation to confirm.

Next:
- Day 0 of `BUILD_PLAN.md`: repository, tools, `make setup`, `make check`, `orbit doctor`,
  the approval key, the AWS budget alarm, and the LSF download.
