"""The evidence store: one SQLite file, written by one process.

- The evidence table accepts inserts only. Triggers reject UPDATE and DELETE, and a test
  proves it.
- Documents derived from evidence (investigations, verdicts, plans, approvals, actions,
  verifications) are immutable once written. A plan changes state by appending a row.
- Reads go through typed query functions. Rules and model tools never write SQL.
- A time window can be exported as JSON lines and replayed into an empty store, so every
  rule test runs with no cluster.

The Store interface is small on purpose, so Postgres can replace SQLite later without
touching the rules. Built on Day 2 of docs/BUILD_PLAN.md.
"""
