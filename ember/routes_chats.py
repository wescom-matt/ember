"""Recently deleted chats, and saving a chat as a file."""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any

from fastapi import APIRouter, FastAPI, HTTPException, Request, Response

from ember import config, trash
from ember.db import connect
from ember.deps import User, _db, _own_conversation

CHATS = APIRouter()
GONE = "that chat is not in Recently deleted"


@CHATS.get("/api/deleted-chats")
def deleted_chats(user: User, request: Request) -> dict[str, Any]:
    with connect(_db(request)) as conn:
        return {"chats": trash.listing(conn, user["id"]), "keep_days": trash.KEEP_DAYS}


@CHATS.post("/api/deleted-chats/{conv_id}/restore")
def restore_chat(conv_id: int, user: User, request: Request) -> dict[str, bool]:
    with connect(_db(request)) as conn:
        if not trash.restore(conn, user["id"], conv_id):
            raise HTTPException(status_code=404, detail=GONE)
    return {"ok": True}


@CHATS.delete("/api/deleted-chats/{conv_id}")
def erase_chat(conv_id: int, user: User, request: Request) -> dict[str, bool]:
    with connect(_db(request)) as conn:
        if not trash.erase(conn, request.app.state.settings.data_dir, user["id"], conv_id):
            raise HTTPException(status_code=404, detail=GONE)
    return {"ok": True}


@CHATS.get("/api/conversations/{conv_id}/export")
def export_chat(conv_id: int, user: User, request: Request) -> Response:
    with connect(_db(request)) as conn:
        conv = _own_conversation(conn, conv_id, user["id"])
        rows = conn.execute(
            "SELECT role, content, sources, model, created_at FROM messages "
            "WHERE conversation_id = ? ORDER BY id LIMIT ?",
            (conv_id, config.MAX_MESSAGES_PER_CONVERSATION),
        ).fetchall()
    slug = re.sub(r"[^a-z0-9]+", "-", str(conv["title"]).lower())[:50].strip("-") or "chat"
    return Response(
        _as_markdown(str(conv["title"]), [dict(r) for r in rows]), media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="ember-{slug}.md"'},
    )


def _as_markdown(title: str, rows: list[dict[str, Any]]) -> str:
    parts = [f"# {title}", f"Saved from Ember on {datetime.now():%Y-%m-%d %H:%M}"]
    for row in rows:
        at = f"{datetime.fromtimestamp(int(row['created_at'])):%Y-%m-%d %H:%M}"
        model = f" ({row['model']})" if row["role"] == "assistant" and row["model"] else ""
        parts.append(f"## {'You' if row['role'] == 'user' else 'Ember' + model}, {at}\n\n{row['content']}")
        names = [f"{s.get('title', '')} ({s.get('source', '')})" for s in json.loads(row["sources"] or "[]")]
        if names:
            parts.append("Sources: " + "; ".join(names))
    return "\n\n".join(parts) + "\n"


def register_chat_extras(app: FastAPI) -> None:
    app.include_router(CHATS)
