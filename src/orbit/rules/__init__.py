"""The rules engine: plain functions from evidence to a verdict.

Three groups: a pending job, a node out of service, a job that ended badly. Each rule
returns a verdict and claims, and every claim lists the ids of the records it rests on.
A rule also says what it ruled out and what it could not check.

Rules for this package:

- No model call, no network, no clock. A rule reads the store through typed queries and
  takes "now" as an argument, so a recorded evidence window always gives the same verdict.
- A rule fires only when every evidence kind it requires is present. Otherwise the answer
  is ``ambiguous`` or ``unattributed``, which are valid results.
- Each rule has a test built from a recorded evidence export.
- reason_code.py is the baseline diagnoser: the scheduler's reason string and nothing else.

Built on Day 4 of docs/BUILD_PLAN.md. The first rule map is in docs/ARCHITECTURE.md,
section 7. Cause codes are listed in docs/DATA_CONTRACTS.md.
"""
