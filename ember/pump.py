"""Move a sync NDJSON generator to the client and stop it on disconnect."""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import AsyncIterator, Iterator

from fastapi import HTTPException, Request

from ember import config
from ember.gate import GATE, BusyError, bind_turn, unbind_turn

LOG = logging.getLogger("ember.pump")
_SENTINEL = object()


def begin_or_409(conv_id: int) -> None:
    try:
        GATE.begin(conv_id)
    except BusyError as exc:
        raise HTTPException(status_code=409, detail=exc.message) from exc


async def pump(request: Request, conv_id: int, source: Iterator[bytes]) -> AsyncIterator[bytes]:
    """Yield stream chunks until the source ends, the client leaves, or Stop is pressed."""
    cancel = GATE.cancel_event(conv_id)
    if cancel is None:
        return
    queue: asyncio.Queue[object] = asyncio.Queue(maxsize=config.STREAM_QUEUE_MAX)
    loop = asyncio.get_running_loop()
    worker = threading.Thread(
        target=_run_source, args=(conv_id, source, queue, loop, cancel), name=f"ember-turn-{conv_id}", daemon=True
    )
    worker.start()
    try:
        async for chunk in _drain(request, conv_id, queue, cancel):
            yield chunk
    finally:
        cancel.set()
        GATE.stop(conv_id)
        await asyncio.to_thread(worker.join, config.STREAM_WORKER_JOIN_SEC)
        if worker.is_alive():
            LOG.warning("turn worker for conversation %s did not stop in time", conv_id)
        _close_source(source)
        GATE.release(conv_id)


def _run_source(
    conv_id: int,
    source: Iterator[bytes],
    queue: asyncio.Queue[object],
    loop: asyncio.AbstractEventLoop,
    cancel: threading.Event,
) -> None:
    bind_turn(conv_id, cancel)
    try:
        for chunk in source:
            if cancel.is_set():
                break
            _put(queue, loop, chunk, cancel)
    except Exception:
        LOG.exception("turn worker failed for conversation %s", conv_id)
        _put(queue, loop, _error_event(), cancel)
    finally:
        _close_source(source)
        unbind_turn()
        _put(queue, loop, _SENTINEL, cancel)


def _put(
    queue: asyncio.Queue[object], loop: asyncio.AbstractEventLoop, item: object, cancel: threading.Event
) -> None:
    fut = asyncio.run_coroutine_threadsafe(queue.put(item), loop)
    try:
        fut.result(timeout=config.STREAM_PUT_TIMEOUT_SEC)
    except Exception:
        cancel.set()
        fut.cancel()
        LOG.warning("client stopped reading the reply stream")


async def _drain(
    request: Request, conv_id: int, queue: asyncio.Queue[object], cancel: threading.Event
) -> AsyncIterator[bytes]:
    started = asyncio.get_running_loop().time()
    idle_loops = int(config.OLLAMA_STREAM_WALL_TIMEOUT_SEC / config.STREAM_DISCONNECT_POLL_SEC) + 4
    max_iters = config.OLLAMA_MAX_STREAM_LINES + idle_loops
    for _ in range(max_iters):
        if asyncio.get_running_loop().time() - started > config.OLLAMA_STREAM_WALL_TIMEOUT_SEC:
            break
        if await request.is_disconnected():
            LOG.info("client disconnected from conversation %s", conv_id)
            cancel.set()
            GATE.stop(conv_id)
            return
        try:
            item = await asyncio.wait_for(queue.get(), timeout=config.STREAM_DISCONNECT_POLL_SEC)
        except TimeoutError:
            if cancel.is_set() and queue.empty():
                return
            continue
        if item is _SENTINEL:
            return
        if isinstance(item, bytes):
            yield item
    cancel.set()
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
