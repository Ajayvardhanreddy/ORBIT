"""Renders an investigation as Markdown and as JSON.

Section order is fixed: summary, timeline, findings with citations, ruled out, not checked,
verdict, next step. Every finding carries the ids of the records it rests on. The report
also states how many claims the validator dropped and how old the newest evidence is.

Built on Day 4 of docs/BUILD_PLAN.md.
"""
