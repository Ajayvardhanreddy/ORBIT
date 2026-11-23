"""Turns a verdict into a frozen plan, or says why no plan applies.

The planner matches a verdict to a reviewed playbook, evaluates the playbook's preconditions
against evidence, and freezes a plan: scope, excluded nodes with reasons, preconditions with
evidence ids, the action, the inverse action, the state the executor must still find, and
the SHA-256 of the canonical JSON.

The planner writes documents. It never runs anything. Built on Day 6 of docs/BUILD_PLAN.md.
"""
