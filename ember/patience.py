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
# Reading speed in tokens a second, measured on the P1 (4 GB graphics) with the context full.
# Up to this many billion parameters: the speed in a context up to 16K, 32K, 64K and 128K.
READ_SIZES = (16_384, 32_768, 65_536)
READ_RATES = (
    (2.5, (330, 210, 130, 110)),
    (4.5, (125, 65, 38, 35)),
    (10.0, (65, 40, 30, 20)),
)
READ_BIG = (40, 33, 25, 15)
SLOW_PARAMS = 10.0
QUICK_SEC = 150  # reading a full context this fast needs no extra time
LOAD_SEC = 300
MARGIN = 3  # wait three times the estimate before giving up
HIDDEN_SEC = 60
HIDDEN_LOAD_SEC = 90
MAX_SILENT_SEC = 3_600
MAX_TURN_SEC = 3 * 3_600
WATCH_EVERY_SEC = 20.0
WATCH_MISSES = 6
DEAD = "Ollama stopped answering, so the reply was ended. Check that it is running, then try again."


@dataclass(frozen=True)
class Patience:
    silent: int  # longest wait with nothing arriving
    turn: int  # longest whole turn


def read_rate(params: float | None, window: int) -> int:
    """Tokens a second this size of model reads on the P1; 0 when the size is unknown."""
    if params is None:
        return 0
    rates = next((r for limit, r in READ_RATES if params <= limit), READ_BIG)
    return rates[sum(window > size for size in READ_SIZES)]


def for_model(params: float | None, window: int) -> Patience:
    """The normal limits, or longer ones for a big model or a big context."""
    normal = Patience(config.OLLAMA_STREAM_IDLE_TIMEOUT_SEC, config.OLLAMA_STREAM_WALL_TIMEOUT_SEC)
    reading = window // (read_rate(params, window) or read_rate(SLOW_PARAMS, window))
    if reading <= QUICK_SEC and (params or 0) <= SLOW_PARAMS:  # a big model also takes long to load
        return normal
    silent = LOAD_SEC + MARGIN * reading
    silent = max(normal.silent, min(MAX_SILENT_SEC, silent))
    return Patience(silent, max(normal.turn, min(MAX_TURN_SEC, 3 * silent)))


def hidden_limit(params: float | None, window: int, tokens: int) -> int:
    """Longest silence from a loaded model that may be writing a tool call, which Ollama holds back."""
    rate = read_rate(params, window) or read_rate(SLOW_PARAMS, window)
    return HIDDEN_SEC + MARGIN * tokens // rate


_MEASURED: dict[tuple[str, int], float] = {}  # (model, window) -> tokens a second, from this computer's own replies
_LAST_READ: dict[str, list[int]] = {}  # model -> marks of what it read last; a model keeps one reading at a time
MAX_MEASURED = 50
MIN_MEASURED_TOKENS = 500  # a short read says more about the start-up than about the speed
SHORT_WAIT_SEC = 15
BLOCK = 256  # characters


def _marks(text: str) -> list[int]:
    """One number for each block of a text. The text itself is not kept."""
    return [hash(text[i:i + BLOCK]) for i in range(0, len(text), BLOCK)]


def new_tokens(model: str, text: str, tokens: int) -> int:
    """How much of a request the model still has to read. What it begins with in common with the last is reused."""
    marks, last = _marks(text), _LAST_READ.get(model, [])
    same = next((i for i, (a, b) in enumerate(zip(marks, last, strict=False)) if a != b), min(len(marks), len(last)))
    return tokens - tokens * same // max(1, len(marks))


def learn(model: str, window: int, text: str, tokens: int, seconds: float) -> int:
    """Remember how fast a model really read, and what. Returns how many tokens were new to it."""
    new, key = new_tokens(model, text, tokens), (model, window)
    if model in _LAST_READ or len(_LAST_READ) < MAX_MEASURED:
        _LAST_READ[model] = _marks(text)
    if new >= MIN_MEASURED_TOKENS and seconds > 0 and (key in _MEASURED or len(_MEASURED) < MAX_MEASURED):
        rate = new / seconds
        _MEASURED[key] = (_MEASURED.get(key, rate) + rate) / 2
    return new


def reading_seconds(model: str, params: float | None, window: int, text: str, tokens: int) -> int:
    """How long until the first word, or 0 when that is quick or unknown."""
    rate = _MEASURED.get((model, window)) or float(read_rate(params, window))
    wait = int(new_tokens(model, text, tokens) / rate) if rate else 0
    return wait if wait >= SHORT_WAIT_SEC else 0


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
