"""Finds the older part of a long chat that a new question is about.

Once a chat outgrows the window its older messages are only a short summary. The words are still in the database, so the
piece that shares the most words with the question is put back, word for word.
"""

from __future__ import annotations

import sqlite3

from ember.kiwix import overlap, passages, words

HEAD = "From earlier in this chat, word for word:"
MAX_MESSAGES = 400
PIECE_CHARS = 700
MAX_PIECES = 3
MIN_SHARED = 2


def _shared(terms: list[str], text: str) -> int:
    low = text.casefold()
    return sum(1 for t in terms if (t[:-1] if len(t) > 4 and t.endswith("s") else t) in low)


def older(conn: sqlite3.Connection, conv_id: int, question: str, room: int) -> str:
    """The best matching pieces of the messages that only the summary covers now, oldest first. "" when none fit."""
    terms = words(question)
    row = conn.execute("SELECT summary_upto FROM conversations WHERE id = ?", (conv_id,)).fetchone()
    upto = int(row["summary_upto"]) if row else 0
    if not upto or len(terms) < MIN_SHARED:
        return ""
    rows = conn.execute("SELECT id, role, content FROM messages WHERE conversation_id = ? AND id <= ? "
                        "ORDER BY id DESC LIMIT ?", (conv_id, upto, MAX_MESSAGES)).fetchall()
    found = [(overlap(terms, piece), int(r["id"]), str(r["role"]), piece)
             for r in rows for piece in passages(str(r["content"]), PIECE_CHARS)
             if _shared(terms, piece) >= max(MIN_SHARED, len(terms) // 2)]
    picked: list[tuple[int, str]] = []
    for _score, number, role, piece in sorted(found, key=lambda f: (-f[0], -f[1]))[:MAX_PIECES]:
        line = f"{'The user' if role == 'user' else 'You'} said: {piece}"
        if len(line) <= room:
            picked.append((number, line))
            room -= len(line)
    return "\n".join((HEAD, *(line for _, line in sorted(picked)))) if picked else ""
