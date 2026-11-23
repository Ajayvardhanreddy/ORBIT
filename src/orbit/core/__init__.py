"""Shared building blocks: ids, canonical JSON, hashing and SSH signature calls.

Rules for this package:

- Standard library only. The agent and the executor import it on a scheduler admin host.
- No input or output besides what a function is asked to do. No network, no database.
- Every function here is covered by a test that needs no cluster.

Record types (evidence, verdict, plan, approval) arrive on Day 2 of docs/BUILD_PLAN.md.
Their shapes are fixed in docs/DATA_CONTRACTS.md and in schemas/.
"""
