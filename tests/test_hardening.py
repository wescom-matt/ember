"""Regression tests for duplicate sends, stalled streams, bad prompts, and weak KB hits."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ember import config, httpjson, kb, ollama
from ember.gate import GATE, Cancelled, bind_turn, unbind_turn
from ember.kb import NomadKB, _keep_hits
from ember.textcheck import clean_message
from tests.conftest import ADMIN_PW, login


def _events(text: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def _conv(client: TestClient) -> int:
    login(client, "matt", ADMIN_PW)
    return int(client.post("/api/conversations", json={"kb": "none"}).json()["id"])


def test_clean_message_rejects_empty_controls_and_spam() -> None:
    assert clean_message("  hello\nthere  ") == "hello\nthere"
    with pytest.raises(ValueError, match="type a message"):
        clean_message(" \n\t  ")
    with pytest.raises(ValueError, match="type a message"):
        clean_message("\x00\x01\x02")
    assert "\x00" not in clean_message("ok\x00now")
    with pytest.raises(ValueError, match="too long"):
        clean_message("x" * (config.MAX_MESSAGE_CHARS + 1))
    with pytest.raises(ValueError, match="spam"):
        clean_message("a" * 401)


def test_empty_and_control_prompts_are_rejected(client: TestClient) -> None:
    conv = _conv(client)
    for content in ("   ", "\x00\x01", "\n\t"):
        r = client.post(f"/api/conversations/{conv}/messages", json={"content": content, "model": "llama3.2-4k"})
        assert r.status_code in (400, 422)
    r = client.post(
        f"/api/conversations/{conv}/messages",
        json={"content": "hello\x00world", "model": "llama3.2-4k", "kb": "none"},
    )
    assert r.status_code == 200
    detail = client.get(f"/api/conversations/{conv}").json()
    assert detail["messages"][0]["content"] == "helloworld"


def test_duplicate_send_while_busy_is_rejected(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    started = threading.Event()
    release = threading.Event()

    def slow(
        base_url: str, model: str, messages: list[dict[str, str]], think: bool
    ) -> Iterator[tuple[str, str]]:
        started.set()
        release.wait(5)
        yield ("content", "done")

    monkeypatch.setattr("ember.chat.stream_chat", slow)
    conv = _conv(client)
    first: dict[str, Any] = {}

    def run_first() -> None:
        first["r"] = client.post(
            f"/api/conversations/{conv}/messages",
            json={"content": "filter water", "model": "llama3.2-4k", "kb": "none"},
        )

    worker = threading.Thread(target=run_first)
    worker.start()
    assert started.wait(3)
    busy = client.get(f"/api/conversations/{conv}").json()
    assert busy["conversation"]["busy"] is True
    second = client.post(
        f"/api/conversations/{conv}/messages",
        json={"content": "filter water", "model": "llama3.2-4k", "kb": "none"},
    )
    assert second.status_code == 409
    assert "still answering" in second.json()["detail"]
    release.set()
    worker.join(5)
    assert first["r"].status_code == 200
    detail = client.get(f"/api/conversations/{conv}").json()
    roles = [m["role"] for m in detail["messages"]]
    assert roles == ["user", "assistant"]
    assert detail["conversation"]["busy"] is False


def test_stop_releases_lock_and_saves_stub(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    started = threading.Event()

    def slow(
        base_url: str, model: str, messages: list[dict[str, str]], think: bool
    ) -> Iterator[tuple[str, str]]:
        started.set()
        for _ in range(50):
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
    assert not GATE.is_busy(conv)
    detail = client.get(f"/api/conversations/{conv}").json()
    assert detail["messages"][-1]["role"] == "assistant"
    assert "stopped" in detail["messages"][-1]["content"]


def test_client_abort_closes_upstream(monkeypatch: pytest.MonkeyPatch) -> None:
    closed = {"v": False}
    started = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length") or 0)
            self.rfile.read(length)
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson")
            self.end_headers()
            started.set()
            try:
                for _ in range(40):
                    self.wfile.write(b'{"message":{"content":"x"}}\n')
                    self.wfile.flush()
                    time.sleep(0.05)
            except (BrokenPipeError, ConnectionResetError, OSError):
                closed["v"] = True
                return
            closed["v"] = True

        def log_message(self, *_a: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = int(server.server_address[1])
    cancel = threading.Event()
    bind_turn(1, cancel)
    try:
        gen = ollama.stream_chat(f"http://127.0.0.1:{port}", "m", [{"role": "user", "content": "q"}], False)
        next(gen)
        assert started.wait(2)
        cancel.set()
        with pytest.raises(Cancelled):
            next(gen)
        gen.close()
    finally:
        unbind_turn()
        server.shutdown()
        server.server_close()
    assert closed["v"] is True


class _StallHandler(BaseHTTPRequestHandler):
    mode = "stall"

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length)
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.end_headers()
        if self.mode == "stall":
            time.sleep(2.5)
            return
        if self.mode == "slow":
            for _ in range(20):
                self.wfile.write(b'{"message":{"content":"z"}}\n')
                self.wfile.flush()
                time.sleep(0.15)
            self.wfile.write(b'{"done":true}\n')
            return
        self.wfile.write(b"not-json\n")

    def log_message(self, *_a: object) -> None:
        return


def _serve(mode: str) -> tuple[ThreadingHTTPServer, int]:
    handler = type("H", (_StallHandler,), {"mode": mode})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, int(server.server_address[1])


def test_stalled_stream_hits_idle_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "OLLAMA_STREAM_IDLE_TIMEOUT_SEC", 1)
    monkeypatch.setattr(config, "OLLAMA_STREAM_WALL_TIMEOUT_SEC", 4)
    monkeypatch.setattr(httpjson, "OLLAMA_STREAM_POLL_SEC", 0.2)
    server, port = _serve("stall")
    try:
        with pytest.raises(RuntimeError, match="timed out"):
            list(httpjson.stream_ndjson(f"http://127.0.0.1:{port}/api/chat", {"x": 1}, 1, 100, 4))
    finally:
        server.shutdown()
        server.server_close()


def test_wall_clock_timeout_on_slow_stream(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(httpjson, "OLLAMA_STREAM_POLL_SEC", 0.2)
    server, port = _serve("slow")
    try:
        with pytest.raises(RuntimeError, match="time limit"):
            list(httpjson.stream_ndjson(f"http://127.0.0.1:{port}/api/chat", {"x": 1}, 2, 100, 1))
    finally:
        server.shutdown()
        server.server_close()


def test_bad_json_stream_errors() -> None:
    server, port = _serve("bad")
    try:
        with pytest.raises(RuntimeError, match="bad JSON"):
            list(httpjson.stream_ndjson(f"http://127.0.0.1:{port}/api/chat", {"x": 1}, 2, 100, 3))
    finally:
        server.shutdown()
        server.server_close()


def test_hung_turn_releases_lock(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(
        base_url: str, model: str, messages: list[dict[str, str]], think: bool
    ) -> Iterator[tuple[str, str]]:
        raise RuntimeError("ollama hung")
        yield ("content", "no")  # pragma: no cover

    monkeypatch.setattr("ember.chat.stream_chat", boom)
    conv = _conv(client)
    r = client.post(
        f"/api/conversations/{conv}/messages", json={"content": "hello", "model": "llama3.2-4k", "kb": "none"}
    )
    assert r.status_code == 200
    kinds = [e["type"] for e in _events(r.text)]
    assert "error" in kinds
    assert GATE.is_busy(conv) is False
    detail = client.get(f"/api/conversations/{conv}").json()
    assert detail["messages"][-1]["role"] == "assistant"


def test_low_signal_kb_hits_are_dropped() -> None:
    profile = {
        "score": 0.71,
        "title": "User Bon Gart",
        "path": "https://electronics.stackexchange.com/users/123/bon-gart",
        "source": "stackexchange",
        "text": "Member for 8 years. Last seen last week. capacitor plague, not fit for use.",
    }
    weak = {"score": 0.31, "title": "Unrelated", "path": "p", "source": "wiki", "text": "A vague page about things."}
    good = {
        "score": 0.66,
        "title": "Water filtration",
        "path": "water",
        "source": "cdc",
        "text": "Boil water or use a filter to make it safer to drink.",
    }
    kept = _keep_hits("can you help me fix a system?", [profile, weak, good])
    assert kept == []
    kept = _keep_hits("how do I filter water for drinking?", [profile, weak, good])
    assert [h["title"] for h in kept] == ["Water filtration"]
    overlap = dict(good, title="Fix a failed power system", text="Check the fuse, then the battery.")
    kept = _keep_hits("can you help me fix a system?", [profile, overlap])
    assert [h["title"] for h in kept] == ["Fix a failed power system"]


def test_nomad_search_filters_profile_hits(monkeypatch: pytest.MonkeyPatch) -> None:
    nomad = NomadKB("http://127.0.0.1:11434", "http://127.0.0.1:6333")

    def fake_embed(query: str) -> list[float]:
        return [0.0] * kb.NOMAD_VECTOR_SIZE

    def fake_call(url: str, payload: dict[str, Any] | None, timeout_sec: int) -> dict[str, Any]:
        return {
            "result": [
                {
                    "score": 0.7,
                    "payload": {
                        "full_title": "User Bon Gart",
                        "article_path": "https://electronics.stackexchange.com/users/9/bon-gart",
                        "archive_title": "stackexchange",
                        "text": "Member for 3 years. Last seen yesterday. capacitor plague.",
                    },
                }
            ]
        }

    monkeypatch.setattr(nomad, "_embed", fake_embed)
    monkeypatch.setattr(kb, "call_json", fake_call)
    assert nomad.search("can you help me fix a system?", 4) == []


def test_empty_kb_degrades_with_notice(client: TestClient, kb: Any, fake_ollama: dict[str, Any]) -> None:
    kb.search = lambda query, top_k: []  # type: ignore[method-assign]
    login(client, "matt", ADMIN_PW)
    conv = client.post("/api/conversations", json={"kb": "nomad"}).json()
    r = client.post(
        f"/api/conversations/{conv['id']}/messages",
        json={"content": "can you help me fix a system?", "model": "llama3.2-4k", "kb": "nomad"},
    )
    events = _events(r.text)
    notices = [e.get("text") for e in events if e["type"] == "notice"]
    assert any("No strong knowledge-base match" in (t or "") for t in notices)
    assert events[-1]["type"] == "done"
    system = fake_ollama["messages"][0]["content"]
    assert "No matching passages were found" in system
