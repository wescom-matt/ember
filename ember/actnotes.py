"""Compact recent action notes for the next model turn. Secrets are scrubbed."""

from __future__ import annotations

import sqlite3

from ember import credmem
from ember.runner import redact

MAX_NOTES_CHARS = 1100
MAX_NOTE_CHARS = 360
MAX_OUTPUT_CHARS = 300
MAX_ACTIONS = 20


def notes_by_message(
    conn: sqlite3.Connection, conv_id: int, after_id: int, user_id: int,
) -> dict[int, str]:
    rows = conn.execute(
        "SELECT after_message_id, target_name, command, kind, status, exit_code, output "
        "FROM actions WHERE conversation_id = ? AND after_message_id > ? "
        "ORDER BY id DESC LIMIT ?",
        (conv_id, after_id, MAX_ACTIONS),
    ).fetchall()
    secrets = _secrets(user_id, conv_id)
    picked: list[tuple[int, str]] = []
    used = 0
    for row in rows:
        note = _one(row, secrets)
        if not note:
            continue
        if used + len(note) + 1 > MAX_NOTES_CHARS:
            break
        picked.append((int(row["after_message_id"]), note))
        used += len(note) + 1
    grouped: dict[int, list[str]] = {}
    for msg_id, note in reversed(picked):
        grouped.setdefault(msg_id, []).append(note)
    return {mid: "\n".join(parts) for mid, parts in grouped.items()}


def attach(content: str, note: str) -> str:
    if not note:
        return content
    return f"{content}\n\n{note}"


def _one(row: sqlite3.Row, secrets: list[str]) -> str:
    host = str(row["target_name"] or "host")[:40]
    kind = str(row["kind"] or "command")
    command = redact(str(row["command"] or ""), secrets)[:180]
    status = str(row["status"] or "")
    code = row["exit_code"]
    code_s = "none" if code is None else str(code)
    output = redact(str(row["output"] or ""), secrets).replace("\n", " ")[:MAX_OUTPUT_CHARS]
    label = "wrote" if kind == "write_file" else "ran"
    text = f"[ember] {host} {label} `{command}` status={status} exit={code_s}"
    if output:
        text = f"{text}: {output}"
    return text[:MAX_NOTE_CHARS]


def _secrets(user_id: int, conv_id: int) -> list[str]:
    ssh_pw, sudo_pw = credmem.snapshot(user_id, conv_id)
    return credmem.secret_values(ssh_pw, sudo_pw)
