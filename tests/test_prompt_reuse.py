"""The start of a request stays put so Ollama can reuse it; changing material goes last."""

from __future__ import annotations

from typing import Any

from ember import auth, config, context, taskstate
from ember.db import connect, init_db, now
from ember.prompts import system_prompt


def _request(db: Any, data: Any, conv: int, question: str, passage: str) -> list[dict[str, Any]]:
    with connect(db) as conn:
        conn.execute(
            "INSERT INTO messages(conversation_id, role, content, model, created_at) VALUES (?, 'user', ?, 'm', ?)",
            (conv, question, now()),
        )
    msgs = context.prepare(db, data, "http://127.0.0.1:9", "m", conv, "", question, system_prompt(), passage).messages
    answer = f"Plan:\n1. Act on {passage}\nDo you want more?"
    with connect(db) as conn:
        conn.execute(
            "INSERT INTO messages(conversation_id, role, content, model, created_at) "
            "VALUES (?, 'assistant', ?, 'm', ?)",
            (conv, answer, now()),
        )
        taskstate.update_after_turn(conn, conv, question, answer)
    return msgs


def test_only_the_newest_messages_change(tmp_path: Any) -> None:
    db = tmp_path / "e.db"
    init_db(db)
    with connect(db) as conn:
        uid = auth.create_user(conn, "tester", "throwaway-pass-123", False)
        conv = int(conn.execute(
            "INSERT INTO conversations(user_id, title, model, created_at, updated_at) VALUES (?, 't', 'm', ?, ?)",
            (uid, now(), now()),
        ).lastrowid or 0)
    first = _request(db, tmp_path, conv, "Design a pump controller.", "passage one")
    second = _request(db, tmp_path, conv, "Which battery?", "passage two")
    third = _request(db, tmp_path, conv, "yes", "passage three")

    assert first[0] == second[0] == third[0]  # the instructions never move
    assert second[1]["content"] == "Design a pump controller."  # history is sent as typed
    assert third[1 : len(second) - 1] == second[1:-1]
    last = third[-1]["content"]
    assert "passage three" in last and "Task scratchpad:" in last and last.endswith("\n\nyes")
    assert "Task scratchpad:" not in third[0]["content"] and "passage three" not in third[0]["content"]


def test_nothing_to_add_leaves_the_message_alone() -> None:
    assert context.with_reference("hello", ["", ""]) == "hello"


def test_keep_alive_setting() -> None:
    assert config.keep_alive("") == "30m"
    assert config.keep_alive("2h") == "2h"
    assert config.keep_alive("-1") == -1
    assert config.keep_alive("forever") == "30m"
