"""Per-conversation task scratchpad. Compact, rule-updated, no extra model call."""

from __future__ import annotations

import json
import re
import sqlite3
from typing import Any

from ember.db import now
from ember.followup import earlier, is_greeting, is_short_followup, leans_back

MAX_GOAL = 200
MAX_CONSTRAINTS = 200
MAX_QUESTION = 200
MAX_PLAN = 6
MAX_DECISIONS = 8
MAX_DONE = 12
MAX_ITEM = 160
MAX_RENDER = 800
MIN_GOAL_CHARS = 24
_PLAN_LINE = re.compile(r"\s*(?:\d+[.)]|[-*])\s+(.+)")
_QUESTION = re.compile(r"([^.!\n]{8,200}\?)\s*$")
_ELLIPSIS = "…"
_CONTINUES = re.compile(r"\b(?:continue|carry on|keep going|go on|next steps?|steps? \d+|"
                        r"(?:the|this|that|your|our) plan)\b", re.I)


def clip(text: str, limit: int) -> str:
    """Trim to `limit` characters at a word boundary; add an ellipsis when cut."""
    value = text if isinstance(text, str) else str(text or "")
    if limit <= 0:
        return ""
    if len(value) <= limit:
        return value
    room = limit - len(_ELLIPSIS)
    if room <= 0:
        return value[:limit]
    window = value[:room]
    nxt = value[room] if room < len(value) else ""
    if nxt and not nxt.isspace() and window and not window[-1].isspace():
        space = max(window.rfind(" "), window.rfind("\n"), window.rfind("\t"))
        if space > 0:
            window = window[:space]
    trimmed = window.rstrip()
    if not trimmed:
        trimmed = value[:room].rstrip() or value[:room]
    return trimmed + _ELLIPSIS


def empty() -> dict[str, Any]:
    return {
        "goal": "",
        "constraints": "",
        "plan": [],
        "open_question": "",
        "decisions": [],
        "done_items": [],
    }


def load(conn: sqlite3.Connection, conv_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT goal, constraints, plan, open_question, decisions, done_items "
        "FROM task_state WHERE conversation_id = ?",
        (conv_id,),
    ).fetchone()
    if row is None:
        return empty()
    state = empty()
    state["goal"] = clip(str(row["goal"] or ""), MAX_GOAL)
    state["constraints"] = clip(str(row["constraints"] or ""), MAX_CONSTRAINTS)
    state["plan"] = _load_plan(row["plan"])
    state["open_question"] = clip(str(row["open_question"] or ""), MAX_QUESTION)
    state["decisions"] = _load_list(row["decisions"], MAX_DECISIONS)
    state["done_items"] = _load_list(row["done_items"], MAX_DONE)
    return state


def save(conn: sqlite3.Connection, conv_id: int, state: dict[str, Any]) -> None:
    conn.execute(
        "INSERT INTO task_state(conversation_id, goal, constraints, plan, open_question, "
        "decisions, done_items, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(conversation_id) DO UPDATE SET goal = excluded.goal, "
        "constraints = excluded.constraints, plan = excluded.plan, "
        "open_question = excluded.open_question, decisions = excluded.decisions, "
        "done_items = excluded.done_items, updated_at = excluded.updated_at",
        (
            conv_id,
            clip(str(state.get("goal") or ""), MAX_GOAL),
            clip(str(state.get("constraints") or ""), MAX_CONSTRAINTS),
            json.dumps(state.get("plan") or [], ensure_ascii=False)[:2000],
            clip(str(state.get("open_question") or ""), MAX_QUESTION),
            json.dumps(state.get("decisions") or [], ensure_ascii=False)[:1500],
            json.dumps(state.get("done_items") or [], ensure_ascii=False)[:2000],
            now(),
        ),
    )


def render(state: dict[str, Any]) -> str:
    if not any((state.get("goal"), state.get("plan"), state.get("open_question"), state.get("done_items"))):
        return ""
    lines = ["Task scratchpad:"]
    if state.get("goal"):
        lines.append(f"Goal: {state['goal']}")
    if state.get("constraints"):
        lines.append(f"Constraints: {state['constraints']}")
    for i, step in enumerate(list(state.get("plan") or [])[:MAX_PLAN]):
        if isinstance(step, dict):
            lines.append(clip(f"- [{step.get('status') or 'todo'}] {step.get('text') or ''}", MAX_ITEM))
        else:
            lines.append(clip(f"- {step}", MAX_ITEM))
        if i >= MAX_PLAN - 1:
            break
    if state.get("open_question"):
        lines.append(f"Open question: {state['open_question']}")
    for item in list(state.get("decisions") or [])[-4:]:
        lines.append(clip(f"Decision: {item}", MAX_ITEM))
    for item in list(state.get("done_items") or [])[-6:]:
        lines.append(clip(f"Done: {item}", MAX_ITEM))
    return clip("\n".join(lines), MAX_RENDER)


def for_question(state: dict[str, Any], question: str, project: str) -> str:
    """The notes this message needs. A new question stands on its own: the old goal would pull the
    answer back to the earlier subject. Only what was really done is always worth knowing."""
    if project or is_short_followup(question) or _CONTINUES.search(question or ""):
        return render(state)
    return render({"done_items": state.get("done_items") or []})


def for_summary(conn: sqlite3.Connection, conv_id: int, newest: str) -> str:
    """The job in hand, for whoever shortens the chat: only a project's, or one the newest message goes on with."""
    project = "yes" if _in_project(conn, conv_id) else ""
    return for_question(load(conn, conv_id), newest, project)


def update_after_turn(
    conn: sqlite3.Connection, conv_id: int, user_text: str, assistant_text: str,
) -> dict[str, Any]:
    state = load(conn, conv_id)
    user = " ".join((user_text or "").split())
    reply = (assistant_text or "").strip()
    in_project = _in_project(conn, conv_id)
    if not in_project and _new_subject(conn, conv_id, user):
        state.update(goal="", constraints="", plan=[], open_question="", decisions=[])  # what was done stays
    if (not state["goal"] or not in_project) and _is_goal(user):
        state["goal"] = clip(user, MAX_GOAL)
    if is_short_followup(user) and state["open_question"]:
        _push(state["decisions"], f"{clip(user, 40)} -> {clip(state['open_question'], 80)}", MAX_DECISIONS)
        state["open_question"] = ""
    asked = _trailing_question(reply)
    if asked:
        state["open_question"] = asked
    plan = _plan_from_reply(reply)
    if plan:
        state["plan"] = plan
    save(conn, conv_id, state)
    return state


def _new_subject(conn: sqlite3.Connection, conv_id: int, user: str) -> bool:
    """Whether a message leaves the last subject behind. Its steps would otherwise be passed on as the job in hand:
    a chat about a water filter still had "find coarse sand" on its list when asked about a computer."""
    if not user or is_short_followup(user) or is_greeting(user) or _CONTINUES.search(user):
        return False
    before = earlier(conn, conv_id)
    return bool(before) and not leans_back(user, before[0])


def _is_goal(user: str) -> bool:
    return (len(user) >= MIN_GOAL_CHARS and not is_short_followup(user) and not is_greeting(user)
            and not _CONTINUES.search(user))


def _in_project(conn: sqlite3.Connection, conv_id: int) -> bool:
    row = conn.execute("SELECT project FROM conversations WHERE id = ?", (conv_id,)).fetchone()
    return bool(row and row["project"])


def record_done(conn: sqlite3.Connection, conv_id: int, item: str) -> None:
    state = load(conn, conv_id)
    _push(state["done_items"], item, MAX_DONE)
    save(conn, conv_id, state)


def last_user_before(conn: sqlite3.Connection, conv_id: int, before_id: int) -> str:
    row = conn.execute(
        "SELECT content FROM messages WHERE conversation_id = ? AND role = 'user' AND id < ? "
        "ORDER BY id DESC LIMIT 1",
        (conv_id, before_id),
    ).fetchone()
    return str(row["content"]) if row else ""


def _load_plan(raw: Any) -> list[dict[str, str]]:
    try:
        data = json.loads(raw or "[]")
    except json.JSONDecodeError:
        return []
    if not isinstance(data, list):
        return []
    out: list[dict[str, str]] = []
    for item in data[:MAX_PLAN]:
        if isinstance(item, dict):
            status = str(item.get("status") or "todo")
            if status not in ("todo", "doing", "done"):
                status = "todo"
            out.append({"text": clip(str(item.get("text") or ""), MAX_ITEM), "status": status})
        elif item:
            out.append({"text": clip(str(item), MAX_ITEM), "status": "todo"})
    return out


def _load_list(raw: Any, cap: int) -> list[str]:
    try:
        data = json.loads(raw or "[]")
    except json.JSONDecodeError:
        return []
    if not isinstance(data, list):
        return []
    return [clip(str(x), MAX_ITEM) for x in data[:cap] if str(x).strip()]


def _push(items: list[str], value: str, cap: int) -> None:
    text = clip(" ".join((value or "").split()), MAX_ITEM)
    if not text:
        return
    items.append(text)
    del items[:-cap]


def _trailing_question(reply: str) -> str:
    match = _QUESTION.search((reply or "").strip()[-400:])
    return clip(match.group(1).strip(), MAX_QUESTION) if match else ""


def _plan_from_reply(reply: str) -> list[dict[str, str]]:
    steps: list[dict[str, str]] = []
    for line in (reply or "").splitlines()[:40]:
        match = _PLAN_LINE.match(line)
        if match and len(match.group(1).strip()) > 3:
            steps.append({"text": clip(match.group(1).strip(), MAX_ITEM), "status": "todo"})
        if len(steps) >= MAX_PLAN:
            break
    return steps
