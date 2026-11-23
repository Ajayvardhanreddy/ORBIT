"""Reviewed playbooks. Each one is a short module with preconditions and refusal rules.

v0.1 has exactly one: resume_after_health_recovery. It applies when a node was taken out
of service by the health check, the note starts with ``[HC]``, every note segment is a known
check, the failing check has passed K times in a row since its last failure, and the node
answers. It refuses a person's drain, a flapping check, and any plan that would touch more
than half of a partition.

Adding a playbook or a new action is a design change: it needs an entry in
docs/DECISIONS.md and the owner's approval before any code. Built on Day 6.
"""
