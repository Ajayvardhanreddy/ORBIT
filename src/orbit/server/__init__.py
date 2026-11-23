"""orbit-server: the HTTP API, the investigations and the read-only console.

Runs in a container on its own host. It holds the evidence store, the rules engine, the
optional model stage, the validator, the planner and the verifier.

What it must never hold: a scheduler credential, a key that can approve, or a network path
into the farm. Agents and executors connect to it. It connects to nothing in a cell.

Rules for this package:

- Third-party code is allowed here and only here: FastAPI, uvicorn, Jinja2, httpx.
- Every route checks a bearer token and its role: agent, exec, operator or viewer.
- Console routes are GET only. No page offers a control that changes state.

Built from Day 2 of docs/BUILD_PLAN.md onward. The API is listed in docs/DATA_CONTRACTS.md.
"""
