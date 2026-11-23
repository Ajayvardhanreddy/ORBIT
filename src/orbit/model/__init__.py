"""The optional model stage. It adds evidence and wording. It never decides.

The rules verdict is stored before this stage runs. The model receives that verdict and a
fixed set of read-only tools over the evidence store. It has no shell and no scheduler tool.
It returns structured JSON: extra claims with evidence ids, hypotheses and explanation text.

acceptor.py is deterministic code that decides what is kept. The model cannot change a
verdict, cannot turn ``ambiguous`` or ``unattributed`` into a cause, and cannot name an
action. Output that arrives after the deadline is discarded.

One client interface, two backends: an OpenAI-compatible endpoint and the Anthropic API.
The model name, base URL and key file come from config. Nothing is hard-coded, and with no
key configured the stage is skipped. Read the provider's current API reference before
writing a client.

Built on Day 5 of docs/BUILD_PLAN.md.
"""
