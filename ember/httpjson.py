"""Timed, size-capped JSON HTTP to loopback services only (adapted from nomad-search)."""

from __future__ import annotations

import http.client
import json
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from typing import Any, NoReturn

from ember.config import (
    MAX_HTTP_BYTES,
    OLLAMA_STREAM_POLL_SEC,
    OLLAMA_STREAM_WALL_TIMEOUT_SEC,
    require_loopback_url,
)
from ember.gate import check_cancel

MAX_LINE_BYTES = 1_000_000


def _check_origin(url: str) -> None:
    parts = url.split("/", 3)
    if len(parts) < 3:
        raise ValueError("bad url")
    require_loopback_url(f"{parts[0]}//{parts[2]}", "request url")


def _request(url: str, payload: dict[str, Any] | None) -> urllib.request.Request:
    _check_origin(url)
    headers = {"Accept": "application/json", "User-Agent": "ember/1"}
    data = None
    method = "GET"
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
        headers["Content-Type"] = "application/json"
        method = "POST"
    return urllib.request.Request(url, data=data, headers=headers, method=method)  # noqa: S310 - loopback http checked above


def _http_error(exc: urllib.error.HTTPError) -> RuntimeError:
    try:
        body = exc.read(300)
    except OSError:
        body = b""
    detail = body.decode("utf-8", "replace").strip().replace("\n", " ")[:200]
    return RuntimeError(f"HTTP {exc.code}: {detail or exc.reason}")


def _set_read_timeout(response: Any, timeout_sec: float) -> None:
    fp = getattr(response, "fp", None)
    raw = getattr(fp, "raw", None)
    sock = getattr(raw, "_sock", None)
    if sock is not None:
        sock.settimeout(timeout_sec)


_CLOSED_READ = (OSError, ValueError, AttributeError, http.client.IncompleteRead, http.client.HTTPException)


def _close_response(response: Any) -> None:
    try:
        response.close()
    except (OSError, ValueError, AttributeError):
        return


def _raise_read_error(exc: BaseException, prefix: str) -> NoReturn:
    check_cancel()
    raise RuntimeError(f"{prefix}: {exc}") from exc


def _open(url: str, payload: dict[str, Any] | None, timeout_sec: int) -> Any:
    request = _request(url, payload)
    try:
        return urllib.request.urlopen(request, timeout=timeout_sec)  # noqa: S310 # nosec B310
    except urllib.error.HTTPError as exc:
        raise _http_error(exc) from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"request failed: {exc.reason}") from exc
    except TimeoutError as exc:
        raise RuntimeError("request timed out") from exc


def _read_capped(response: Any, limit: int, idle_sec: int, wall_sec: int) -> bytes:
    _set_read_timeout(response, float(OLLAMA_STREAM_POLL_SEC))
    started = time.monotonic()
    last = started
    chunks: list[bytes] = []
    total = 0
    max_iters = int(wall_sec / OLLAMA_STREAM_POLL_SEC) + int(idle_sec / OLLAMA_STREAM_POLL_SEC) + 8
    for _ in range(max_iters):
        check_cancel()
        if time.monotonic() - started > wall_sec:
            raise RuntimeError("request exceeded time limit")
        try:
            piece = response.read(min(65_536, limit + 1 - total))
        except TimeoutError:
            if time.monotonic() - last > idle_sec:
                raise RuntimeError("request timed out") from None
            continue
        except _CLOSED_READ as exc:
            _raise_read_error(exc, "request failed")
        if not piece:
            return b"".join(chunks)
        last = time.monotonic()
        chunks.append(piece)
        total += len(piece)
        if total > limit:
            raise RuntimeError("response too large")
    raise RuntimeError("request exceeded time limit")


def call_json(url: str, payload: dict[str, Any] | None, timeout_sec: int) -> dict[str, Any]:
    wall = max(timeout_sec, OLLAMA_STREAM_WALL_TIMEOUT_SEC if timeout_sec >= 60 else timeout_sec)
    response = _open(url, payload, timeout_sec)
    try:
        raw = _read_capped(response, MAX_HTTP_BYTES, timeout_sec, wall)
    finally:
        _close_response(response)
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError("response was not JSON") from exc
    if not isinstance(data, dict):
        raise RuntimeError("response JSON must be an object")
    return data


def _parse_line(line: bytes) -> dict[str, Any] | None:
    line = line.strip()
    if not line:
        return None
    try:
        item = json.loads(line.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError("stream sent bad JSON") from exc
    return item if isinstance(item, dict) else None


def stream_ndjson(
    url: str,
    payload: dict[str, Any],
    timeout_sec: int,
    max_lines: int,
    wall_sec: int | None = None,
) -> Iterator[dict[str, Any]]:
    """Yield JSON objects from a newline-delimited stream, with idle and wall-clock caps."""
    wall = timeout_sec if wall_sec is None else wall_sec
    response = _open(url, payload, timeout_sec)
    from ember.gate import GATE

    GATE.attach_closer(lambda: _close_response(response))
    try:
        yield from _read_ndjson(response, timeout_sec, wall, max_lines)
    finally:
        GATE.attach_closer(None)
        _close_response(response)


def _read_ndjson(response: Any, idle_sec: int, wall_sec: int, max_lines: int) -> Iterator[dict[str, Any]]:
    _set_read_timeout(response, float(OLLAMA_STREAM_POLL_SEC))
    started = time.monotonic()
    last = started
    got = 0
    max_iters = max_lines + int(wall_sec / OLLAMA_STREAM_POLL_SEC) + int(idle_sec / OLLAMA_STREAM_POLL_SEC) + 8
    for _ in range(max_iters):
        check_cancel()
        if time.monotonic() - started > wall_sec:
            raise RuntimeError("stream exceeded time limit")
        try:
            line = response.readline(MAX_LINE_BYTES)
        except TimeoutError:
            if time.monotonic() - last > idle_sec:
                raise RuntimeError("request timed out") from None
            continue
        except _CLOSED_READ as exc:
            _raise_read_error(exc, "stream failed")
        if not line:
            return
        last = time.monotonic()
        item = _parse_line(line)
        if item is None:
            continue
        got += 1
        if got > max_lines:
            raise RuntimeError("stream exceeded line limit")
        yield item
    raise RuntimeError("stream exceeded time limit")
