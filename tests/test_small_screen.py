"""The status pill's data, and the small-screen pieces of the page."""

from __future__ import annotations

import http.client
import logging
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ember import gate, ollama
from tests.conftest import USER_PW, login


def test_status_lists_loaded_models(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ollama, "call_json", lambda url, payload, timeout: {"models": [{"name": "m:latest"}]})
    login(client, "rain", USER_PW)
    assert client.get("/api/status").json() == {"ollama": True, "loaded": ["m:latest"]}


def test_a_model_that_is_still_loading_is_not_listed(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ollama, "loaded_models", lambda url: ["m:latest"])
    login(client, "rain", USER_PW)
    with gate.loading_model():
        assert client.get("/api/status").json() == {"ollama": True, "loaded": []}
    assert client.get("/api/status").json() == {"ollama": True, "loaded": ["m:latest"]}


def test_status_when_ollama_is_down(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    def down(url: str, payload: Any, timeout: int) -> dict[str, Any]:
        raise RuntimeError("request failed")

    monkeypatch.setattr(ollama, "call_json", down)
    login(client, "rain", USER_PW)
    assert client.get("/api/status").json() == {"ollama": False, "loaded": []}


def test_status_needs_a_login_and_is_not_logged_when_fine(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    assert client.get("/api/status").status_code == 401
    monkeypatch.setattr(ollama, "loaded_models", lambda url: [])
    login(client, "rain", USER_PW)
    with caplog.at_level(logging.INFO, logger="ember"):
        client.get("/api/status")
    assert "path=/api/status" not in caplog.text


def test_page_has_small_screen_controls(client: TestClient) -> None:
    page = client.get("/").text
    for piece in ('id="state-pill"', "/static/small.js", "interactive-widget=resizes-content"):
        assert piece in page
    assert page.index("/static/small.js") < page.index("/static/app.js")
    assert client.get("/static/small.js").status_code == 200


def test_status_when_ollama_hangs_up(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """A dropped connection is reported as Ollama down, not as a server error."""

    def hang_up(*args: Any, **kwargs: Any) -> None:
        raise http.client.RemoteDisconnected("closed without response")

    monkeypatch.setattr(http.client.HTTPConnection, "request", hang_up)
    login(client, "rain", USER_PW)
    assert client.get("/api/status").json() == {"ollama": False, "loaded": []}
