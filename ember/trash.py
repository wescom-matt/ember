"""Deleted chats stay recoverable for a while. Replaced messages do not."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from ember import images
from ember.db import now

KEEP_DAYS = 30
MAX_LISTED = 300
PURGE_BATCH = 200


def put(conn: sqlite3.Connection, conv_id: int) -> None:
    conn.execute("UPDATE conversations SET deleted_at = ? WHERE id = ?", (now(), conv_id))


def listing(conn: sqlite3.Connection, user_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT id, title, deleted_at FROM conversations WHERE user_id = ? AND deleted_at > 0 "
        "ORDER BY deleted_at DESC LIMIT ?", (user_id, MAX_LISTED),
    ).fetchall()
    return [
        {"id": int(r["id"]), "title": str(r["title"]),
         "days_left": max(0, KEEP_DAYS - (now() - int(r["deleted_at"])) // 86_400)}
        for r in rows
    ]


def restore(conn: sqlite3.Connection, user_id: int, conv_id: int) -> bool:
    cur = conn.execute(
        "UPDATE conversations SET deleted_at = 0 WHERE id = ? AND user_id = ? AND deleted_at > 0", (conv_id, user_id)
    )
    return cur.rowcount == 1


def erase(conn: sqlite3.Connection, data_dir: Path, user_id: int, conv_id: int) -> bool:
    """Remove a chat that is already in the trash, for good."""
    found = conn.execute(
        "SELECT 1 FROM conversations WHERE id = ? AND user_id = ? AND deleted_at > 0", (conv_id, user_id)
    ).fetchone()
    if found is None:
        return False
    _remove(conn, data_dir, conv_id)
    return True


def purge(conn: sqlite3.Connection, data_dir: Path) -> int:
    """Remove chats deleted more than KEEP_DAYS ago, a batch at a time."""
    rows = conn.execute(
        "SELECT id FROM conversations WHERE deleted_at > 0 AND deleted_at < ? ORDER BY deleted_at LIMIT ?",
        (now() - KEEP_DAYS * 86_400, PURGE_BATCH),
    ).fetchall()
    for row in rows:
        _remove(conn, data_dir, int(row["id"]))
    return len(rows)


def _remove(conn: sqlite3.Connection, data_dir: Path, conv_id: int) -> None:
    images.delete_conversation_files(conn, data_dir, conv_id)
    conn.execute("DELETE FROM conversations WHERE id = ?", (conv_id,))


def user_message(conn: sqlite3.Connection, conv_id: int, message_id: int) -> bool:
    row = conn.execute(
        "SELECT 1 FROM messages WHERE id = ? AND conversation_id = ? AND role = 'user'", (message_id, conv_id)
    ).fetchone()
    return row is not None


def rewind(conn: sqlite3.Connection, data_dir: Path, conv_id: int, message_id: int) -> None:
    """Drop a message and everything after it. Commands that ran stay in the audit log."""
    images.delete_conversation_files(conn, data_dir, conv_id, message_id)
    conn.execute(
        "UPDATE actions SET status = 'expired', context = '' "
        "WHERE conversation_id = ? AND after_message_id >= ? AND status = 'pending'", (conv_id, message_id),
    )
    conn.execute(
        "UPDATE actions SET conversation_id = NULL WHERE conversation_id = ? AND after_message_id >= ?",
        (conv_id, message_id),
    )
    conn.execute("DELETE FROM messages WHERE conversation_id = ? AND id >= ?", (conv_id, message_id))
    # The running summary and scratchpad may repeat what was just removed.
    conn.execute(
        "UPDATE conversations SET summary = '', summary_upto = 0 WHERE id = ? AND summary_upto >= ?",
        (conv_id, message_id),
    )
    conn.execute("DELETE FROM task_state WHERE conversation_id = ?", (conv_id,))
