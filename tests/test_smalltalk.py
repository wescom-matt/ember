"""A hello gets one line at once, a picked model is loaded, and an old subject does not follow a chat around."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ember import config, context, fieldcare, gate, meaning, ollama, smalltalk, taskstate, warmup
from ember.db import connect
from tests.conftest import ADMIN_PW, FakeKB, login
from tests.test_stuck import make_ctx

MODEL = "qwen3.5-9b-4k"
WATER = "Tell me what I need to scrounge to build a water filter for my pond."
MINT = "can you reach the mint machine?"


@pytest.mark.parametrize("said", [
    "Hi. How are you?", "hello?", "ready for work?", "ready work work?", "Good morning Ember", "hello how you",
    "hey there, how's it going?", "You there?", "are you working", "ready?", "Howdy partner", "howdy y'all",
    "hey dude what's up", "Morning", "hello world", "top of the morning to ya",
])
def test_a_hello_is_small_talk(said: str) -> None:
    assert smalltalk.answer(said, MODEL) == smalltalk.READY


def test_other_small_talk() -> None:
    assert smalltalk.answer("can I ask you a question?", MODEL) == smalltalk.ASK
    assert smalltalk.answer("ok thank you so much", MODEL) == smalltalk.WELCOME
    assert "gemma4:26b" in smalltalk.answer("what model are you?", "gemma4:26b")


@pytest.mark.parametrize("said", [
    "hi, my son is burned", "help", "can you help me", "ready", "ready to start", "why not?", "yes", "goodbye",
    "good night", "thanks but he is still bleeding", "hi i want to die", "are you ready to help me stop the bleeding",
    "morning sickness", "man down", "hey man down", "hello help", "evening primrose",
    "good answer but what about bleach",
    "how you make bread", "hey is this mushroom safe", "I have a question about bleach", "is anyone there", "",
])
def test_a_real_message_is_not(said: str) -> None:
    assert smalltalk.kind(said) == ""


def _chat(client: TestClient) -> int:
    login(client, "matt", ADMIN_PW)
    return int(client.post("/api/conversations", json={"kb": "nomad"}).json()["id"])


def _say(client: TestClient, conv: int, text: str, **more: Any) -> tuple[str, list[str], dict[str, Any]]:
    reply = client.post(f"/api/conversations/{conv}/messages",
                        json={"content": text, "model": MODEL, "kb": "nomad", **more})
    assert reply.status_code == 200, reply.text
    events = [json.loads(line) for line in reply.text.splitlines() if line]
    return ("".join(e.get("t", "") for e in events), [str(e["type"]) for e in events],
            json.loads(reply.headers["X-Ember-Home"]))


@pytest.mark.parametrize("more", [{}, {"exec": True}, {"investigate": True}, {"small_steps": True}])
def test_a_hello_never_reaches_the_library_or_the_model(
    client: TestClient, kb: FakeKB, fake_ollama: dict[str, Any], monkeypatch: pytest.MonkeyPatch, more: dict[str, bool],
) -> None:
    monkeypatch.setattr(ollama, "loaded_models", lambda url: [])
    conv = _chat(client)
    text, kinds, home = _say(client, conv, "ready for work?", **more)
    assert (text, home["guess"]) == (smalltalk.READY, "") and "small_talk" in kinds and "sources" not in kinds
    assert kb.queries == [] and fake_ollama["messages"] is None
    saved = client.get(f"/api/conversations/{conv}").json()["messages"]
    assert [m["content"] for m in saved] == ["ready for work?", smalltalk.READY]


def test_a_hello_does_not_wait_for_the_search_model(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[str] = []
    monkeypatch.setattr(meaning, "listen", lambda url, text: asked.append(text))
    monkeypatch.setattr(ollama, "stream_chat", lambda *_a, **_k: iter([("content", "Because of the air.")]))
    conv = _chat(client)
    _say(client, conv, "Hi. How are you?")
    assert asked == []
    _say(client, conv, "why is the sky blue")
    assert asked == ["why is the sky blue"]


def test_ember_does_not_say_ready_when_ollama_is_down(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ollama, "loaded_models", lambda url: None)
    assert _say(client, _chat(client), "hi")[0] == smalltalk.NO_OLLAMA


def test_raw_still_sends_a_hello_to_the_model(client: TestClient, fake_ollama: dict[str, Any]) -> None:
    _say(client, _chat(client), "hi", raw=True)
    assert fake_ollama["messages"]


def test_loading_a_model(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[dict[str, Any]] = []

    def answer(url: str, body: dict[str, Any], timeout: int) -> dict[str, Any]:
        assert gate.slot_busy() and gate._LOADING.is_set()  # a question sent now waits for this
        asked.append({"url": url, **body})
        return {"done": True}

    monkeypatch.setattr(warmup, "call_json", answer)
    monkeypatch.setattr(ollama, "window_for", lambda url, model, chosen: chosen or 4096)
    assert client.post("/api/models/load", json={"model": MODEL}).status_code == 401
    login(client, "matt", ADMIN_PW)
    assert client.post("/api/models/load", json={"model": MODEL, "ctx": 8192}).json() == {"state": "ready", "ctx": 8192}
    assert asked[0]["options"] == {"num_ctx": 8192} and "prompt" not in asked[0]
    assert not gate.slot_busy() and not gate._LOADING.is_set()
    with gate.ollama_slot():  # someone is getting an answer
        assert client.post("/api/models/load", json={"model": MODEL}).json() == {"state": "busy"}
    assert len(asked) == 1


def test_a_model_that_will_not_load(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(url: str, body: dict[str, Any], timeout: int) -> dict[str, Any]:
        raise RuntimeError("no room")

    monkeypatch.setattr(warmup, "call_json", broken)
    monkeypatch.setattr(ollama, "window_for", lambda url, model, chosen: 4096)
    assert warmup.load("u", MODEL, 0) == {"state": "failed"}
    assert not gate.slot_busy() and not gate._LOADING.is_set()


def test_a_question_waits_for_a_model_that_is_loading(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "OLLAMA_SLOT_WAIT_SEC", 0)
    monkeypatch.setattr(config, "MODEL_LOAD_SEC", 1)
    monkeypatch.setattr(gate, "SLOT_POLL_SEC", 0.05)
    tries: list[float] = []

    class Slot:
        def acquire(self, timeout: float) -> bool:
            tries.append(timeout)
            return len(tries) >= 5

        def release(self) -> None:
            tries.append(0)

    monkeypatch.setattr(gate, "_SLOT", Slot())
    with gate.loading_model(), gate.ollama_slot():
        assert len(tries) == 5
    tries.clear()
    with pytest.raises(RuntimeError, match="busy"), gate.ollama_slot():
        pass
    assert len(tries) == 1  # nothing is loading: give up on time, as before


def _turn(db: Path, conv: int, asked: str, answered: str) -> dict[str, Any]:
    with connect(db) as conn:
        for role, text in (("user", asked), ("assistant", answered)):
            conn.execute("INSERT INTO messages(conversation_id, role, content, model, created_at) "
                         "VALUES (?, ?, ?, 'm', 1)", (conv, role, text))
            if role == "user":
                state = taskstate.update_after_turn(conn, conv, asked, answered)
    return state


def test_a_new_subject_drops_the_old_list(tmp_path: Path) -> None:
    ctx = make_ctx(tmp_path, WATER)
    with connect(ctx.db_path) as conn:
        conn.execute("DELETE FROM messages")
    conv = ctx.conversation_id
    steps = "1. Find a bucket\n2. Find coarse sand"
    assert len(_turn(ctx.db_path, conv, WATER, steps)["plan"]) == 2
    assert len(_turn(ctx.db_path, conv, "is there a better filter?", "Yes, add charcoal.")["plan"]) == 2
    with connect(ctx.db_path) as conn:
        assert "coarse sand" in taskstate.for_summary(conn, conv, "what is the next step?")
        assert taskstate.for_summary(conn, conv, MINT) == ""
        taskstate.record_done(conn, conv, "command: uptime (exit 0)")
    state = _turn(ctx.db_path, conv, MINT, "It is up.")
    assert state["plan"] == [] and "filter" not in state["goal"] and len(state["done_items"]) == 1


def test_a_project_keeps_its_list(tmp_path: Path) -> None:
    ctx = make_ctx(tmp_path, WATER)
    with connect(ctx.db_path) as conn:
        conn.execute("DELETE FROM messages")
        conn.execute("UPDATE conversations SET project = 'outpost' WHERE id = ?", (ctx.conversation_id,))
    _turn(ctx.db_path, ctx.conversation_id, WATER, "1. Find a bucket\n2. Find coarse sand")
    assert len(_turn(ctx.db_path, ctx.conversation_id, MINT, "It is up.")["plan"]) == 2


def test_the_summary_of_a_talk_makes_up_no_task(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[list[dict[str, str]]] = []

    def complete(url: str, model: str, messages: list[dict[str, str]], limit: int) -> str:
        sent.append(messages)
        return "They built a filter."

    monkeypatch.setattr(context.ollama, "complete", complete)
    rows = [{"role": "user", "content": WATER}]
    context._summarize("u", "m", "", rows, "", 4096)
    context._summarize("u", "m", "", rows, "Goal: keep the radio up", 4096)
    assert "Do not write a to-do list" in sent[0][0]["content"] and "Active task" not in sent[0][1]["content"]
    assert sent[1][0]["content"] == context.SUMMARY_PROMPT and "keep the radio up" in sent[1][1]["content"]


def test_a_computer_question_is_not_about_the_water_card(tmp_path: Path) -> None:
    ctx = make_ctx(tmp_path, WATER)
    card = next(c for c in fieldcare._every_card() if "water safe" in c.title)
    with connect(ctx.db_path) as conn:
        conn.execute("INSERT INTO messages(conversation_id, role, content, model, created_at) "
                     "VALUES (?, 'assistant', ?, 'm', 1)", (ctx.conversation_id, fieldcare.show(card)))
        for about in ("and for a gallon?", "how long do I wait", "is it safe for the cats"):
            assert fieldcare.seen(conn, ctx.conversation_id, about)
        for other in (MINT, "How about los gatos?"):
            assert fieldcare.seen(conn, ctx.conversation_id, other) == ""


def test_the_page_has_the_ready_line_and_list_keys(client: TestClient) -> None:
    page = client.get("/").text
    for piece in ('id="ready-note"', "/static/ready.js", "/static/typing.js", "to start a numbered list"):
        assert piece in page
    assert page.index("/static/app.js") < page.index("/static/ready.js")
    assert page.index('id="messages"') < page.index('id="ready-note"') < page.index('id="composer"')  # in the chat
