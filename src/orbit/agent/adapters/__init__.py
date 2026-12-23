"""Scheduler adapters: one module per scheduler, behind the interface in ``base``.

An adapter runs the scheduler's own read-only client commands and turns their output into
plain values in ORBIT's vocabulary (docs/DATA_CONTRACTS.md 2.3 and 2.4). Scheduler words
stay in ``native_state``, ``reason`` and ``raw``. No adapter has a function that writes.
"""
