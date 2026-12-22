"""Pick which saved computer a chat turn should use.

Auto mode reads the user's words. A pin from the host pill always wins.
Printers are never command targets. Implicit local P1 is used when no local
target row exists.
"""

from __future__ import annotations

import re
import sqlite3
from typing import Any

from ember.runner import TargetSpec
from ember.targets import list_targets

LOCAL_LABEL = "P1 (local)"
LOCAL_ALIASES = ("p1", "local", "this computer", "this machine", "the p1", "thinkpad")
_WORD = re.compile(r"[a-z0-9][a-z0-9._-]{0,39}")


def implicit_local() -> TargetSpec:
    return TargetSpec(0, LOCAL_LABEL, "local", "", 22, "", "linux", "")


def command_targets(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Enabled local and SSH targets, with a display label for the host pill."""
    out: list[dict[str, Any]] = []
    seen_local = False
    for item in list_targets(conn, enabled_only=True):
        if item["kind"] == "printer":
            continue
        label = LOCAL_LABEL if item["kind"] == "local" else str(item["name"])
        out.append({**item, "label": label})
        if item["kind"] == "local":
            seen_local = True
    if not seen_local:
        out.insert(0, {"id": 0, "name": LOCAL_LABEL, "kind": "local", "os": "linux",
                       "host": "", "roles": "general", "label": LOCAL_LABEL})
    return out


def pill_choices(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    choices = [{"id": "auto", "label": "Auto"}]
    for item in command_targets(conn):
        choices.append({"id": str(item["id"]), "label": item["label"], "kind": item["kind"]})
    return choices


def normalize_pin(raw: str, targets: list[dict[str, Any]]) -> str:
    pin = (raw or "auto").strip().lower()[:40]
    if pin in ("", "auto"):
        return "auto"
    ids = {str(item["id"]) for item in targets}
    if pin in ids:
        return pin
    for item in targets:
        if pin == str(item["name"]).lower() or pin == str(item["label"]).lower():
            return str(item["id"])
    if pin in ("local", "p1", "0"):
        local = next((item for item in targets if item["kind"] == "local"), None)
        return str(local["id"]) if local else "0"
    return "auto"


def pick(
    conn: sqlite3.Connection, pin: str, question: str, fallback_id: int | None = None,
) -> tuple[int, str, str]:
    """Return (target_id, label, pin_used). target_id 0 means implicit local P1."""
    targets = command_targets(conn)
    used = normalize_pin(pin, targets)
    if used != "auto":
        chosen = _by_id(targets, int(used))
        if chosen is not None:
            return int(chosen["id"]), str(chosen["label"]), used
        used = "auto"
    named = _from_question(question, targets)
    if named is not None:
        return int(named["id"]), str(named["label"]), "auto"
    if fallback_id:
        chosen = _by_id(targets, fallback_id)
        if chosen is not None:
            return int(chosen["id"]), str(chosen["label"]), "auto"
    local = next((item for item in targets if item["kind"] == "local"), targets[0])
    return int(local["id"]), str(local["label"]), "auto"


def resolve_on(conn: sqlite3.Connection, on: str, chat_target_id: int, hosts: dict[str, int]) -> int:
    """Map a tool 'on' value to a target id. Raises ValueError for the model."""
    key = (on or "chat").strip().lower()
    if key in ("", "chat"):
        return chat_target_id
    if key in ("radio", "build"):
        target_id = hosts.get(key, 0)
        if not target_id:
            raise ValueError(f"no {key} host is set; ask the user to pick one")
        return target_id
    targets = command_targets(conn)
    if key in ("local", "p1", "this computer"):
        local = next((item for item in targets if item["kind"] == "local"), None)
        return int(local["id"]) if local else 0
    for item in targets:
        if key == str(item["name"]).lower() or key == str(item["label"]).lower():
            return int(item["id"])
        if key == str(item["id"]):
            return int(item["id"])
    raise ValueError(f"unknown computer '{on[:40]}'")


def _by_id(targets: list[dict[str, Any]], target_id: int) -> dict[str, Any] | None:
    for item in targets:
        if int(item["id"]) == target_id:
            return item
    return None


def _from_question(question: str, targets: list[dict[str, Any]]) -> dict[str, Any] | None:
    text = (question or "").lower()
    words = set(_WORD.findall(text))
    hits: list[dict[str, Any]] = []
    for item in targets:
        name = str(item["name"]).lower()
        label = str(item["label"]).lower()
        if name and name in text:
            hits.append(item)
            continue
        if label and label in text:
            hits.append(item)
            continue
        token = name.replace(" ", "")
        if token and token in words:
            hits.append(item)
    if any(alias in text for alias in LOCAL_ALIASES):
        local = next((item for item in targets if item["kind"] == "local"), None)
        if local is not None and local not in hits:
            hits.append(local)
    if len(hits) == 1:
        return hits[0]
    return None
