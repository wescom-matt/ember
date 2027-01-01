"""What this chat's commands did, for the next model turn. Secrets are scrubbed.

The newest result is kept as it came back, within the room the window allows: "give me the complete list of
hosts" was answered with half a list, because every result was cut to a couple of lines first.

What Ember found out about a command goes with it (actions.found): where a missing program really lives was
written once, for that turn only, and by the next message the model was guessing again.
"""

from __future__ import annotations

import sqlite3

from ember import budget, credmem
from ember.runner import cap, redact

MAX_NOTES_CHARS = 1100  # all of them together, at a 4k window; it grows with the window
MAX_NOTE_CHARS = 360
MAX_OUTPUT_CHARS = 300  # of an older result, which the chat has usually moved on from
NEWEST_OUTPUT_CHARS = 2_000  # of the newest, which the next question is often about
MAX_ACTIONS = 20
MAX_FOUND_CHARS = 600  # Ember's own finding about a command: where the program really is


def notes_by_message(
    conn: sqlite3.Connection, conv_id: int, after_id: int, user_id: int, window: int = 4096,
) -> dict[int, str]:
    """A line for each command, newest first, within the room this window allows."""
    rows = conn.execute(
        "SELECT after_message_id, target_name, command, kind, status, exit_code, output, found "
        "FROM actions WHERE conversation_id = ? AND after_message_id > ? "
        "ORDER BY id DESC LIMIT ?",
        (conv_id, after_id, MAX_ACTIONS),
    ).fetchall()
    secrets = _secrets(user_id, conv_id)
    room = budget.scale(MAX_NOTES_CHARS, window)
    picked: list[tuple[int, str]] = []
    used = 0
    for number, row in enumerate(rows):
        kept = budget.scale(NEWEST_OUTPUT_CHARS, window) if number == 0 else MAX_OUTPUT_CHARS
        note = _one(row, secrets, kept)
        if not note:
            continue
        if used + len(note) + 1 > room:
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


def _one(row: sqlite3.Row, secrets: list[str], kept: int = MAX_OUTPUT_CHARS) -> str:
    host = str(row["target_name"] or "host")[:40]
    kind = str(row["kind"] or "command")
    command = redact(str(row["command"] or ""), secrets)[:180]
    status = str(row["status"] or "")
    code = row["exit_code"]
    code_s = "none" if code is None else str(code)
    output = cap(redact(str(row["output"] or ""), secrets).strip(), kept)
    label = "wrote" if kind == "write_file" else "ran"
    found = str(row["found"] or "").strip()[:MAX_FOUND_CHARS]
    text = f"[ember] {host} {label} `{command}` status={status} exit={code_s}"
    if not output:
        return f"{text[:MAX_NOTE_CHARS]}\n{found}" if found else text[:MAX_NOTE_CHARS]
    # a list of hosts or drives is only readable with its lines
    lines = "\n" in output
    body = f"{text}, and it printed:\n{output}" if lines else f"{text}: {output}"[:MAX_NOTE_CHARS + kept]
    return f"{body}\n{found}" if found else body


def _secrets(user_id: int, conv_id: int) -> list[str]:
    ssh_pw, sudo_pw = credmem.snapshot(user_id, conv_id)
    return credmem.secret_values(ssh_pw, sudo_pw)
