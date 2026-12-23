"""Collectors: each turns what an adapter or a log shows into evidence records.

A collector records what it saw, not what it concludes. It writes a record when something
changed, with the value before and after, except the health check, where every run counts.
When it cannot run its command it writes ``collector.gap``: silence is not "fine".
"""
