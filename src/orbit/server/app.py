"""The HTTP API, version 1: the evidence part (docs/DATA_CONTRACTS.md section 7).

Built so far: ``/healthz``, evidence ingest, heartbeat, the cell list, timeline, one record
and export. Investigations, plans and the console are not built yet.

Every route but ``/healthz`` checks a bearer token and its role. Agents and executors write to
their own cell only. Nothing here connects to a cell: agents and executors connect to it.
"""

from __future__ import annotations

import json
import time
from collections.abc import Awaitable, Callable
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from orbit.core.evidence import KINDS, SUBJECT_TYPES, check_record
from orbit.server.auth import Identity, TokenBook
from orbit.store import Store, StoreError

MAX_BATCH = 1000
# A full batch is 1000 records of at most 8 KB of raw text plus their payloads.
MAX_BODY_BYTES = 12 * 1024 * 1024
MAX_HEARTBEAT_BYTES = 16 * 1024

# Who may write which evidence, from the "Written by" column of docs/DATA_CONTRACTS.md
# section 2.2. verify.check and model.call are written by the server itself and never
# accepted over HTTP, so no token can forge a passed verification.
AGENT_KINDS = frozenset(
    {
        "node.out_of_service", "node.in_service", "job.seen", "job.state_change", "job.ended",
        "partition.changed", "health.check_run", "log.match", "config.revision",
        "accounting.node_event", "probe.node", "probe.health_check", "collector.gap",
    }
)  # fmt: skip
EXEC_KINDS = frozenset({"exec.observed", "exec.action", "exec.refusal", "collector.gap"})
SERVER_SOURCES = frozenset({"orbit.server"})
EXEC_SOURCES = frozenset({"orbit.exec"})


def writing_problems(role: str, records: list[Any]) -> list[str]:
    """Records this role may not write, one sentence each."""
    problems = []
    for number, item in enumerate(records):
        if not isinstance(item, dict):
            continue
        kind, source = item.get("kind"), item.get("source")
        if role == "agent":
            allowed = kind in AGENT_KINDS and source not in SERVER_SOURCES | EXEC_SOURCES
        else:
            allowed = kind in EXEC_KINDS and source in EXEC_SOURCES
        if not allowed:
            problems.append(
                f"record {number}: the {role} role may not write kind {kind} from source {source}"
            )
    return problems


def identity(request: Request) -> Identity:
    """The caller, from its bearer token. 401 when there is no valid token."""
    book: TokenBook = request.app.state.tokens
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    found = book.lookup(token.strip()) if scheme.lower() == "bearer" and token.strip() else None
    if found is None:
        raise HTTPException(401, "a valid bearer token is required", headers={"WWW-Authenticate": "Bearer"})
    return found


Who = Annotated[Identity, Depends(identity)]


def create_app(store: Store, book: TokenBook, clock: Callable[[], float] = time.time) -> FastAPI:
    app = FastAPI(title="orbit-server", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.tokens = book

    @app.middleware("http")
    async def limit_body(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        if request.method == "POST":
            length = request.headers.get("content-length")
            if length is None or not length.isdigit():
                return JSONResponse({"detail": "a POST needs a Content-Length"}, status_code=411)
            if int(length) > MAX_BODY_BYTES:
                return JSONResponse(
                    {"detail": f"at most {MAX_BODY_BYTES} bytes per request"}, status_code=413
                )
        return await call_next(request)

    def allow(who: Identity, roles: tuple[str, ...], cell: str | None = None) -> None:
        if who.role not in roles:
            raise HTTPException(403, f"the {who.role} role cannot do this")
        if cell is not None and who.cell is not None and who.cell != cell:
            raise HTTPException(403, f"this token belongs to cell {who.cell}")

    @app.get("/healthz")
    def healthz() -> dict[str, bool]:
        return {"ok": True}

    @app.post("/v1/cells/{cell}/evidence")
    def ingest(cell: str, body: dict[str, Any], who: Who) -> dict[str, int]:
        allow(who, ("agent", "exec"), cell)
        records = body.get("records")
        if not isinstance(records, list):
            raise HTTPException(422, {"problems": ["records: must be a list"]})
        if len(records) > MAX_BATCH:
            raise HTTPException(413, f"at most {MAX_BATCH} records per batch")
        invalid = [
            f"record {number}: " + "; ".join(found)
            for number, item in enumerate(records)
            if (found := check_record(item))
        ]
        if invalid:
            raise HTTPException(422, {"problems": invalid})
        forbidden = writing_problems(who.role, records)
        if forbidden:
            raise HTTPException(403, {"problems": forbidden})
        problems = [
            f"record {number}: cell is {item.get('cell')!r}, not {cell!r}"
            for number, item in enumerate(records)
            if isinstance(item, dict) and item.get("cell") != cell
        ]
        if problems:
            raise HTTPException(422, {"problems": problems})
        try:
            new, duplicate = store.add_evidence(records)
        except StoreError as error:
            raise HTTPException(422, {"problems": [str(error)]}) from None
        return {"new": new, "duplicate": duplicate}

    @app.post("/v1/cells/{cell}/heartbeat")
    def heartbeat(cell: str, body: dict[str, Any], who: Who) -> dict[str, bool]:
        allow(who, ("agent", "exec"), cell)
        if len(json.dumps(body)) > MAX_HEARTBEAT_BYTES:
            raise HTTPException(413, f"a heartbeat is at most {MAX_HEARTBEAT_BYTES} bytes")
        try:
            store.record_heartbeat(cell, who.role, body)
        except StoreError as error:
            raise HTTPException(422, {"problems": [str(error)]}) from None
        return {"ok": True}

    @app.get("/v1/cells")
    def cells(who: Who) -> dict[str, list[dict[str, Any]]]:
        allow(who, ("operator", "viewer"))
        now = clock()
        listed = []
        for entry in store.cells():
            newest = entry["newest_evidence_observed_at"]
            listed.append(
                {
                    "cell": entry["cell"],
                    "heartbeats": {
                        role: {"age_s": round(now - beat["received_at"], 3), "body": beat["body"]}
                        for role, beat in entry["heartbeats"].items()
                    },
                    "newest_evidence_age_s": None if newest is None else round(now - newest, 3),
                    "evidence_count": entry["evidence_count"],
                }
            )
        return {"cells": listed}

    @app.get("/v1/cells/{cell}/timeline")
    def timeline(
        cell: str,
        subject: str,
        who: Who,
        since: float | None = None,
        until: float | None = None,
        kinds: Annotated[str | None, Query()] = None,
    ) -> dict[str, list[dict[str, Any]]]:
        allow(who, ("operator", "viewer"))
        subject_type, _, subject_id = subject.partition(":")
        if subject_type not in SUBJECT_TYPES or not subject_id:
            raise HTTPException(400, "subject must be type:id, for example node:compute-01")
        kind_list = None
        if kinds:
            kind_list = [kind for kind in kinds.split(",") if kind]
            unknown = [kind for kind in kind_list if kind not in KINDS]
            if unknown:
                raise HTTPException(400, f"unknown kinds: {', '.join(unknown)}")
        records = store.timeline(cell, (subject_type, subject_id), since, until, kind_list)
        return {"records": records}

    @app.get("/v1/cells/{cell}/export")
    def export(
        cell: str, who: Who, since: float | None = None, until: float | None = None
    ) -> StreamingResponse:
        allow(who, ("operator",))
        lines = list(store.export(cell, since, until))
        return StreamingResponse((line + "\n" for line in lines), media_type="application/x-ndjson")

    @app.get("/v1/evidence/{record_id}")
    def one_record(record_id: str, who: Who) -> dict[str, Any]:
        allow(who, ("operator", "viewer"))
        found = store.get(record_id)
        if found is None:
            raise HTTPException(404, "no such record")
        return found

    return app
