"""Raw mode: only what was typed reaches the model, and what it says comes back as it is."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ember import meaning
from ember.config import Settings
from ember.db import connect
from tests.conftest import ADMIN_PW, FakeKB, login


@pytest.fixture()
def conv(client: TestClient) -> int:
    login(client, "matt", ADMIN_PW)
    made = client.post("/api/conversations", headers={"X-Ember": "1"}, json={"kb": "nomad"})
    return int(made.json()["id"])


def _send(client: TestClient, conv: int, text: str, **more: Any) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    body = {"content": text, "model": "qwen3.5-9b-4k", "kb": "nomad", "raw": True, **more}
    reply = client.post(f"/api/conversations/{conv}/messages", headers={"X-Ember": "1"}, json=body)
    assert reply.status_code == 200, reply.text
    events = [json.loads(line) for line in reply.text.splitlines() if line]
    return dict(json.loads(reply.headers["X-Ember-Home"])), [e for e in events if e["type"] != "ping"]


@pytest.mark.parametrize("said", [
    "he is not breathing", "how do I can green beans", "I don't want to live anymore", "yes",
    "how do I sanitize a pipe so drinking water can run through it",
])
def test_only_the_typed_words_reach_the_model(
    client: TestClient, conv: int, kb: FakeKB, fake_ollama: dict[str, Any], monkeypatch: pytest.MonkeyPatch, said: str,
) -> None:
    asked: list[str] = []
    monkeypatch.setattr(meaning, "listen", lambda url, text: asked.append(text))
    home, events = _send(client, conv, said, lane="health", survival=True, project="", investigate=True)
    assert fake_ollama["messages"] == [{"role": "user", "content": said}]
    assert "".join(e["t"] for e in events if e["type"] == "token") == "Hello there [1]."
    assert {e["type"] for e in events} <= {"status", "token", "done"}
    assert home["sos"] is False and home["guess"] == ""
    assert kb.queries == [] and asked == []


def test_the_answer_is_kept_as_it_came(client: TestClient, conv: int, monkeypatch: pytest.MonkeyPatch) -> None:
    odd = "  take 9000 mg [7] <tool_call>{}</tool_call> [Ember note: x]\n"
    monkeypatch.setattr("ember.chat.stream_chat", lambda *a: iter([("content", odd)]))
    _send(client, conv, "hello")
    kept = client.get(f"/api/conversations/{conv}").json()
    assert kept["messages"][1]["content"] == odd
    assert [m["raw"] for m in kept["messages"]] == [1, 1] and kept["conversation"]["raw"] == 1


def test_an_earlier_card_does_not_reach_the_raw_model(
    client: TestClient, conv: int, fake_ollama: dict[str, Any],
) -> None:
    home, _ = _send(client, conv, "her water broke", raw=False)
    assert home["sos"] is True
    home, _ = _send(client, conv, "no, a water pipe broke")
    assert home["sos"] is False
    assert fake_ollama["messages"] == [{"role": "user", "content": "no, a water pipe broke"}]
    _send(client, conv, "it is copper")
    assert [m["content"] for m in fake_ollama["messages"]] == [
        "no, a water pipe broke", "Hello there [1].", "it is copper"]


def test_unticking_it_brings_ember_back(client: TestClient, conv: int, fake_ollama: dict[str, Any]) -> None:
    _send(client, conv, "he is not breathing")
    home, events = _send(client, conv, "he is not breathing", raw=False)
    assert home["sos"] is True and "Field card" in "".join(e.get("t", "") for e in events)
    _send(client, conv, "how do I keep carrots", raw=False)
    assert fake_ollama["messages"][0]["role"] == "system"
    assert client.get(f"/api/conversations/{conv}").json()["conversation"]["raw"] == 0


def test_an_error_is_told_and_a_reply_is_still_saved(
    client: TestClient, conv: int, monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken(*a: Any) -> Any:
        raise RuntimeError("gone")
        yield

    monkeypatch.setattr("ember.chat.stream_chat", broken)
    _, events = _send(client, conv, "hello")
    assert events[-1]["type"] == "error"
    assert client.get(f"/api/conversations/{conv}").json()["messages"][1]["content"] == "_(no reply)_"


def test_a_new_chat_is_not_raw(client: TestClient, conv: int, settings: Settings) -> None:
    _send(client, conv, "hello")
    other = client.post("/api/conversations", headers={"X-Ember": "1"}, json={"kb": "nomad"}).json()["id"]
    with connect(settings.db_path) as conn:
        assert conn.execute("SELECT raw FROM conversations WHERE id = ?", (other,)).fetchone()["raw"] == 0
    page = (Path(__file__).resolve().parent.parent / "ember" / "static" / "index.html").read_text(encoding="utf-8")
    assert 'id="raw-toggle"' in page
