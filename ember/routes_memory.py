"""HTTP routes for per-user local memory notes."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from ember import memory
from ember.db import audit, connect
from ember.deps import User, _db


class MemoryIn(BaseModel):
    title: str = Field(min_length=1, max_length=memory.MAX_TITLE)
    body: str = Field(min_length=1, max_length=memory.MAX_BODY)


def register_memory_routes(app: FastAPI) -> None:
    @app.get("/api/memory")
    def list_memory(user: User, request: Request) -> dict[str, Any]:
        with connect(_db(request)) as conn:
            return {"items": memory.list_items(conn, user["id"])}

    @app.post("/api/memory")
    def add_memory(body: MemoryIn, user: User, request: Request) -> dict[str, Any]:
        with connect(_db(request)) as conn:
            try:
                item = memory.add_item(conn, user["id"], body.title, body.body)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            audit(conn, user["id"], "memory_added", f"id={item['id']}")
        return item

    @app.patch("/api/memory/{item_id}")
    def edit_memory(item_id: int, body: MemoryIn, user: User, request: Request) -> dict[str, Any]:
        with connect(_db(request)) as conn:
            try:
                item = memory.update_item(conn, user["id"], item_id, body.title, body.body)
            except ValueError as exc:
                code = 404 if "no such" in str(exc) else 400
                raise HTTPException(status_code=code, detail=str(exc)) from exc
            audit(conn, user["id"], "memory_changed", f"id={item_id}")
        return item

    @app.delete("/api/memory/{item_id}")
    def drop_memory(item_id: int, user: User, request: Request) -> dict[str, bool]:
        with connect(_db(request)) as conn:
            try:
                memory.delete_item(conn, user["id"], item_id)
            except ValueError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            audit(conn, user["id"], "memory_deleted", f"id={item_id}")
        return {"ok": True}
