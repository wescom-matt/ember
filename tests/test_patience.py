"""Big models and big contexts: long waits are allowed, dead ones are noticed, Stop always works."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from ember import budget, config, httpjson, ollama, patience, pump
from ember.gate import GATE, Cancelled, bind_turn, set_window, unbind_turn

URL_OFF = "http://127.0.0.1:1"
CONV = 7001


class _Quiet(BaseHTTPRequestHandler):
    """Like Ollama reading a long prompt: not even headers until the first word."""

    delay = 1.0

    def do_POST(self) -> None:  # noqa: N802
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        time.sleep(self.delay)
        try:
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"message":{"content":"hello"}}\n{"done":true}\n')
        except OSError:
            return  # the caller hung up, which is what some tests want

    def do_GET(self) -> None:  # noqa: N802
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps({"models": []}).encode())

    def log_message(self, *_a: object) -> None:
        return


@pytest.fixture()
def quiet() -> Iterator[Any]:
    servers = []

    def start(delay: float) -> str:
        server = ThreadingHTTPServer(("127.0.0.1", 0), type("Q", (_Quiet,), {"delay": delay}))
        servers.append(server)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{server.server_address[1]}"

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


@pytest.fixture()
def turn(monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    monkeypatch.setattr(ollama, "show_model", lambda url, model: {"details": {"parameter_size": "25.2B"}})
    lease = GATE.begin(CONV)
    bind_turn(CONV, lease.cancel)
    yield lease
    unbind_turn()
    GATE.release(CONV)


def _ask(url: str) -> list[tuple[str, Any]]:
    return list(ollama.stream_chat(url, "big:26b", [{"role": "user", "content": "x"}], False))


def test_small_models_keep_the_normal_limits() -> None:
    for params, window in ((3.2, 16_384), (9.0, 8_192), (None, 8_192)):
        got = patience.for_model(params, window)
        assert (got.silent, got.turn) == (config.OLLAMA_STREAM_IDLE_TIMEOUT_SEC, config.OLLAMA_STREAM_WALL_TIMEOUT_SEC)


@pytest.mark.parametrize(("params", "window"), [(25.2, 8_192), (25.2, 32_768), (9.0, 32_768), (None, 32_768)])
def test_slow_work_gets_time_to_finish_but_never_forever(params: float | None, window: int) -> None:
    got = patience.for_model(params, window)
    reading = window / (patience.read_rate(params, window) or 40)
    assert got.silent >= min(patience.MAX_SILENT_SEC, 2 * reading)
    assert config.OLLAMA_STREAM_IDLE_TIMEOUT_SEC < got.silent <= patience.MAX_SILENT_SEC
    assert got.silent < got.turn <= patience.MAX_TURN_SEC


def test_no_window_can_pass_the_ceilings() -> None:
    got = patience.for_model(400.0, budget.MAX_CTX)
    assert got == patience.Patience(patience.MAX_SILENT_SEC, patience.MAX_TURN_SEC)


def test_stop_works_while_the_model_is_still_reading(turn: Any, quiet: Any) -> None:
    url = quiet(20)
    threading.Timer(0.5, GATE.stop, (CONV,)).start()
    started = time.monotonic()
    with pytest.raises(Cancelled):
        _ask(url)
    assert time.monotonic() - started < 3


def test_stop_works_for_planning_calls_too(turn: Any, quiet: Any) -> None:
    url = quiet(20)
    threading.Timer(0.5, GATE.stop, (CONV,)).start()
    started = time.monotonic()
    with pytest.raises(Cancelled):
        ollama.complete(url, "big:26b", [{"role": "user", "content": "x"}], 10)
    assert time.monotonic() - started < 3


def test_watchdog_ends_the_wait_when_ollama_is_gone(turn: Any, quiet: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(patience, "WATCH_EVERY_SEC", 0.1)
    monkeypatch.setattr(ollama, "loaded_models", lambda url: None)
    url = quiet(20)
    started = time.monotonic()
    with pytest.raises(RuntimeError, match="stopped answering"):
        _ask(url)
    assert time.monotonic() - started < 5
    assert not turn.cancel.is_set()  # reported as a failure, not as the user pressing Stop


def test_watchdog_leaves_slow_but_living_work_alone(turn: Any, quiet: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(patience, "WATCH_EVERY_SEC", 0.05)
    answers = iter([None, None, None, None, None, []] * 40)  # five misses, then an answer
    monkeypatch.setattr(ollama, "loaded_models", lambda url: next(answers))
    assert _ask(quiet(1.5)) == [("content", "hello")]
    assert not [t for t in threading.enumerate() if t.name == f"ember-alive-{CONV}" and not t.join(1) and t.is_alive()]


def _run_turn(monkeypatch: pytest.MonkeyPatch, extra: int) -> tuple[list[bytes], bool]:
    """A turn that outlasts the normal limit, with or without permission to."""
    monkeypatch.setattr(config, "OLLAMA_STREAM_WALL_TIMEOUT_SEC", 1)
    conv = CONV + 1
    lease = GATE.begin(conv)

    def source() -> Iterator[bytes]:
        GATE.allow(extra)
        for _ in range(20):
            if lease.cancel.wait(0.1):
                return
        yield b"done"

    class Here:
        app = None

        async def is_disconnected(self) -> bool:
            return False

    async def collect() -> list[bytes]:
        return [chunk async for chunk in pump.pump(Here(), conv, source())]  # type: ignore[arg-type]

    try:
        return asyncio.run(collect()), lease.cancel.is_set()
    finally:
        GATE.release(conv)


def test_a_slow_model_may_outlast_the_normal_turn_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    chunks, cancelled = _run_turn(monkeypatch, 30)
    assert chunks[-1] == b"done"
    assert not cancelled


def test_a_normal_turn_is_still_cut_off(monkeypatch: pytest.MonkeyPatch) -> None:
    chunks, cancelled = _run_turn(monkeypatch, 0)
    assert b"done" not in chunks
    assert cancelled


def test_the_wait_is_announced_with_a_time(turn: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ollama, "is_loaded", lambda url, model: False)
    monkeypatch.setattr(patience, "_MEASURED", {})
    monkeypatch.setattr(patience, "_LAST_READ", {})
    set_window(32_768)
    long = [{"role": "user", "content": "word " * 14_000}]
    assert ollama.wait_status(URL_OFF, "big:26b", "Writing…") == "Loading big:26b from disk into memory…"
    assert ollama.wait_seconds(URL_OFF, "big:26b", long) > 300
    assert ollama.wait_seconds(URL_OFF, "big:26b", long[:0]) == 0


def test_the_wait_is_learned_from_real_replies(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(patience, "_MEASURED", {})
    monkeypatch.setattr(patience, "_LAST_READ", {})
    first, other = "a" * 28_000, "b" * 28_000
    guess = patience.reading_seconds("m:26b", 25.2, 16_384, first, 8_000)
    assert patience.learn("m:26b", 16_384, first, 8_000, 80.0) == 8_000
    assert patience.reading_seconds("m:26b", 25.2, 16_384, other, 8_000) == 80 != guess
    assert patience.reading_seconds("m:26b", 25.2, 16_384, first + "more", 8_001) == 0  # it still has nearly all of it
    patience.learn("m:26b", 16_384, first + "more", 8_001, 2.0)  # and that quick read must not spoil the next guess
    assert patience.reading_seconds("m:26b", 25.2, 16_384, other, 8_000) == 80
    half = first[:14_000] + other[:14_000]
    assert 38 <= patience.reading_seconds("m:26b", 25.2, 16_384, half, 8_000) <= 41


def test_connections_ignore_a_proxy_setting(quiet: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:9")
    assert httpjson.call_json(quiet(0) + "/api/ps", None, 3) == {"models": []}


def test_the_picker_offers_32k_and_the_reading_speed(monkeypatch: pytest.MonkeyPatch) -> None:
    shown = {"details": {"parameter_size": "25.2B"}, "model_info": {"gemma4.context_length": 262_144}}
    monkeypatch.setattr(ollama, "show_model", lambda url, model: shown)
    row = ollama.enrich_models("http://127.0.0.1:1", [{"name": "big:26b", "parameter_size": "25.2B"}])[0]
    assert row["ctx_choices"][-1] == 32_768  # 128K only for smaller models
    assert row["ctx"] == 16_384
    assert row["read_rates"]["32768"] == patience.READ_BIG[1]


def test_a_failed_lookup_is_not_waited_for_again_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []

    def down(url: str, payload: Any, timeout: int) -> dict[str, Any]:
        calls.append(url)
        raise RuntimeError("request timed out")

    ollama.clear_meta_cache()
    monkeypatch.setattr(ollama, "call_json", down)
    for _ in range(3):
        assert ollama.show_model("http://127.0.0.1:1", "m") == {}
    assert len(calls) == 1
    monkeypatch.setattr(ollama, "FAIL_TTL_SEC", 0.0)
    ollama.clear_meta_cache()
    ollama.show_model("http://127.0.0.1:1", "m")
    ollama.show_model("http://127.0.0.1:1", "m")
    assert len(calls) == 3
    ollama.clear_meta_cache()


def test_reading_slows_down_with_size_and_context() -> None:
    for params in (1.9, 4.2, 9.0, 25.2):
        rates = [patience.read_rate(params, c) for c in budget.CTX_CHOICES]
        assert rates == sorted(rates, reverse=True) and rates[-1] > 0
    assert patience.read_rate(None, 8_192) == 0


@pytest.mark.parametrize("params", [1.9, 4.2, 9.0, 25.2])
def test_every_size_on_offer_can_be_read_in_time(params: float) -> None:
    for ctx in budget.ctx_choices(262_144, params, "qwen3.5"):
        loading = 60 if params < 10 else patience.LOAD_SEC
        need = loading + 0.85 * ctx / patience.read_rate(params, ctx)
        assert patience.for_model(params, ctx).silent >= min(1.1 * need, patience.MAX_SILENT_SEC) >= need
