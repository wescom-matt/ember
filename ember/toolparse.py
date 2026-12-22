"""Forgiving tool-call parsing for small local models."""

from __future__ import annotations

import json
import re
from typing import Any

TOOL_NAMES = ("run_command", "write_file", "edit_file", "update_notes", "printer")
RETRY_HINT = (
    "That tool call was not valid JSON. Reply with one tool call only: "
    'run_command with {"command":"...","reason":"..."} and nothing extra.'
)
_JSON_OBJ = re.compile(r"\{.*\}", re.DOTALL)


def parse_call(call: Any) -> tuple[str, dict[str, Any], str]:
    """Return (name, args, error). error is empty on success."""
    fn = call.get("function") if isinstance(call, dict) else None
    if not isinstance(fn, dict):
        return "", {}, RETRY_HINT
    name = str(fn.get("name") or "").strip()
    if name not in TOOL_NAMES:
        return "", {}, f"unknown tool '{name[:40]}'. Use run_command."
    args, err = _args(fn.get("arguments"))
    if err:
        return name, {}, err
    return name, args, ""


def calls_from_text(text: str) -> list[dict[str, Any]]:
    """Recover a tool call a 9B model wrote as JSON in the reply body."""
    raw = (text or "").strip()
    if not raw:
        return []
    blob = raw
    if blob.startswith("```"):
        blob = blob.strip("`")
        if blob.lower().startswith("json"):
            blob = blob[4:]
    match = _JSON_OBJ.search(blob)
    if match is None:
        return []
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return []
    if not isinstance(data, dict):
        return []
    if "function" in data:
        name, args, err = parse_call(data)
        return [] if err or not name else [{"function": {"name": name, "arguments": args}}]
    name = str(data.get("name") or data.get("tool") or "")
    if name not in TOOL_NAMES and data.get("command"):
        name = "run_command"
    if name not in TOOL_NAMES:
        return []
    raw_args = data.get("arguments")
    parsed_args: dict[str, Any] = raw_args if isinstance(raw_args, dict) else data
    return [{"function": {"name": name, "arguments": parsed_args}}]


def _args(raw: Any) -> tuple[dict[str, Any], str]:
    if isinstance(raw, dict):
        return raw, ""
    if raw is None or raw == "":
        return {}, ""
    if not isinstance(raw, str):
        return {}, RETRY_HINT
    text = raw.strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        fixed = _soften(text)
        try:
            data = json.loads(fixed)
        except json.JSONDecodeError:
            return {}, RETRY_HINT
    if not isinstance(data, dict):
        return {}, RETRY_HINT
    return data, ""


def _soften(text: str) -> str:
    """Fix a few common 9B JSON slips: trailing commas and single quotes."""
    out = text.strip().rstrip(",")
    if out.startswith("{") and "'" in out and '"' not in out:
        out = out.replace("'", '"')
    return re.sub(r",\s*}", "}", re.sub(r",\s*]", "]", out))
