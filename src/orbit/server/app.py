"""The HTTP API, version 1: the evidence part (docs/DATA_CONTRACTS.md section 7).

Built so far: ``/healthz``, evidence ingest, heartbeat, the cell list, timeline, one record
and export. Investigations, plans and the console are not built yet.

Every route but ``/healthz`` checks a bearer token and its role. Agents and executors write to
their own cell only. Nothing here connects to a cell: agents and executors connect to it.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from orbit.core.evidence import KINDS, SUBJECT_TYPES
from orbit.server.auth import Identity, TokenBook
from orbit.store import Store, StoreError

MAX_BATCH = 1000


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
