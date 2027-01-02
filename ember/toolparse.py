"""Forgiving tool-call parsing for small local models."""

from __future__ import annotations

import ast
import json
import re
from typing import Any

TOOL_NAMES = ("run_command", "write_file", "edit_file", "update_notes", "printer")
RETRY_HINT = (
    "That tool call was not valid JSON. Reply with one tool call only: "
    'run_command with {"command":"...","reason":"..."} and nothing extra.'
)
DROPPED_NOTICE = "_(dropped a malformed tool call; no command was run)_"
_JSON_OBJ = re.compile(r"\{.*\}", re.DOTALL)
_WRITE_NAME = re.compile(r'"name"\s*:\s*"write_file"')
_PATH = re.compile(r'"path"\s*:\s*"([^"\\\n]{1,300})"')
_BODY = re.compile(
    r'"content"\s*:\s*"(.*?)"\s*(?:,\s*"(?:path|reason|on)"\s*:\s*"[^"\n]{0,300}"\s*){0,3}\}[\s}]*$', re.DOTALL)
_TOOL_NAME = re.compile(r'"(?:name|tool)"\s*:\s*"(?:' + "|".join(TOOL_NAMES) + r')"')
_FENCED = re.compile(r"^```[\w+-]*[ \t]*\n(.*?)^```[ \t]*$", re.DOTALL | re.MULTILINE)
_BARE_QUOTE = re.compile(r'(?<!\\)"')
_MAX_SCAN = 80_000
_MAX_UNMATCHED = 200  # opening braces with no end; past this the rest is kept as it is


def parse_call(call: Any) -> tuple[str, dict[str, Any], str]:
    """Return (name, args, error). error is empty on success."""
    fn = call.get("function") if isinstance(call, dict) else None
    if not isinstance(fn, dict):
        return "", {}, RETRY_HINT
    name = str(fn.get("name") or "").strip()
    if name not in TOOL_NAMES:
        return "", {}, f"unknown tool '{name[:40]}'. Use run_command."
    args, err = _args(_raw_args(fn))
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
    except (json.JSONDecodeError, RecursionError):
        return _loose_write(match.group(0))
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
    raw_args = _pick_args(data)
    parsed_args: dict[str, Any] = raw_args if isinstance(raw_args, dict) else data
    return [{"function": {"name": name, "arguments": parsed_args}}]


_WRITTEN = re.compile(r"(?:^|(?<=\n))[ \t]*`{0,3}[ \t]*(run_command)\(")
MAX_WRITTEN_CHARS = 8_000


def written_call(text: str) -> tuple[dict[str, Any] | None, str]:
    """(call, the text without it) for a call written out as `run_command(command="...")` on a line of its own.

    A 26B wrote its calls this way four times in a row. Nothing ran, and the user asked whether it was stuck.
    """
    found = _WRITTEN.search(text or "")
    if not found:
        return None, text
    start = found.start(1)
    end = _close_paren(text, found.end() - 1)
    if end < 0:
        return None, text
    args = _keywords(text[start:end + 1])
    if not args.get("command"):
        return None, text
    before, after = text[:found.start()].rstrip(), text[end + 1:].lstrip("` \t\n")
    left = "\n\n".join(part for part in (before, after) if part)
    return {"function": {"name": found.group(1), "arguments": args}}, left


def _keywords(source: str) -> dict[str, Any]:
    """The plain text values in a written call. Nothing in it is ever evaluated."""
    try:
        tree = ast.parse(source, mode="eval").body
    except (SyntaxError, ValueError, MemoryError, RecursionError):
        return {}
    if not isinstance(tree, ast.Call) or tree.args:
        return {}
    return {str(k.arg): k.value.value for k in tree.keywords
            if isinstance(k.value, ast.Constant) and isinstance(k.value.value, str)}


def _close_paren(text: str, start: int) -> int:
    """Where the bracket at `start` closes, leaving quoted text alone; -1 when it does not."""
    depth, quote, skip = 0, "", False
    for i in range(start, min(len(text), start + MAX_WRITTEN_CHARS)):
        char = text[i]
        if skip:
            skip = False
        elif char == "\\":
            skip = True
        elif quote:
            quote = "" if char == quote else quote
        elif char in "\"'":
            quote = char
        elif char in "()":
            depth += 1 if char == "(" else -1
            if depth == 0:
                return i
    return -1


def file_text(reply: str) -> str:
    """The text for a file: what is inside the one code block, or the whole reply."""
    blocks = _FENCED.findall(reply or "")
    body = blocks[0] if len(blocks) == 1 else (reply or "")
    return body.strip() + "\n" if body.strip() else ""


def names_a_tool(text: str) -> bool:
    return bool(_TOOL_NAME.search(text[:400]))


def _loose_write(blob: str) -> list[dict[str, Any]]:
    """A write_file call whose only fault is a bare quote inside the text. The user still sees the
    whole file and has to approve it."""
    path, body = _PATH.search(blob), _BODY.search(blob)
    if len(blob) > _MAX_SCAN or not _WRITE_NAME.search(blob) or path is None or body is None:
        return []
    try:
        text = json.loads('"' + _BARE_QUOTE.sub(r'\"', body.group(1)) + '"', strict=False)
    except json.JSONDecodeError:
        return []
    return [{"function": {"name": "write_file", "arguments": {"path": path.group(1), "content": text}}}]


def strip_tool_blobs(text: str) -> tuple[str, bool]:
    """Remove raw tool-call JSON for known tools. Returns (cleaned, dropped)."""
    raw = text or ""
    if len(raw) > _MAX_SCAN:
        raw = raw[:_MAX_SCAN]
    out: list[str] = []
    dropped = False
    i = 0
    n = len(raw)
    unmatched = 0
    while i < n and unmatched < _MAX_UNMATCHED:
        if raw[i] != "{":
            out.append(raw[i])
            i += 1
            continue
        end = _match_brace(raw, i)
        if end < 0:
            unmatched += 1
            out.append(raw[i])
            i += 1
            continue
        blob = raw[i : end + 1]
        if _is_tool_blob(blob):
            dropped = True
            i = end + 1
            continue
        out.append(blob)
        i = end + 1
    out.append(raw[i:])
    cleaned = _strip_empty_fences("".join(out)).strip()
    return cleaned, dropped


# Small models sometimes copy Ember's own notes onto the end of an answer.
_NOTES_LEAK = re.compile(r"^\W*Task scratchpad\W*$", re.I | re.M)


def saved_reply(text: str) -> str:
    """Clean a saved assistant message so broken tool JSON cannot poison later turns."""
    cleaned, dropped = strip_tool_blobs(text)
    cleaned = _NOTES_LEAK.split(cleaned, maxsplit=1)[0].rstrip() or cleaned
    if cleaned:
        return cleaned
    if dropped:
        return DROPPED_NOTICE
    return (text or "").strip()


def _raw_args(fn: dict[str, Any]) -> Any:
    if "arguments" in fn and fn.get("arguments") not in (None, ""):
        return fn.get("arguments")
    if "parameters" in fn:
        return fn.get("parameters")
    return fn.get("arguments")


def _pick_args(data: dict[str, Any]) -> Any:
    if isinstance(data.get("arguments"), (dict, str)):
        return data.get("arguments")
    if isinstance(data.get("parameters"), (dict, str)):
        return data.get("parameters")
    return data.get("arguments")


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
    except (json.JSONDecodeError, RecursionError):
        fixed = _soften(text)
        try:
            data = json.loads(fixed)
        except (json.JSONDecodeError, RecursionError):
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


def _match_brace(text: str, start: int) -> int:
    depth = 0
    in_str = False
    escape = False
    limit = min(len(text), start + 8_000)
    for i in range(start, limit):
        ch = text[i]
        if in_str:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i
    return -1


def _is_tool_blob(blob: str) -> bool:
    try:
        data = json.loads(blob)
    except (json.JSONDecodeError, RecursionError):
        return False
    if not isinstance(data, dict):
        return False
    name = str(data.get("name") or "")
    if name not in TOOL_NAMES:
        fn = data.get("function")
        name = str(fn.get("name") or "") if isinstance(fn, dict) else ""
    if name not in TOOL_NAMES:
        return False
    return "arguments" in data or "parameters" in data or "function" in data


def _strip_empty_fences(text: str) -> str:
    return re.sub(r"```(?:json)?\s*```", "", text, flags=re.IGNORECASE)
