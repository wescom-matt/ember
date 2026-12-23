"""How long to wait for a model, and noticing when Ollama has died.

A 25B model reading a full 32K context can be silent for many minutes and still be working
well. One fixed limit is either too short for that or too long for a small model that hung.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

from ember import config
from ember.gate import GATE, current_cancel, current_conv

LOG = logging.getLogger("ember.patience")
# Reading speed in tokens a second, measured on the P1 (4 GB graphics): up to this many
# billion parameters, this fast. Larger models use READ_BIG.
READ_RATES = ((2.5, 330), (4.5, 125), (10.0, 65))
READ_BIG = 40
SLOW_PARAMS = 10.0
LONG_WINDOW = 16_384
LOAD_SEC = 300
MARGIN = 3  # wait three times the estimate before giving up
MAX_SILENT_SEC = 3_600
MAX_TURN_SEC = 3 * 3_600
WATCH_EVERY_SEC = 20.0
WATCH_MISSES = 6
DEAD = "Ollama stopped answering, so the reply was ended. Check that it is running, then try again."


@dataclass(frozen=True)
class Patience:
    silent: int  # longest wait with nothing arriving
    turn: int  # longest whole turn


def read_rate(params: float | None) -> int:
    """Tokens a second this size of model reads on the P1; 0 when the size is unknown."""
    if params is None:
        return 0
    return next((rate for limit, rate in READ_RATES if params <= limit), READ_BIG)


def for_model(params: float | None, window: int) -> Patience:
    """The normal limits, or longer ones for a big model or a big context."""
    normal = Patience(config.OLLAMA_STREAM_IDLE_TIMEOUT_SEC, config.OLLAMA_STREAM_WALL_TIMEOUT_SEC)
    if (params is None or params <= SLOW_PARAMS) and window <= LONG_WINDOW:
        return normal
    silent = LOAD_SEC + MARGIN * window // (read_rate(params) or READ_BIG)
    silent = max(normal.silent, min(MAX_SILENT_SEC, silent))
    return Patience(silent, max(normal.turn, min(MAX_TURN_SEC, 3 * silent)))


def reading_note(params: float | None, tokens: int) -> str:
    """'about 21,000 tokens, roughly 9 min', or '' when it is quick or unknown."""
    rate = read_rate(params)
    if not rate or tokens < 60 * rate:
        return ""
    return f"Reading about {round(tokens, -2):,} tokens, roughly {max(1, round(tokens / rate / 60))} min."


@dataclass
class _Watch:
    done: threading.Event = field(default_factory=threading.Event)
    dead: bool = False


@contextmanager
def watched(alive: Callable[[], bool]) -> Iterator[None]:
    """Ask Ollama now and then whether it is there. End the call when it has gone for good.

    A long silence is fine while it still answers; that is what a long read looks like.
    """
    conv, cancel, watch = current_conv(), current_cancel(), _Watch()
    if conv is None or cancel is None:
        yield  # not a chat turn: the plain time limits apply
        return
    worker = threading.Thread(target=_look, args=(watch, alive, conv), name=f"ember-alive-{conv}", daemon=True)
    worker.start()
    try:
        yield
    except RuntimeError as exc:
        if watch.dead and not cancel.is_set():
            raise RuntimeError(DEAD) from exc
        raise
    finally:
        watch.done.set()
    if watch.dead and not cancel.is_set():
        raise RuntimeError(DEAD)  # the closed connection looked like a normal end


def _look(watch: _Watch, alive: Callable[[], bool], conv: int) -> None:
    misses = 0
    while not watch.done.wait(WATCH_EVERY_SEC):
        misses = 0 if alive() else misses + 1
        if misses >= WATCH_MISSES and not watch.done.is_set():
            watch.dead = True
            LOG.warning("conversation %s: Ollama has not answered %s checks in a row", conv, misses)
            GATE.interrupt(conv)
            return
