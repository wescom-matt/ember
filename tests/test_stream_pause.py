"""A pause inside an Ollama reply must not fail the read, and Stop must still cut it."""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager

import pytest

from ember import httpjson
from ember.gate import GATE, Cancelled, bind_turn, unbind_turn


def _chunk(data: bytes) -> bytes:
    return b"%x\r\n%s\r\n" % (len(data), data)


@contextmanager
def _server(first: bytes, pause: float, rest: bytes) -> Iterator[str]:
    """Send one chunk, go quiet for `pause` seconds, then finish the reply."""
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    done = threading.Event()

    def run() -> None:
        conn, _ = listener.accept()
        with conn:
            conn.recv(65_536)
            try:
                conn.sendall(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n" + _chunk(first))
                done.wait(pause)
                conn.sendall(_chunk(rest) + b"0\r\n\r\n")
            except OSError:
                return

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{listener.getsockname()[1]}/api/chat"
    finally:
        done.set()
        thread.join(5)
        listener.close()


def _stream(url: str) -> list[int]:
    return [item["n"] for item in httpjson.stream_ndjson(url, {}, 30, 100)]


def _call(url: str) -> list[int]:
    return [httpjson.call_json(url, {}, 30)["n"]]


@pytest.mark.parametrize("pause", [0.2, 3.0])
def test_stream_survives_pause(pause: float) -> None:
    with _server(b'{"n":1}\n', pause, b'{"n":2}\n') as url:
        assert _stream(url) == [1, 2]


@pytest.mark.parametrize("pause", [0.2, 3.0])
def test_call_json_survives_pause(pause: float) -> None:
    with _server(b'{"n":', pause, b"7}") as url:
        assert _call(url) == [7]


@pytest.mark.parametrize("read", [_stream, _call])
def test_stop_interrupts_a_quiet_read(read: Callable[[str], list[int]]) -> None:
    GATE.reset()
    lease = GATE.begin(1)
    bind_turn(1, lease.cancel)
    timer = threading.Timer(1.5, GATE.stop, args=(1,))
    try:
        with _server(b'{"n":1}\n' if read is _stream else b'{"n":', 20, b"1}\n") as url:
            started = time.monotonic()
            timer.start()
            with pytest.raises(Cancelled):
                read(url)
            assert time.monotonic() - started < 5
    finally:
        timer.cancel()
        unbind_turn()
        GATE.release(1)
