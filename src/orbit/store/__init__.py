"""The evidence store: one SQLite file, written by one process.

- The evidence table accepts inserts only. Triggers reject UPDATE and DELETE, and a test
  proves it.
- Documents derived from evidence (investigations, verdicts, plans, approvals, actions,
  verifications) are immutable once written. A plan changes state by appending a row. Not
  built yet: they arrive with the rules and the planner.
- Reads go through typed query functions. Rules and model tools never write SQL.
- A time window can be exported as JSON lines and replayed into an empty store, so every
  rule test runs with no cluster.

The Store interface is small on purpose, so Postgres can replace SQLite later without
touching the rules.
"""

from __future__ import annotations

from orbit.store.sqlite import Store, StoreError

__all__ = ["Store", "StoreError"]
