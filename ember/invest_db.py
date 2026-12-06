"""Database rows for Investigate. Chat passwords are not stored here.

``user_ssh_keys.secret_enc`` is an SSH private key encrypted with the vault,
the same way other saved keys are stored. ``ssh_known`` stores host key
fingerprints only.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from ember.db import now
from ember.invest_classify import AUTO_CATEGORIES
from ember.vault import Vault, VaultError


@dataclass(frozen=True)
class ChatFlags:
    write_mode: bool
    auto: frozenset[str]
    warned: bool
    invest_on: bool


def load_flags(conn: sqlite3.Connection, conv_id: int) -> ChatFlags:
    row = conn.execute(
        "SELECT invest_on, invest_write, invest_auto, cred_warned FROM conversations WHERE id = ?",
        (conv_id,),
    ).fetchone()
    if row is None:
        return ChatFlags(False, frozenset(), False, False)
    auto = frozenset(part for part in str(row["invest_auto"] or "").split(",") if part in AUTO_CATEGORIES)
    return ChatFlags(bool(row["invest_write"]), auto, bool(row["cred_warned"]), bool(row["invest_on"]))


def set_flags(conn: sqlite3.Connection, conv_id: int, enabled: bool, write_mode: bool, auto: list[str]) -> str:
    """Save the toggles. Returns the stored category list."""
    seen: list[str] = []
    for name in auto:
        if name in AUTO_CATEGORIES and name not in seen:
            seen.append(name)
    conn.execute(
        "UPDATE conversations SET invest_on = ?, invest_write = ?, invest_auto = ? WHERE id = ?",
        (int(enabled), int(write_mode), ",".join(seen), conv_id),
    )
    return ",".join(seen)


def set_warned(conn: sqlite3.Connection, conv_id: int) -> None:
    conn.execute("UPDATE conversations SET cred_warned = 1 WHERE id = ?", (conv_id,))


def save_key(conn: sqlite3.Connection, vault: Vault, user_id: int, public_key: str, private_key: str) -> None:
    conn.execute(
        "INSERT INTO user_ssh_keys(user_id, public_key, secret_enc, created_at) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(user_id) DO UPDATE SET public_key = excluded.public_key, "
        "secret_enc = excluded.secret_enc, created_at = excluded.created_at",
        (user_id, public_key[:2000], vault.encrypt(private_key), now()),
    )


def load_key(conn: sqlite3.Connection, vault: Vault, user_id: int) -> tuple[str, str]:
    """Return ``(public_key, private_key)``. The private key is empty when it cannot be read."""
    row = conn.execute(
        "SELECT public_key, secret_enc FROM user_ssh_keys WHERE user_id = ?", (user_id,),
    ).fetchone()
    if row is None:
        return "", ""
    public = str(row["public_key"])
    try:
        return public, vault.decrypt(str(row["secret_enc"]))
    except VaultError:
        return public, ""


def load_fp(conn: sqlite3.Connection, user_id: int, host: str, port: int) -> str:
    row = conn.execute(
        "SELECT fingerprint FROM ssh_known WHERE user_id = ? AND host = ? AND port = ?",
        (user_id, host, port),
    ).fetchone()
    return str(row["fingerprint"]) if row else ""


def save_fp(conn: sqlite3.Connection, user_id: int, host: str, port: int, fingerprint: str) -> None:
    if not fingerprint:
        return
    conn.execute(
        "INSERT INTO ssh_known(user_id, host, port, fingerprint) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(user_id, host, port) DO NOTHING",
        (user_id, host, port, fingerprint[:200]),
    )


def clear_fp(conn: sqlite3.Connection, user_id: int, host: str, port: int) -> bool:
    cur = conn.execute(
        "DELETE FROM ssh_known WHERE user_id = ? AND host = ? AND port = ?",
        (user_id, host, port),
    )
    return cur.rowcount > 0
