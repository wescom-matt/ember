"""PR #10: disconnects keep generating, Stop still cancels, auth audit and UX."""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ember.chat import Turn, run_turn
from ember.db import connect, now
from ember.gate import GATE, Cancelled, bind_turn, unbind_turn
from ember.httpjson import _read_ndjson
from ember.pump import pump
from tests.conftest import ADMIN_PW, login


class _ClosedResponse:
    fp = None

    def readline(self, _limit: int) -> bytes:
        raise AttributeError("'NoneType' object has no attribute 'peek'")

    def close(self) -> None:
        raise AttributeError("'NoneType' object has no attribute 'close'")


class _FakeRequest:
    def __init__(self) -> None:
        self.gone = False

    async def is_disconnected(self) -> bool:
        return self.gone


def _conv(client: TestClient) -> int:
    login(client, "matt", ADMIN_PW)
    return int(client.post("/api/conversations", json={"kb": "none"}).json()["id"])


def test_closed_response_peek_error_is_cancelled_on_stop() -> None:
    cancel = threading.Event()
    bind_turn(1, cancel)
    cancel.set()
    try:
        with pytest.raises(Cancelled):
            list(_read_ndjson(_ClosedResponse(), 2, 4, 10))
    finally:
        unbind_turn()


def test_closed_response_peek_error_without_stop_is_runtime() -> None:
    with pytest.raises(RuntimeError, match="stream failed"):
        list(_read_ndjson(_ClosedResponse(), 2, 4, 10))


def test_disconnect_lets_turn_finish_and_save(
    client: TestClient, settings: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    finished = threading.Event()

    def slow(
        base_url: str, model: str, messages: list[dict[str, str]], think: bool
    ) -> Iterator[tuple[str, str]]:
        time.sleep(0.35)
        yield ("content", "saved after drop")
        finished.set()

    monkeypatch.setattr("ember.chat.stream_chat", slow)
    conv = _conv(client)
    with connect(settings.db_path) as conn:
        conn.execute(
            "INSERT INTO messages(conversation_id, role, content, model, created_at) VALUES (?, 'user', ?, ?, ?)",
            (conv, "keep going", "llama3.2-4k", now()),
        )
    GATE.begin(conv)
    turn = Turn(conversation_id=conv, model="llama3.2-4k", kb_id="none", think=False, question="keep going")

    async def drop_early() -> None:
        req = _FakeRequest()
        agen = pump(req, conv, run_turn(settings.db_path, settings.ollama_url, None, turn))  # type: ignore[arg-type]
        first = await agen.__anext__()
        assert first
        req.gone = True
        async for _chunk in agen:
            pass

    asyncio.run(drop_early())
    assert finished.wait(3)
    for _ in range(40):
        if not GATE.is_busy(conv):
            break
        time.sleep(0.05)
    assert GATE.is_busy(conv) is False
    detail = client.get(f"/api/conversations/{conv}").json()
    assert detail["messages"][-1]["content"] == "saved after drop"


def test_stop_still_cancels_generation(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    started = threading.Event()

    def slow(
        base_url: str, model: str, messages: list[dict[str, str]], think: bool
    ) -> Iterator[tuple[str, str]]:
        started.set()
        for _ in range(80):
            time.sleep(0.05)
            yield ("content", "x")

    monkeypatch.setattr("ember.chat.stream_chat", slow)
    conv = _conv(client)
    holder: dict[str, Any] = {}

    def run_first() -> None:
        holder["r"] = client.post(
            f"/api/conversations/{conv}/messages",
            json={"content": "long job", "model": "llama3.2-4k", "kb": "none"},
        )

    worker = threading.Thread(target=run_first)
    worker.start()
    assert started.wait(3)
    stopped = client.post(f"/api/conversations/{conv}/stop")
    assert stopped.status_code == 200 and stopped.json()["stopped"] is True
    worker.join(5)
    assert GATE.is_busy(conv) is False
    detail = client.get(f"/api/conversations/{conv}").json()
    assert "stopped" in detail["messages"][-1]["content"]


def test_worker_crash_releases_lock(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(
        base_url: str, model: str, messages: list[dict[str, str]], think: bool
    ) -> Iterator[tuple[str, str]]:
        raise AttributeError("'NoneType' object has no attribute 'peek'")
        yield ("content", "no")  # pragma: no cover

    monkeypatch.setattr("ember.chat.stream_chat", boom)
    conv = _conv(client)
    r = client.post(
        f"/api/conversations/{conv}/messages", json={"content": "hello", "model": "llama3.2-4k", "kb": "none"}
    )
    assert r.status_code == 200
    assert GATE.is_busy(conv) is False
    detail = client.get(f"/api/conversations/{conv}").json()
    assert detail["messages"][-1]["role"] == "assistant"


def test_failed_login_keeps_audit_rows(client: TestClient, settings: Any) -> None:
    bad = client.post("/api/login", json={"username": "matt", "password": "nope-nope-nope"})
    assert bad.status_code == 401
    with connect(settings.db_path) as conn:
        fails = conn.execute("SELECT event, detail FROM audit WHERE event = 'login_fail'").fetchall()
    assert fails
    assert all("nope-nope-nope" not in str(row["detail"]) for row in fails)
    for _ in range(5):
        client.post("/api/login", json={"username": "matt", "password": "nope-nope-nope"})
    locked = client.post("/api/login", json={"username": "matt", "password": ADMIN_PW})
    assert locked.status_code == 401
    with connect(settings.db_path) as conn:
        locked_rows = conn.execute("SELECT event FROM audit WHERE event = 'login_locked'").fetchall()
    assert locked_rows


def test_auth_request_log_omits_secrets(client: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="ember")
    secret = "super-secret-password"
    r = client.post("/api/login", json={"username": "matt", "password": secret})
    assert r.status_code == 401
    blob = caplog.text
    assert "http method=POST path=/api/login status=401" in blob
    assert secret not in blob
    assert "password" not in blob.lower()
    cookie = client.post("/api/login", json={"username": "matt", "password": ADMIN_PW}).headers.get("set-cookie", "")
    token = cookie.split("=", 1)[-1].split(";", 1)[0]
    client.get("/api/me")
    assert token
    assert token not in caplog.text
    assert ADMIN_PW not in caplog.text


def test_mobile_auth_markup_and_client_409_handling(client: TestClient) -> None:
    html = client.get("/").text
    assert 'autocapitalize="none"' in html
    assert 'autocorrect="off"' in html
    js = client.get("/static/app.js").text
    assert "e.status === 409" in js
    assert "showBusyReply()" in js
    assert "_(no reply)_" in js
    assert "replaceState" in js
    assert "errorDetail" in js
    account = client.get("/static/account.js").text
    assert "scrollIntoView" in account
    assert "clearAuthHash" in account
    taken = client.post("/api/signup", json={
        "username": "matt", "password": "another-pass-1", "display_name": "Matt",
        "email": "matt@home.lan", "question": "What was the name of your first pet?", "answer": "rex",
    })
    assert taken.status_code == 400
    assert "Sign in" in taken.json()["detail"]


def test_heartbeat_ping_during_slow_stream(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("ember.config.STREAM_HEARTBEAT_SEC", 0.2)
    monkeypatch.setattr("ember.config.STREAM_DISCONNECT_POLL_SEC", 0.1)

    def slow(
        base_url: str, model: str, messages: list[dict[str, str]], think: bool
    ) -> Iterator[tuple[str, str]]:
        time.sleep(0.55)
        yield ("content", "late")

    monkeypatch.setattr("ember.chat.stream_chat", slow)
    conv = _conv(client)
    r = client.post(
        f"/api/conversations/{conv}/messages", json={"content": "wait", "model": "llama3.2-4k", "kb": "none"}
    )
    assert r.status_code == 200
    assert '"type":"ping"' in r.text
    assert "late" in r.text


def test_recovery_fail_audit_is_kept(client: TestClient, settings: Any) -> None:
    from tests.test_accounts import Q, _signup

    made = _signup(client)
    assert made.status_code == 200  # type: ignore[attr-defined]
    client.post("/api/logout")
    bad = client.post("/api/recover/password/start", json={"username": "nobody"})
    assert bad.status_code == 400
    with connect(settings.db_path) as conn:
        rows = conn.execute("SELECT event FROM audit WHERE event = 'recover_pw_fail'").fetchall()
    assert rows
    assert Q
