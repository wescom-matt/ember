"""HTTP routes for household records."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from ember import offers, records
from ember.db import audit, connect
from ember.deps import User, _db


class RecordIn(BaseModel):
    kind: str = Field(max_length=20)
    name: str = Field(min_length=1, max_length=records.FIELDS["name"])
    aliases: str = Field(default="", max_length=records.FIELDS["aliases"])
    qty: str = Field(default="", max_length=records.FIELDS["qty"])
    location: str = Field(default="", max_length=records.FIELDS["location"])
    details: str = Field(default="", max_length=records.FIELDS["details"])
    shared: bool | None = None
    links: list[str] | None = Field(default=None, max_length=records.MAX_LINKS)


class OfferIn(BaseModel):
    decision: Literal["save", "dismiss"]
    record: RecordIn | None = None  # as corrected by the user


@contextmanager
def _safe() -> Iterator[None]:
    try:
        yield
    except records.RecordError as exc:
        code = 404 if str(exc) in ("no such record", "no such offer") else 400
        raise HTTPException(status_code=code, detail=str(exc)) from exc


def register_record_routes(app: FastAPI) -> None:
    @app.post("/api/record-offers/{offer_id}")
    def answer_offer(offer_id: int, body: OfferIn, user: User, request: Request) -> dict[str, Any]:
        with _safe(), connect(_db(request)) as conn:
            if body.decision == "dismiss":
                return offers.dismiss(conn, user["id"], offer_id)
            edited = body.record.model_dump(exclude={"links"}) if body.record else None
            return offers.save(conn, user["id"], offer_id, edited)

    @app.get("/api/records")
    def list_records(user: User, request: Request, deleted: bool = False) -> dict[str, Any]:
        with connect(_db(request)) as conn:
            return {"items": records.listing(conn, user["id"], deleted), "kinds": list(records.KINDS)}

    @app.post("/api/records")
    def add_record(body: RecordIn, user: User, request: Request) -> dict[str, Any]:
        with _safe(), connect(_db(request)) as conn:
            record_id = records.add(conn, user["id"], body.model_dump())
            audit(conn, user["id"], "record_added", f"id={record_id}")
            return records.get(conn, user["id"], record_id)

    @app.patch("/api/records/{record_id}")
    def edit_record(record_id: int, body: RecordIn, user: User, request: Request) -> dict[str, Any]:
        with _safe(), connect(_db(request)) as conn:
            records.update(conn, user["id"], record_id, body.model_dump())
            audit(conn, user["id"], "record_changed", f"id={record_id}")
            return records.get(conn, user["id"], record_id)

    @app.delete("/api/records/{record_id}")
    def drop_record(record_id: int, user: User, request: Request) -> dict[str, bool]:
        with _safe(), connect(_db(request)) as conn:
            records.delete(conn, user["id"], record_id)
            audit(conn, user["id"], "record_deleted", f"id={record_id}")
        return {"ok": True}

    @app.get("/api/records/{record_id}/history")
    def record_history(record_id: int, user: User, request: Request) -> dict[str, Any]:
        with _safe(), connect(_db(request)) as conn:
            return {"items": records.history(conn, user["id"], record_id)}

    @app.post("/api/records/{record_id}/restore/{log_id}")
    def restore_record(record_id: int, log_id: int, user: User, request: Request) -> dict[str, bool]:
        with _safe(), connect(_db(request)) as conn:
            records.restore(conn, user["id"], record_id, log_id)
            audit(conn, user["id"], "record_restored", f"id={record_id}")
        return {"ok": True}
