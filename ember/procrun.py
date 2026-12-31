"""Run one program so that nothing of it is left behind: a time limit, an output limit, and Stop.

Killing only the shell, as subprocess.run does on a timeout, leaves what the shell started running. So the program gets
a session of its own, and every process in that session is ended. Output is read as it comes and only its start is
kept, so a command that prints without end cannot fill the memory.
"""

from __future__ import annotations

import logging
import os
import selectors
import shlex
import signal
import subprocess  # nosec B404
import time
from dataclasses import dataclass
from pathlib import Path
from typing import IO

from ember import config
from ember.gate import current_cancel

LOG = logging.getLogger("ember.procrun")
STOPPED = "stopped"
TICK_SEC = 0.1
READ_BYTES = 65_536
GRACE_SEC = 2.0  # between asking a program to end and ending it
SWEEPS = 20


@dataclass
class Done:
    code: int | None
    data: bytes
    error: str = ""


def too_much() -> str:
    return f"{STOPPED}: it printed more than {config.MAX_OUTPUT_READ // 1_000_000} MB"


def session_pids(session: int) -> list[int]:
    """Every process of a session, those that made a process group of their own included."""
    found = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            stat = (entry / "stat").read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue  # it ended meanwhile
        fields = stat.rpartition(")")[2].split()  # state, parent, group, session
        if len(fields) > 3 and int(fields[3]) == session and fields[0] != "Z":
            found.append(int(entry.name))
    return found


def _signal_all(session: int, sig: signal.Signals) -> int:
    """How many were signalled. One that runs as root cannot be; its own time limit ends it."""
    count = 0
    for pid in session_pids(session):
        try:
            os.kill(pid, sig)
            count += 1
        except (ProcessLookupError, PermissionError):
            continue
    return count


def end_session(session: int) -> None:
    """Ask every process of the session to end, then end those that did not."""
    _signal_all(session, signal.SIGTERM)
    deadline = time.monotonic() + GRACE_SEC
    while time.monotonic() < deadline and session_pids(session):
        time.sleep(TICK_SEC)
    for _ in range(SWEEPS):  # again, for what started in between
        if not _signal_all(session, signal.SIGKILL):
            return
        time.sleep(0.02)


def _read_until_done(proc: subprocess.Popen[bytes], out: IO[bytes], timeout_sec: float, keep: int) -> tuple[bytes, str]:
    """(the first `keep` bytes it printed, why it was cut off or "")"""
    kept, total, cancel = bytearray(), 0, current_cancel()
    deadline = time.monotonic() + timeout_sec
    exited, late = False, f"timed out after {timeout_sec:g}s"
    os.set_blocking(out.fileno(), False)
    with selectors.DefaultSelector() as ready:
        ready.register(out, selectors.EVENT_READ)
        while time.monotonic() <= deadline:
            if cancel is not None and cancel.is_set():
                return bytes(kept), STOPPED
            chunk = out.read(READ_BYTES) if ready.select(TICK_SEC) else None
            if chunk == b"":
                break  # nothing holds its output any more
            if chunk:
                total += len(chunk)
                kept += chunk[: max(0, keep - len(kept))]
                if total > config.MAX_OUTPUT_READ:
                    return bytes(kept), too_much()
            elif exited:
                break  # something it left in the background still holds its output
            if not exited and proc.poll() is not None:
                exited, deadline = True, min(deadline, time.monotonic() + 1)
        else:
            return bytes(kept), "" if exited else late
    try:
        proc.wait(max(0.1, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        return bytes(kept), late
    return bytes(kept), ""


def run(args: list[str], timeout_sec: float, *, cwd: str, env: dict[str, str], keep: int, typed: bytes = b"") -> Done:
    """Run a fixed argument list. `typed` goes to its input, which is then closed."""
    proc = subprocess.Popen(  # noqa: S603 # nosec B603
        args, stdin=subprocess.PIPE if typed else subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, cwd=cwd, env=env, start_new_session=True, bufsize=0,
    )
    if proc.stdout is None:
        raise RuntimeError("no output pipe")
    why = STOPPED
    try:
        if typed and proc.stdin is not None:
            try:
                proc.stdin.write(typed)
                proc.stdin.close()
            except BrokenPipeError:
                LOG.info("a command ended without reading its input")  # its exit code says why
        data, why = _read_until_done(proc, proc.stdout, timeout_sec, keep)
    finally:
        if why:
            end_session(proc.pid)
            _reap(proc)
        proc.stdout.close()
    return Done(None if why else proc.returncode, data, why)


def _reap(proc: subprocess.Popen[bytes]) -> None:
    try:
        proc.wait(GRACE_SEC)
    except subprocess.TimeoutExpired:
        return  # it runs as root: its own time limit ends it


# Runs on the other computer. $1 is the limit in seconds, the rest is the command. Its input stays open as long as Ember
# is connected: when that closes, on Stop or a lost network, the command and everything it started is ended.
_KEEPER = """exec 3<&0; n=$1; shift; s=$(ps -o sid= -p $$ 2>/dev/null | tr -d ' ')
if command -v timeout >/dev/null 2>&1; then timeout -k 3 "$n" "$@" </dev/null 3<&- &
else "$@" </dev/null 3<&- & fi
p=$!
all() { [ -n "$s" ] && [ "$s" != 0 ] && pkill "-$1" -s "$s"; }
( trap '' TERM; while read -r _; do :; done; kill -TERM $p; all TERM; sleep 2; all KILL ) <&3 >/dev/null 2>&1 &
w=$!
wait $p; r=$?
case $r in 124|137) all KILL ;; esac
kill -KILL $w 2>/dev/null
exit $r"""
_ROOT = '''n=$1; shift
if command -v timeout >/dev/null 2>&1; then exec timeout -k 3 "$n" "$@"; fi
exec "$@"'''
TIMED_OUT = (124, 137, -1)


def keeper(shell_words: str, timeout_sec: int) -> str:
    """The line for a remote login shell that runs `shell_words` until its time limit or the connection ends."""
    return f"sh -c {shlex.quote(_KEEPER)} ember {int(timeout_sec)} {shell_words}"


def as_root(timeout_sec: int, command: str) -> list[str]:
    """What sudo runs. Only root can end a root command, so the time limit runs as root too."""
    return ["/bin/sh", "-c", _ROOT, "ember", str(int(timeout_sec)), "/bin/bash", "-lc", command]
