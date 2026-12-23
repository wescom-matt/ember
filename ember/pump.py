"""Move a sync NDJSON generator to the client. Only Stop cancels the turn."""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass, field

from fastapi import HTTPException, Request

from ember import config
from ember.db import connect
from ember.gate import GATE, BusyError, Cancelled, bind_turn, set_window, unbind_turn

LOG = logging.getLogger("ember.pump")
_SENTINEL = object()
_PING = b'{"type":"ping"}\n'


@dataclass
class _Pipe:
    queue: asyncio.Queue[object]
    loop: asyncio.AbstractEventLoop
    cancel: threading.Event
    client_gone: threading.Event = field(default_factory=threading.Event)
    outcome: str = "running"
    window: int = 0


def begin_or_409(conv_id: int) -> None:
    try:
        GATE.begin(conv_id)
    except BusyError as exc:
        raise HTTPException(status_code=409, detail=exc.message) from exc


async def pump(request: Request, conv_id: int, source: Iterator[bytes]) -> AsyncIterator[bytes]:
    """Yield stream chunks until the source ends. A dropped browser does not cancel Ollama."""
    cancel = GATE.cancel_event(conv_id)
    if cancel is None:
        GATE.release(conv_id)
        return
    pipe = _Pipe(asyncio.Queue(maxsize=config.STREAM_QUEUE_MAX), asyncio.get_running_loop(), cancel)
    pipe.window = _chosen_window(request, conv_id)
    worker = threading.Thread(
        target=_run_source, args=(conv_id, source, pipe), name=f"ember-turn-{conv_id}", daemon=True
    )
    worker.start()
    reason = "completed"
    try:
        async for chunk in _drain(request, conv_id, pipe):
            yield chunk
        if pipe.outcome != "running":
            reason = pipe.outcome
    except (GeneratorExit, asyncio.CancelledError):
        reason = "client_disconnected"
        pipe.client_gone.set()
        raise
    finally:
        await _finish_pump(conv_id, worker, pipe, reason)


def _chosen_window(request: Request, conv_id: int) -> int:
    settings = getattr(getattr(getattr(request, "app", None), "state", None), "settings", None)
    if settings is None:
        return 0
    with connect(settings.db_path) as conn:
        row = conn.execute("SELECT ctx FROM conversations WHERE id = ?", (conv_id,)).fetchone()
    return int(row["ctx"]) if row else 0


async def _finish_pump(conv_id: int, worker: threading.Thread, pipe: _Pipe, reason: str) -> None:
    if reason == "client_disconnected" or pipe.client_gone.is_set():
        LOG.info("conversation %s stream ended: client disconnected; turn continues", conv_id)
        watcher = threading.Thread(
            target=_watch_worker, args=(worker, conv_id), name=f"ember-watch-{conv_id}", daemon=True
        )
        watcher.start()
        return
    if reason == "wall_timeout":
        LOG.warning("conversation %s stream ended: wall-clock timeout", conv_id)
        pipe.cancel.set()
        GATE.stop(conv_id)
    elif reason == "stopped":
        LOG.info("conversation %s stream ended: stopped", conv_id)
    else:
        LOG.info("conversation %s stream ended: %s", conv_id, reason)
    join_for = float(config.OLLAMA_STREAM_WALL_TIMEOUT_SEC + config.STREAM_WORKER_JOIN_SEC)
    await asyncio.to_thread(worker.join, join_for)
    if worker.is_alive():
        LOG.warning("turn worker for conversation %s did not stop in time", conv_id)
        GATE.release(conv_id)


def _watch_worker(worker: threading.Thread, conv_id: int) -> None:
    join_for = float(config.OLLAMA_STREAM_WALL_TIMEOUT_SEC + config.STREAM_WORKER_JOIN_SEC)
    worker.join(join_for)
    if worker.is_alive():
        LOG.warning("turn worker for conversation %s still running after disconnect", conv_id)


def _run_source(conv_id: int, source: Iterator[bytes], pipe: _Pipe) -> None:
    bind_turn(conv_id, pipe.cancel)
    set_window(pipe.window)
    try:
        for chunk in source:
            if pipe.cancel.is_set():
                pipe.outcome = "stopped"
                break
            _put(pipe, chunk)
        if pipe.outcome == "running":
            pipe.outcome = "stopped" if pipe.cancel.is_set() else "completed"
    except Cancelled:
        pipe.outcome = "stopped"
        LOG.info("conversation %s turn cancelled", conv_id)
    except Exception:
        pipe.outcome = "error"
        LOG.exception("turn worker failed for conversation %s", conv_id)
        _put(pipe, _error_event())
    finally:
        _close_source(source)
        unbind_turn()
        GATE.release(conv_id)
        LOG.info("conversation %s turn ended: %s", conv_id, pipe.outcome)
        _put(pipe, _SENTINEL)


def _put(pipe: _Pipe, item: object) -> None:
    if pipe.client_gone.is_set() and item is not _SENTINEL:
        return
    if pipe.loop.is_closed():
        pipe.client_gone.set()
        return
    try:
        fut = asyncio.run_coroutine_threadsafe(pipe.queue.put(item), pipe.loop)
        fut.result(timeout=config.STREAM_PUT_TIMEOUT_SEC)
    except Exception:
        pipe.client_gone.set()
        LOG.info("client stopped reading the reply stream; turn continues")


async def _drain(request: Request, conv_id: int, pipe: _Pipe) -> AsyncIterator[bytes]:
    loop = asyncio.get_running_loop()
    started = loop.time()
    last_ping = started
    idle_loops = int(config.OLLAMA_STREAM_WALL_TIMEOUT_SEC / config.STREAM_DISCONNECT_POLL_SEC) + 4
    max_iters = config.OLLAMA_MAX_STREAM_LINES + idle_loops
    for _ in range(max_iters):
        if loop.time() - started > config.OLLAMA_STREAM_WALL_TIMEOUT_SEC:
            pipe.outcome = "wall_timeout"
            return
        if await request.is_disconnected():
            pipe.client_gone.set()
            pipe.outcome = "client_disconnected"
            LOG.info("client disconnected from conversation %s", conv_id)
            return
        try:
            item = await asyncio.wait_for(pipe.queue.get(), timeout=config.STREAM_DISCONNECT_POLL_SEC)
        except TimeoutError:
            now = loop.time()
            if now - last_ping >= config.STREAM_HEARTBEAT_SEC:
                last_ping = now
                yield _PING
            if pipe.cancel.is_set() and pipe.queue.empty():
                pipe.outcome = "stopped"
                return
            continue
        if item is _SENTINEL:
            return
        if isinstance(item, bytes):
            yield item
    pipe.outcome = "wall_timeout"
    LOG.warning("conversation %s stream hit the wall-clock drain limit", conv_id)


def _close_source(source: Iterator[bytes]) -> None:
    closer = getattr(source, "close", None)
    if closer is None:
        return
    try:
        closer()
    except Exception:
        LOG.warning("closing turn generator failed", exc_info=True)


def _error_event() -> bytes:
    return b'{"type":"error","message":"The reply stopped because of an error."}\n'
