"""Before a model call the chat says whether the model is loaded or still loading."""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ember import ollama
from tests.conftest import USER_PW, login

URL = "http://127.0.0.1:11434"


def _ps(monkeypatch: pytest.MonkeyPatch, *models: dict[str, Any]) -> None:
    monkeypatch.setattr(ollama, "call_json", lambda url, payload, timeout: {"models": list(models)})
    monkeypatch.setattr(ollama, "resolve_num_ctx", lambda url, model: 4096)


@pytest.mark.parametrize(
    ("held", "model", "expected"),
    [
        ([], "m", False),
        ([{"name": "other:latest", "context_length": 4096}], "m", False),
        ([{"name": "m:latest", "context_length": 4096}], "m", True),
        ([{"name": "m:latest", "context_length": 4096}], "m:latest", True),
        ([{"name": "m:latest", "context_length": 8192}], "m", False),
        ([{"name": "m:2b", "context_length": 4096}], "m:4b", False),
    ],
)
def test_is_loaded(monkeypatch: pytest.MonkeyPatch, held: list[dict[str, Any]], model: str, expected: bool) -> None:
    _ps(monkeypatch, *held)
    assert ollama.is_loaded(URL, model) is expected


def test_wait_status_wording(monkeypatch: pytest.MonkeyPatch) -> None:
    _ps(monkeypatch)
    assert ollama.wait_status(URL, "m:latest", "Writing…") == "Loading m from disk into memory…"
    _ps(monkeypatch, {"name": "m:latest", "context_length": 4096})
    assert ollama.wait_status(URL, "m", "Writing…") == "Model already loaded. Writing…"


def test_unreachable_ps_keeps_the_plain_status(monkeypatch: pytest.MonkeyPatch) -> None:
    def down(url: str, payload: Any, timeout: int) -> dict[str, Any]:
        raise RuntimeError("request failed")

    monkeypatch.setattr(ollama, "call_json", down)
    assert ollama.wait_status(URL, "m", "Writing…") == "Writing…"


@pytest.mark.parametrize("loaded", [False, True])
def test_chat_stream_carries_load_status(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, loaded: bool
) -> None:
    monkeypatch.setattr(ollama, "is_loaded", lambda url, model: loaded)
    login(client, "rain", USER_PW)
    conv = client.post("/api/conversations", json={"kb": "none"}).json()["id"]
    body = {"content": "why is the sky blue", "model": "qwen3.5-9b-4k:latest", "kb": "none"}
    reply = client.post(f"/api/conversations/{conv}/messages", json=body)
    events = [json.loads(line) for line in reply.text.splitlines()]
    status = [e for e in events if e["type"] == "status"][-1]
    assert status["busy"] is True
    assert ("from disk" in status["text"]) is not loaded
