"""Raw mode: what was typed goes to the model, and what the model says comes back. Nothing of Ember's in between.

No rules, cards, library, lanes, notes, records or safety checks, and no emergency button. It is the way out when Ember
keeps reading a question wrong. The model sees only the raw part of the chat, because a card that came up by mistake
earlier would pull its answers the wrong way.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Iterator
from typing import Any

from ember import config, images
from ember.chat import Turn, _attach_turn_images, _event, _stream_reply
from ember.db import connect, now
from ember.gate import Cancelled

LOG = logging.getLogger("ember.raw")


def history(conn: sqlite3.Connection, conv_id: int) -> list[dict[str, Any]]:
    """The raw messages of this chat, oldest first. The newest is always whole; older ones go in while they fit."""
    rows = conn.execute(
        "SELECT id, role, content FROM messages WHERE conversation_id = ? AND raw = 1 ORDER BY id DESC LIMIT ?",
        (conv_id, config.HISTORY_MAX_TURNS * 2),
    ).fetchall()
    picked: list[dict[str, Any]] = []
    left = config.HISTORY_CHAR_BUDGET
    for row in rows:
        left -= len(row["content"])
        if picked and left < 0:
            break
        picked.append({"id": int(row["id"]), "role": row["role"], "content": row["content"]})
    picked.reverse()
    while len(picked) > 1 and picked[0]["role"] != "user":  # a talk starts with a question
        picked.pop(0)
    return picked


def run_raw(db_path: Any, ollama_url: str, turn: Turn) -> Iterator[bytes]:
    """Generator for a streaming response. Always saves what came back."""
    reply: list[str] = []
    thinking: list[str] = []
    try:
        with connect(db_path) as conn:
            messages = history(conn, turn.conversation_id)
            _attach_turn_images(conn, turn, messages)
        yield from _stream_reply(ollama_url, turn, images.strip_ids(messages), reply, thinking)
        yield _event("done")
    except Cancelled:
        yield _event("notice", text="Stopped.")
        yield _event("done")
    except RuntimeError as exc:
        LOG.warning("raw turn failed: %s", exc)
        yield _event("error", message="The model stopped with an error. Check that Ollama is running.")
    finally:
        _save(db_path, turn, "".join(reply), "".join(thinking))


def _save(db_path: Any, turn: Turn, text: str, thinking: str) -> None:
    with connect(db_path) as conn:
        at = now()
        conn.execute(
            "INSERT INTO messages(conversation_id, role, content, thinking, sources, model, created_at, raw) "
            "VALUES (?, 'assistant', ?, ?, '[]', ?, ?, 1)",
            (turn.conversation_id, text if text.strip() else "_(no reply)_", thinking, turn.model, at),
        )
        conn.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (at, turn.conversation_id))
