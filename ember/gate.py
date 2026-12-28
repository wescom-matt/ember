"""In-flight turn locks, cancel tokens, and one Ollama slot.

P1 runs Ollama with one parallel slot. Overlapping chat streams pile up,
leave sockets unread, and can wedge a conversation. This module keeps one
generation per conversation and one upstream Ollama call at a time.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

from ember import config

LOG = logging.getLogger("ember.gate")
MAX_LEASES = 200
SLOT_POLL_SEC = 0.2


class BusyError(Exception):
    """The conversation or the model is already answering."""

    def __init__(self, message: str) -> None:
        self.message = message
        super().__init__(message)


class Cancelled(RuntimeError):
    """The user pressed Stop, or a wall-clock/idle timeout cancelled the turn."""


@dataclass
class Lease:
    conv_id: int
    cancel: threading.Event = field(default_factory=threading.Event)
    closer: Callable[[], None] | None = None
    turn_sec: int = 0  # raised for a slow model; 0 means the normal limit


class TurnGate:
    def __init__(self) -> None:
        self._mu = threading.Lock()
        self._leases: dict[int, Lease] = {}

    def reset(self) -> None:
        with self._mu:
            leases = list(self._leases.values())
            self._leases.clear()
        for lease in leases:
            lease.cancel.set()
            _close_quietly(lease.closer)

    def begin(self, conv_id: int) -> Lease:
        if conv_id <= 0:
            raise BusyError("chat not found")
        with self._mu:
            if conv_id in self._leases:
                raise BusyError("This chat is still answering. Press Stop, or wait for the reply to finish.")
            if len(self._leases) >= MAX_LEASES:
                raise BusyError("Too many chats are answering right now. Wait a moment and try again.")
            lease = Lease(conv_id)
            self._leases[conv_id] = lease
            return lease

    def is_busy(self, conv_id: int) -> bool:
        with self._mu:
            return conv_id in self._leases

    def cancel_event(self, conv_id: int) -> threading.Event | None:
        with self._mu:
            lease = self._leases.get(conv_id)
            return None if lease is None else lease.cancel

    def attach_closer(self, closer: Callable[[], None] | None) -> None:
        conv_id = current_conv()
        if conv_id is None:
            return
        with self._mu:
            lease = self._leases.get(conv_id)
            if lease is not None:
                lease.closer = closer

    def allow(self, turn_sec: int) -> None:
        """Let this thread's turn run longer. Never shortens it."""
        conv_id = current_conv()
        with self._mu:
            lease = self._leases.get(conv_id) if conv_id is not None else None
            if lease is not None:
                lease.turn_sec = max(lease.turn_sec, turn_sec)

    def turn_limit(self, conv_id: int) -> int:
        with self._mu:
            lease = self._leases.get(conv_id)
            return max(config.OLLAMA_STREAM_WALL_TIMEOUT_SEC, lease.turn_sec if lease is not None else 0)

    def interrupt(self, conv_id: int) -> None:
        """End the model call that is running, without marking the turn as stopped by the user."""
        with self._mu:
            lease = self._leases.get(conv_id)
        if lease is not None:
            _close_quietly(lease.closer)

    def stop(self, conv_id: int) -> bool:
        with self._mu:
            lease = self._leases.get(conv_id)
        if lease is None:
            return False
        lease.cancel.set()
        _close_quietly(lease.closer)
        return True

    def release(self, conv_id: int) -> None:
        with self._mu:
            lease = self._leases.pop(conv_id, None)
        if lease is not None:
            lease.closer = None


def _close_quietly(closer: Callable[[], None] | None) -> None:
    if closer is None:
        return
    try:
        closer()
    except OSError as exc:
        LOG.warning("closing upstream stream failed: %s", exc)


class SlotUse:
    """Whether the call that holds the Ollama slot has had its first word. The Oracle steps aside when it waits long."""

    def __init__(self) -> None:
        self._mu = threading.Lock()
        self._taken = 0.0
        self._spoke = False
        self._freed = 0.0

    def take(self) -> None:
        with self._mu:
            self._taken, self._spoke = time.monotonic(), False

    def speaks(self) -> None:
        with self._mu:
            self._spoke = True

    def free(self) -> None:
        with self._mu:
            self._taken, self._freed = 0.0, time.monotonic()

    def silent_for(self) -> float:
        """Seconds the holder has waited for its first word; 0 when it has one or nobody holds the slot."""
        with self._mu:
            return time.monotonic() - self._taken if self._taken and not self._spoke else 0.0

    def free_for(self) -> float:
        """Seconds since the slot was last in use; 0 while it is."""
        with self._mu:
            return 0.0 if self._taken else time.monotonic() - self._freed


GATE = TurnGate()
SLOT_USE = SlotUse()
_SLOT = threading.Lock()
_TLS = threading.local()


def bind_turn(conv_id: int, cancel: threading.Event) -> None:
    _TLS.conv_id = conv_id
    _TLS.cancel = cancel


def unbind_turn() -> None:
    _TLS.conv_id = None
    _TLS.cancel = None
    _TLS.window = 0
    GATE.attach_closer(None)


def set_window(tokens: int) -> None:
    """The context size the user picked for this turn's chat; 0 means automatic."""
    _TLS.window = tokens


def current_window() -> int:
    return int(getattr(_TLS, "window", 0) or 0)


def current_conv() -> int | None:
    value = getattr(_TLS, "conv_id", None)
    return value if isinstance(value, int) else None


def current_cancel() -> threading.Event | None:
    value = getattr(_TLS, "cancel", None)
    return value if isinstance(value, threading.Event) else None


def check_cancel(cancel: threading.Event | None = None) -> None:
    event = cancel if cancel is not None else current_cancel()
    if event is not None and event.is_set():
        raise Cancelled("stopped")


@contextmanager
def ollama_slot(cancel: threading.Event | None = None) -> Iterator[None]:
    """Hold the single local Ollama slot, or fail after a bounded wait."""
    event = cancel if cancel is not None else current_cancel()
    deadline = time.monotonic() + config.OLLAMA_SLOT_WAIT_SEC
    acquired = False
    steps = int(config.OLLAMA_SLOT_WAIT_SEC / SLOT_POLL_SEC) + 2
    for _ in range(steps):
        check_cancel(event)
        if _SLOT.acquire(timeout=SLOT_POLL_SEC):
            acquired = True
            break
        if time.monotonic() >= deadline:
            break
    if not acquired:
        raise RuntimeError(
            "Ollama is busy with another reply. A long one can take many minutes. Try again when it is done."
        )
    SLOT_USE.take()
    try:
        check_cancel(event)
        yield
    finally:
        SLOT_USE.free()
        _SLOT.release()
