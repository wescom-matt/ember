"""Per-user durable notes kept in SQLite. Never stores passwords or keys."""

from __future__ import annotations

import sqlite3
from typing import Any

from ember import config, credmem
from ember.db import now

MAX_TITLE = 80
MAX_BODY = 400
MAX_ITEMS = 40
MAX_PROMPT_CHARS = 1_200
_SECRET_MARKERS = ("password", "passwd", "passphrase", "secret", "api_key", "private key", "token")


def _fitting(conn: sqlite3.Connection, user_id: int, max_chars: int) -> tuple[list[str], int]:
    """(lines that fit, oldest first; how many notes did not)."""
    rows = conn.execute(
        "SELECT title, body FROM user_memory WHERE user_id = ? ORDER BY id LIMIT ?",
        (user_id, MAX_ITEMS),
    ).fetchall()
    lines = ["Saved facts about this setup (local notes, not secrets):"]
    used = len(lines[0])
    for row in rows:
        line = f"- {row['title']}: {row['body']}"
        if used + len(line) + 1 > max_chars:
            break
        lines.append(line)
        used += len(line) + 1
    return lines, len(rows) - (len(lines) - 1)


def prompt_text(conn: sqlite3.Connection, user_id: int, max_chars: int = MAX_PROMPT_CHARS) -> str:
    """Short facts for the system prompt. Empty when the user has none."""
    lines, _ = _fitting(conn, user_id, max_chars)
    return "\n".join(lines) if len(lines) > 1 else ""


def _owner(conn: sqlite3.Connection, conversation_id: int) -> int | None:
    row = conn.execute("SELECT user_id FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
    return None if row is None else int(row["user_id"])


def for_conversation(conn: sqlite3.Connection, conversation_id: int, max_chars: int = MAX_PROMPT_CHARS) -> str:
    owner = _owner(conn, conversation_id)
    return "" if owner is None else prompt_text(conn, owner, max_chars)


def left_out(conn: sqlite3.Connection, conversation_id: int, max_chars: int) -> int:
    owner = _owner(conn, conversation_id)
    return 0 if owner is None else _fitting(conn, owner, max_chars)[1]


def list_items(conn: sqlite3.Connection, user_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT id, title, body, created_at, updated_at FROM user_memory WHERE user_id = ? "
        "ORDER BY id LIMIT ?",
        (user_id, MAX_ITEMS),
    ).fetchall()
    return [dict(r) for r in rows]


def add_item(conn: sqlite3.Connection, user_id: int, title: str, body: str) -> dict[str, Any]:
    clean_title, clean_body = _clean(title, body)
    count = conn.execute("SELECT COUNT(*) FROM user_memory WHERE user_id = ?", (user_id,)).fetchone()
    if count is not None and int(count[0]) >= MAX_ITEMS:
        raise ValueError("memory is full; delete a note first")
    stamp = now()
    cur = conn.execute(
        "INSERT INTO user_memory(user_id, title, body, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
        (user_id, clean_title, clean_body, stamp, stamp),
    )
    return {"id": int(cur.lastrowid or 0), "title": clean_title, "body": clean_body,
            "created_at": stamp, "updated_at": stamp}


def update_item(conn: sqlite3.Connection, user_id: int, item_id: int, title: str, body: str) -> dict[str, Any]:
    clean_title, clean_body = _clean(title, body)
    stamp = now()
    cur = conn.execute(
        "UPDATE user_memory SET title = ?, body = ?, updated_at = ? WHERE id = ? AND user_id = ?",
        (clean_title, clean_body, stamp, item_id, user_id),
    )
    if cur.rowcount != 1:
        raise ValueError("no such memory note")
    return {"id": item_id, "title": clean_title, "body": clean_body, "updated_at": stamp}


def delete_item(conn: sqlite3.Connection, user_id: int, item_id: int) -> None:
    cur = conn.execute("DELETE FROM user_memory WHERE id = ? AND user_id = ?", (item_id, user_id))
    if cur.rowcount != 1:
        raise ValueError("no such memory note")


def _clean(title: str, body: str) -> tuple[str, str]:
    clean_title = " ".join((title or "").split())[:MAX_TITLE]
    clean_body = " ".join((body or "").split())[:MAX_BODY]
    if not clean_title or not clean_body:
        raise ValueError("title and note are required")
    _reject_secrets(clean_title)
    _reject_secrets(clean_body)
    return clean_title, clean_body


def _reject_secrets(text: str) -> None:
    scanned = credmem.scan(text)
    if scanned.found or scanned.private_key:
        raise ValueError("do not store passwords or keys in memory")
    low = text.lower()
    if any(marker in low for marker in _SECRET_MARKERS) and (":" in text or "=" in text):
        raise ValueError("do not store passwords or keys in memory")
    if len(text) > config.MAX_MESSAGE_CHARS:
        raise ValueError("note is too long")
