"""The user's context size is saved per chat, sent to Ollama, and budgets follow it."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ember import auth, budget, context, gate, ollama
from ember.db import connect, init_db, now
from ember.gate import Cancelled
from tests.conftest import USER_PW, login

MODEL = "qwen3.5-9b-4k:latest"


def _show(maximum: int, params: str = "") -> Any:
    return lambda url, model: {"model_info": {"qwen.context_length": maximum}, "parameters": params}


def _chat(client: TestClient, **extra: Any) -> int:
    login(client, "rain", USER_PW)
    return int(client.post("/api/conversations", json={"kb": "none", **extra}).json()["id"])


def test_choice_is_saved_and_unknown_sizes_refused(client: TestClient) -> None:
    conv = _chat(client, ctx=12288)
    assert client.get(f"/api/conversations/{conv}").json()["conversation"]["ctx"] == 12288
    assert client.patch(f"/api/conversations/{conv}", json={"ctx": 0}).status_code == 200
    assert client.get(f"/api/conversations/{conv}").json()["conversation"]["ctx"] == 0
    assert client.patch(f"/api/conversations/{conv}", json={"ctx": 9999}).status_code == 422


def test_turn_uses_the_chosen_size(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ollama, "show_model", _show(131072, "num_ctx 4096"))
    seen: list[int] = []

    def stream(url: str, model: str, messages: list[dict[str, str]], think: bool) -> Iterator[tuple[str, str]]:
        seen.append(ollama.resolve_num_ctx(url, model))
        yield ("content", "ok")

    monkeypatch.setattr("ember.chat.stream_chat", stream)
    conv = _chat(client)
    for ctx in (12288, None, 0):  # None keeps the saved choice; 0 goes back to automatic
        body = {"content": "why is the sky blue", "model": MODEL, "kb": "none", "ctx": ctx}
        reply = client.post(f"/api/conversations/{conv}/messages", json=body)
        assert [json.loads(x)["type"] for x in reply.text.splitlines()][-1] == "done"
    assert seen == [12288, 12288, 16384]
    assert gate.current_window() == 0


def test_choice_never_exceeds_the_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ollama, "show_model", _show(8192))
    gate.set_window(32768)
    try:
        assert ollama.resolve_num_ctx("http://127.0.0.1:11434", "m") == 8192
    finally:
        gate.set_window(0)


def test_model_list_offers_supported_sizes_and_reads_own_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ollama, "show_model", _show(16384, "num_ctx 12288"))
    monkeypatch.setattr(ollama, "supports_vision", lambda url, model: False)
    row = ollama.enrich_models("http://127.0.0.1:11434", [{"name": "plain-name"}])[0]
    assert row["ctx"] == 12288
    assert row["ctx_choices"] == [4096, 8192, 12288, 16384]


@pytest.mark.parametrize("ctx", [4096, 16384])
def test_history_and_summary_grow_with_the_window(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch, ctx: int
) -> None:
    asked: dict[str, Any] = {}

    def complete(url: str, model: str, messages: list[dict[str, str]], max_tokens: int) -> str:
        asked.update(tokens=max_tokens, chars=len(messages[1]["content"]))
        return "s" * 10_000

    monkeypatch.setattr(ollama, "complete", complete)
    db = tmp_path / "e.db"
    init_db(db)
    with connect(db) as conn:
        uid = auth.create_user(conn, "tester", "throwaway-pass-123", False)
        conv = conn.execute(
            "INSERT INTO conversations(user_id, title, model, created_at, updated_at) VALUES (?, 't', 'm', ?, ?)",
            (uid, now(), now()),
        ).lastrowid
        for i in range(80):
            conn.execute(
                "INSERT INTO messages(conversation_id, role, content, model, created_at) VALUES (?, ?, ?, 'm', ?)",
                (conv, "user" if i % 2 == 0 else "assistant", f"turn {i} " + "w" * 900, now()),
            )
    room = budget.plan("m", ctx).chars("history")
    summary, past, did = context.history(db, "u", "m", int(conv or 0), room, ctx)
    assert did
    assert asked["tokens"] == min(context.MAX_SUMMARY_TOKENS, context.SUMMARY_TOKENS * ctx // 4096)
    assert len(summary) <= context.MAX_SUMMARY_CHARS * ctx // 4096 + 2
    assert past[-1]["content"].startswith("turn 79 ")
    assert len(summary) + sum(len(m["content"]) for m in past) <= room + 2
    assert len(past) <= context.KEEP_LAST if ctx == 4096 else len(past) > context.KEEP_LAST


@pytest.mark.parametrize("trouble", [Cancelled("stopped"), RuntimeError("request timed out")])
def test_a_summary_that_did_not_finish_saves_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, trouble: RuntimeError
) -> None:
    def complete(*_a: object) -> str:
        raise trouble

    monkeypatch.setattr(ollama, "complete", complete)
    db = tmp_path / "e.db"
    init_db(db)
    with connect(db) as conn:
        uid = auth.create_user(conn, "tester", "throwaway-pass-123", False)
        conn.execute("INSERT INTO conversations(id, user_id, title, model, summary, created_at, updated_at) "
                     "VALUES (1, ?, 't', 'm', 'the good old summary', 1, 1)", (uid,))
        for i in range(30):
            conn.execute("INSERT INTO messages(conversation_id, role, content, model, created_at) "
                         "VALUES (1, 'user', ?, 'm', 1)", (f"turn {i} " + "w" * 900,))
    if isinstance(trouble, Cancelled):
        with pytest.raises(Cancelled):
            context.history(db, "u", "m", 1, 4_000, 4096)
    else:
        summary, past, did = context.history(db, "u", "m", 1, 4_000, 4096)
        assert (summary, did) == ("the good old summary", False)
        assert past[-1]["content"].startswith("turn 29 ")
    with connect(db) as conn:
        row = conn.execute("SELECT summary, summary_upto FROM conversations").fetchone()
    assert tuple(row) == ("the good old summary", 0)
