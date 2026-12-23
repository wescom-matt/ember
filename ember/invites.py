"""One-time codes that let someone create an account."""

from __future__ import annotations

import hashlib
import os
import secrets
import sqlite3
from typing import Any

from ember.auth import AttemptLimit
from ember.db import audit, get_setting, now, set_setting

ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O or 1/I/L to mix up
CODE_CHARS = 12
DAYS = 7
MAX_WAITING = 20
KEEP_ROWS = 200
WRONG = "That invite code is wrong, used or out of date. Ask an admin for a new one."
SLOW_DOWN = "Too many tries. Wait 15 minutes."
TRIES = AttemptLimit(10, 15 * 60, 1_000)


def required(conn: sqlite3.Connection) -> bool:
    """On unless an admin turned it off, or EMBER_SIGNUP=open is set and no admin has chosen."""
    default = "open" if os.environ.get("EMBER_SIGNUP", "").strip() == "open" else "code"
    return get_setting(conn, "signup", default) != "open"


def set_required(conn: sqlite3.Connection, admin_id: int, on: bool) -> None:
    set_setting(conn, "signup", "code" if on else "open")
    audit(conn, admin_id, "signup_mode", "invite code" if on else "open")


def _tidy(code: str) -> str:
    return "".join(ch for ch in code.upper() if ch.isalnum())


def _hash(code: str) -> str:
    return hashlib.sha256(_tidy(code).encode("utf-8")).hexdigest()


def create(conn: sqlite3.Connection, admin_id: int) -> str:
    """A new code, shown once. Only its hash is stored."""
    if len(waiting(conn)) >= MAX_WAITING:
        raise ValueError("too many unused codes; cancel one first")
    raw = "".join(secrets.choice(ALPHABET) for _ in range(CODE_CHARS))
    t = now()
    conn.execute(
        "INSERT INTO invites(code_hash, created_by, created_at, expires_at) VALUES (?, ?, ?, ?)",
        (_hash(raw), admin_id, t, t + DAYS * 86_400),
    )
    conn.execute("DELETE FROM invites WHERE id <= (SELECT MAX(id) FROM invites) - ?", (KEEP_ROWS,))
    audit(conn, admin_id, "invite_created")
    return "-".join(raw[i:i + 4] for i in range(0, CODE_CHARS, 4))


def waiting(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT id, created_at, expires_at FROM invites WHERE used_at = 0 AND expires_at > ? ORDER BY id LIMIT ?",
        (now(), MAX_WAITING),
    ).fetchall()
    return [dict(r) for r in rows]


def cancel(conn: sqlite3.Connection, admin_id: int, invite_id: int) -> bool:
    cur = conn.execute("DELETE FROM invites WHERE id = ? AND used_at = 0", (invite_id,))
    if cur.rowcount == 1:
        audit(conn, admin_id, "invite_cancelled", f"id={invite_id}")
    return cur.rowcount == 1


def valid(conn: sqlite3.Connection, code: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM invites WHERE code_hash = ? AND used_at = 0 AND expires_at > ?", (_hash(code), now())
    ).fetchone()
    return row is not None


def spend(conn: sqlite3.Connection, code: str, user_id: int) -> None:
    """Use a code up. Called in the same transaction that makes the account, so both happen or neither."""
    t = now()
    cur = conn.execute(
        "UPDATE invites SET used_at = ?, used_by = ? WHERE code_hash = ? AND used_at = 0 AND expires_at > ?",
        (t, user_id, _hash(code), t),
    )
    if cur.rowcount != 1:
        raise ValueError(WRONG)
