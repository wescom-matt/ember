"""Oracle mode: the long answer, written in the background. One at a time for the whole computer.

The quick model comes first. When a question to it gets no first word for a while, the Oracle breaks off, waits until
Ember is quiet again, and goes on from the word where it stopped.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ember import budget, ollama, oracle, raw
from ember.chat import Turn, _safety_check, _save_reply
from ember.db import connect, get_setting, now, set_setting
from ember.gate import GATE, SLOT_USE, Cancelled, bind_turn, check_cancel, unbind_turn

LOG = logging.getLogger("ember.oracle")
GIVE_WAY_SEC = 60.0  # a quick question that has waited this long for its first word goes first
LOOK_SEC = 2.0
QUIET_SEC = 10.0  # Ember must have been quiet this long before the Oracle goes on
MAX_QUIET_WAIT_SEC = 3_600
MAX_TRIES = 20
MIN_ROOM = 500  # tokens to finish with, after being broken off near the end
SPARE_BYTES = 2 * 1024 ** 3  # for the context, and so that nothing else is pushed out
GIB = 1024 ** 3
READ_KEY, WRITE_KEY = "oracle_read_rate", "oracle_write_rate"
FASTEST = 1_000.0
MIN_MEASURED = 50  # tokens; fewer say nothing about the speed
MEMINFO = Path("/proc/meminfo")
STARTING, THINKING, WRITING, ASIDE = "Loading and reading", "Thinking", "Writing", "Waiting for a quick question"
CONTINUE = "You were interrupted. Go on from exactly where your last message stops. Do not repeat anything."
BROKE = "The big model stopped with an error before it was done. Your prompt is kept, so you can send it again."
RESTARTED = "Ember was restarted before the Oracle was done. Your prompt is kept, so you can send it again."
CROWDED = "Other questions kept coming, so the Oracle never got to finish. Your prompt is kept for a quiet time."


@dataclass
class Run:
    job_id: int
    user_id: int
    conv_id: int
    db_path: Path
    ollama_url: str
    model: str
    think: bool
    turn: Turn
    messages: list[dict[str, Any]]
    hits: list[dict[str, Any]]
    low: int
    high: int
    raw: bool = False  # the typed words went in alone, and the answer comes back unchecked
    reply: list[str] = field(default_factory=list)  # the card, if there is one, then the model's words
    thinking: list[str] = field(default_factory=list)
    phase: str = STARTING
    stepped_aside: bool = False
    started: float = field(default_factory=time.monotonic)

    def own(self) -> str:
        return "".join(self.reply).removeprefix(self.turn.lead)


class Runner:
    def __init__(self) -> None:
        self._mu = threading.Lock()
        self._claimed = False
        self._run: Run | None = None

    def claim(self) -> bool:
        with self._mu:
            if self._claimed:
                return False
            self._claimed = True
            return True

    def let_go(self) -> None:
        with self._mu:
            self._claimed, self._run = False, None

    def current(self) -> Run | None:
        with self._mu:
            return self._run

    def busy(self) -> bool:
        with self._mu:
            return self._claimed

    def start(self, run: Run) -> None:
        """Only after claim(), and with the chat's turn already begun in GATE."""
        with self._mu:
            self._run = run
        threading.Thread(target=_work, args=(run,), name=f"ember-oracle-{run.job_id}", daemon=True).start()


RUNNER = Runner()


def view(run: Run) -> dict[str, Any]:
    """What the page shows while the answer is on its way."""
    return {"job_id": run.job_id, "conversation_id": run.conv_id, "phase": run.phase, "left": left(run),
            "text": "".join(run.reply)}


def left(run: Run) -> str:
    gone = (time.monotonic() - run.started) / 60
    if gone >= run.high:
        return "taking longer than expected"
    low, high = max(0, round(run.low - gone)), max(1, round(run.high - gone))
    return f"about {low} to {high} min left" if low else f"less than {high} min left" if high > 1 else "nearly done"


def _work(run: Run) -> None:
    status, note = "failed", BROKE
    try:
        cancel = GATE.cancel_event(run.conv_id)
        if cancel is None:
            raise RuntimeError("the chat has no turn")
        bind_turn(run.conv_id, cancel)
        status, note = _answer(run)
    except Cancelled:
        status, note = "stopped", "You stopped it. Your prompt is kept, so you can send it again."
    except RuntimeError as exc:
        LOG.warning("oracle job %s failed: %s", run.job_id, exc)
        note = str(exc) if isinstance(exc, OracleError) else BROKE
    except Exception:
        LOG.exception("oracle job %s failed", run.job_id)
    finally:
        _close(run, status, note)


class OracleError(RuntimeError):
    """Its text is meant for the user."""


def _close(run: Run, status: str, note: str) -> None:
    """Save what there is. Whatever goes wrong here, the chat and the Oracle must not stay busy."""
    try:
        if not run.raw:
            for _ in _safety_check(run.db_path, run.turn, run.reply, run.hits, run.messages):
                pass
        if status == "failed":
            run.reply.append(f"\n\n_({note})_")
        if run.raw:
            raw._save(run.db_path, run.turn, "".join(run.reply), "".join(run.thinking))
            return  # the finally below still runs
        _save_reply(run.db_path, run.turn, "".join(run.reply), "".join(run.thinking), run.hits, status == "stopped")
    except Exception:
        LOG.exception("oracle job %s: saving the answer failed", run.job_id)
        status, note = "failed", BROKE
    finally:
        try:
            with connect(run.db_path) as conn:
                conn.execute("UPDATE oracle_jobs SET status = ?, note = ?, ended_at = ? WHERE id = ?",
                             (status, note, now(), run.job_id))
        finally:
            unbind_turn()
            GATE.release(run.conv_id)
            RUNNER.let_go()
            LOG.info("oracle job %s ended: %s", run.job_id, status)


def _answer(run: Run) -> tuple[str, str]:
    _check_memory(run)
    think = run.think
    for _ in range(MAX_TRIES):
        check_cancel()
        ended = _listen(run, think)
        if ended is None:
            _wait_for_quiet(run)
        elif run.own().strip():
            if ended.get("done_reason") == "length":
                run.reply.append(ollama.CUT_SHORT)
            return "done", ""
        elif think:  # it used up all its room thinking
            think = False
        else:
            raise OracleError("The big model gave no answer. Your prompt is kept, so you can send it again.")
    raise OracleError(CROWDED)


def _so_far(run: Run) -> list[dict[str, Any]]:
    own = run.own()
    if not own.strip():
        run.thinking.clear()  # broken off while thinking: it starts over
        return run.messages
    return [*run.messages, {"role": "assistant", "content": own}, {"role": "user", "content": CONTINUE}]


def _listen(run: Run, think: bool) -> dict[str, Any] | None:
    """One go at the model. Returns Ollama's last line, or None when it was broken off for a quick question."""
    run.stepped_aside, run.phase = False, STARTING
    sent = _so_far(run)
    room = max(MIN_ROOM, oracle.reply_tokens(think) - budget.estimate(run.own()))
    over = threading.Event()
    threading.Thread(target=_watch_the_door, args=(run, over), name=f"ember-door-{run.job_id}", daemon=True).start()
    try:
        for kind, piece in ollama.stream_aside(
            run.ollama_url, run.model, sent, think and not run.own().strip(), oracle.WINDOW, room
        ):
            check_cancel()
            if kind == "done":
                _learn(run, piece)
                return dict(piece)
            if kind in ("content", "thinking"):
                run.phase = WRITING if kind == "content" else THINKING
                (run.reply if kind == "content" else run.thinking).append(piece)
    except Cancelled:
        raise
    except RuntimeError:
        if not run.stepped_aside:
            raise
    finally:
        over.set()
    check_cancel()
    if run.stepped_aside:
        return None
    raise RuntimeError("the answer broke off")


def _watch_the_door(run: Run, over: threading.Event) -> None:
    """Break the Oracle off when someone's quick question gets no answer because of it."""
    while not over.wait(LOOK_SEC):
        if SLOT_USE.silent_for() > GIVE_WAY_SEC and not over.is_set():
            LOG.info("oracle job %s steps aside for a quick question", run.job_id)
            run.stepped_aside = True
            GATE.interrupt(run.conv_id)
            return


def _wait_for_quiet(run: Run) -> None:
    run.phase = ASIDE
    ends = time.monotonic() + MAX_QUIET_WAIT_SEC
    while time.monotonic() < ends:
        check_cancel()
        if SLOT_USE.free_for() >= QUIET_SEC:
            return
        time.sleep(min(1.0, QUIET_SEC))
    raise OracleError(CROWDED)


# ---------- memory and speed ----------
def _check_memory(run: Run) -> None:
    """Say so before loading, when the big model would push everything else out of memory."""
    if run.model in (ollama.loaded_models(run.ollama_url) or []):
        return
    size = next((int(m["size"]) for m in ollama.list_models(run.ollama_url) if m["name"] == run.model), 0)
    free = free_memory()
    if free and size and size + SPARE_BYTES > free:
        raise OracleError(f"The big model needs about {round((size + SPARE_BYTES) / GIB)} GB of free memory, and only "
                          f"{round(free / GIB)} GB is free. Close other programs, then send it again.")


def free_memory() -> int:
    """Bytes that can be used without pushing anything out; 0 when it can't be read."""
    try:
        lines = MEMINFO.read_text(encoding="ascii").splitlines()[:100]
    except (OSError, UnicodeDecodeError):
        return 0
    found = next((line.split() for line in lines if line.startswith("MemAvailable:")), [])
    return int(found[1]) * 1024 if len(found) > 1 and found[1].isdigit() else 0


def _learn(run: Run, last: dict[str, Any]) -> None:
    """Keep how fast this computer really was, for the next estimate."""
    speeds = {READ_KEY: _speed(last, "prompt_eval"), WRITE_KEY: _speed(last, "eval")}
    with connect(run.db_path) as conn:
        for name, speed in speeds.items():
            if speed:
                set_setting(conn, name, f"{speed:.2f}")


def _speed(last: dict[str, Any], part: str) -> float:
    count, spent = last.get(f"{part}_count"), last.get(f"{part}_duration")
    if not isinstance(count, int) or not isinstance(spent, int) or count < MIN_MEASURED or spent <= 0:
        return 0.0
    return min(FASTEST, count / (spent / 1e9))


def rates(db_path: Path) -> tuple[float, float]:
    """(reading, writing) in tokens a second: from the last real run, or else the usual figures."""
    with connect(db_path) as conn:
        kept = [get_setting(conn, name, "") for name in (READ_KEY, WRITE_KEY)]
    read, write = (float(k) if k.replace(".", "", 1).isdigit() and float(k) > 0 else 0.0 for k in kept)
    return read or oracle.READ_RATE, write or oracle.WRITE_RATE


def after_restart(db_path: Path) -> None:
    """Jobs that were running when Ember stopped will not go on by themselves. Say so in their chats."""
    with connect(db_path) as conn:
        rows = conn.execute(
            "SELECT id, conversation_id, raw FROM oracle_jobs WHERE status = 'working' LIMIT 100").fetchall()
        for row in rows:
            conn.execute("UPDATE oracle_jobs SET status = 'failed', note = ?, ended_at = ? WHERE id = ?",
                         (RESTARTED, now(), row["id"]))
            if row["conversation_id"]:
                conn.execute("INSERT INTO messages(conversation_id, role, content, created_at, raw) "
                             "VALUES (?, 'assistant', ?, ?, ?)",
                             (row["conversation_id"], f"_({RESTARTED})_", now(), row["raw"]))
