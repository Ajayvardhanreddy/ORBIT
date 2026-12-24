"""Shared building blocks: ids, canonical JSON, hashing and SSH signature calls.

Rules for this package:

- Standard library only. The agent and the executor import it on a scheduler admin host.
- No input or output besides what a function is asked to do. No network, no database.
- Every function here is covered by a test that needs no cluster.

``evidence`` builds and checks evidence records. Verdict, plan and approval types are not
built yet. Their shapes are fixed in docs/DATA_CONTRACTS.md and in schemas/.
"""
