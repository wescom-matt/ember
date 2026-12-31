"""Nothing a command started is left behind: not after its time limit, not after Stop, not after a lost connection."""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from ember import classifier, config, endless, gate, invest_classify, procrun, runner

SH = "/bin/bash"


def _running(mark: str) -> list[int]:
    found = []
    for entry in Path("/proc").iterdir():
        if entry.name.isdigit():
            try:
                words = (entry / "cmdline").read_bytes().split(b"\0")
            except OSError:
                continue
            if words[:2] == [b"sleep", mark.encode()] or words[-2:-1] == [mark.encode()]:
                found.append(int(entry.name))
    return found


def _gone(mark: str, within: float = 6) -> bool:
    end = time.monotonic() + within
    while time.monotonic() < end:
        if not _running(mark):
            return True
        time.sleep(0.05)
    return False


@pytest.fixture
def mark() -> Iterator[str]:
    """A sleep time no other test uses."""
    value = f"{4000 + os.getpid() % 1000}.{time.monotonic_ns() % 1_000_000:06d}"
    yield value
    for pid in _running(value):
        os.kill(pid, 9)


@pytest.mark.parametrize("command", [
    "sleep {m} | cat; echo done", "sleep {m}", "timeout 5000 sleep {m}", "(sleep {m} &) ; sleep {m}",
    "trap '' TERM; sleep {m}; sleep {m}",
])
def test_a_time_limit_ends_everything(command: str, mark: str) -> None:
    began = time.monotonic()
    result = runner.run_local(command.format(m=mark), 1)
    assert result.exit_code is None and result.error == "timed out after 1s"
    assert _running(mark) == [] and time.monotonic() - began < 6


def test_stop_ends_a_running_command(mark: str) -> None:
    cancel, out = threading.Event(), []

    def turn() -> None:
        gate.bind_turn(987_654, cancel)
        try:
            out.append(runner.run_local(f"echo before; sleep {mark} | cat", 60))
        finally:
            gate.unbind_turn()

    worker = threading.Thread(target=turn)
    worker.start()
    end = time.monotonic() + 5
    while not _running(mark) and time.monotonic() < end:
        time.sleep(0.02)
    cancel.set()
    worker.join(6)
    assert not worker.is_alive() and out[0].error == procrun.STOPPED and out[0].output == "before\n"
    assert _running(mark) == []


def test_endless_output_is_ended_and_only_its_start_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "MAX_OUTPUT_READ", 2_000_000)
    began = time.monotonic()
    result = runner.run_local("cat /dev/zero", 30)
    assert result.exit_code is None and result.error == "stopped: it printed more than 2 MB"
    assert len(result.output) == config.MAX_OUTPUT_STORE * 4 and time.monotonic() - began < 8


@pytest.mark.parametrize(("command", "code", "output"), [
    ("echo hi; exit 3", 3, "hi\n"), ("true", 0, ""), ("cat", 0, ""), ("echo no >&2; false", 1, "no\n"),
    ("kill -9 $$", -9, ""),
])
def test_ordinary_commands_are_as_before(command: str, code: int, output: str) -> None:
    result = runner.run_local(command, 10)
    assert (result.exit_code, result.output, result.error) == (code, output, "")


def test_an_approved_background_command_does_not_hold_up_the_answer(mark: str) -> None:
    began = time.monotonic()
    result = runner.run_local(f"nohup sleep {mark} & echo started", 20)
    assert result.exit_code == 0 and "started" in result.output and time.monotonic() - began < 5
    assert _running(mark)  # a person approved it, so it goes on


def _remote(line: str) -> subprocess.Popen[bytes]:
    """What sshd does: the login shell in a session of its own, with its input open."""
    return subprocess.Popen(  # noqa: S603
        [SH, "-c", line], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        env={**os.environ, "SHELL": SH}, start_new_session=True)


needs_procps = pytest.mark.skipif(not (shutil.which("pkill") and shutil.which("ps")), reason="no procps here")


@needs_procps
@pytest.mark.parametrize("command", ["sleep {m} | cat", "timeout 5000 sleep {m}", "sleep {m}"])
def test_a_lost_connection_ends_the_remote_command(command: str, mark: str) -> None:
    proc = _remote(procrun.keeper(f"{SH} -c '{command.format(m=mark)}'", 60))
    end = time.monotonic() + 5
    while not _running(mark) and time.monotonic() < end:
        time.sleep(0.02)
    assert _running(mark) and proc.stdin is not None
    proc.stdin.close()
    assert _gone(mark)
    proc.wait(5)


@needs_procps
def test_the_remote_limit_ends_everything(mark: str) -> None:
    proc = _remote(procrun.keeper(f"{SH} -c 'timeout 5000 sleep {mark} | cat'", 1))
    assert _gone(mark, 8) and proc.wait(8) in (*procrun.TIMED_OUT, -9)


@pytest.mark.parametrize(("command", "code", "output"), [
    ("echo hi; exit 3", 3, b"hi\n"), ("cat; echo end", 0, b"end\n"), ("printf \"a  b\"", 0, b"a  b"),
])
def test_a_remote_command_keeps_its_output_and_code(command: str, code: int, output: bytes) -> None:
    proc = _remote(procrun.keeper(f"{SH} -c '{command}'", 20))
    assert proc.stdout is not None and proc.stdout.read() == output and proc.wait(5) == code


def test_the_limit_of_a_sudo_command_runs_as_root(mark: str) -> None:
    done = procrun.run(procrun.as_root(1, f"sleep {mark} | cat"), 8, cwd="/", env=dict(os.environ), keep=100)
    assert done.code in procrun.TIMED_OUT and _gone(mark)


class _Channel:
    """An SSH channel that never says anything."""

    def __init__(self) -> None:
        self.closed = False

    def recv(self, _n: int) -> bytes:
        time.sleep(0.01)
        raise TimeoutError

    def exit_status_ready(self) -> bool:
        return False

    def close(self) -> None:
        self.closed = True


def test_a_silent_connection_is_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runner, "REMOTE_EXTRA_SEC", 0)
    chan: Any = _Channel()
    result = runner._collect(chan, 1)
    assert chan.closed and result.exit_code is None and result.error == "timed out after 1s"


ENDLESS = ["cat /dev/zero", "sleep 9999", "sleep infinity", "ping 192.168.1.1", "tail -f /var/log/syslog",
           "tail -n 5 -F x", "journalctl -f", "journalctl -fu ember", "journalctl --follow", "top", "dmesg -w",
           "ping h | cat", "sleep 5 &", "sleep 5 & echo hi", "(sleep 5 &)"]
ENDS = ["ping -c 4 h", "ping -c4 h", "ping -w 5 h", "tail -n 50 x", "journalctl -u ember -n 50 --no-pager", "sleep 2",
        "top -b -n 1", "top -bn1", "head -c 100 /dev/urandom", "ls && df -h", "ls 2>&1 | head", "echo 'a & b'",
        "find / -name x 2>/dev/null", "ls &> /dev/null"]


@pytest.mark.parametrize("command", ENDLESS)
def test_a_command_that_never_ends_is_not_run_unasked(command: str) -> None:
    assert classifier.classify(command, "linux", "/home/m").level != classifier.SAFE
    assert invest_classify.classify(command).hard_block


@pytest.mark.parametrize("command", ENDS)
def test_one_that_ends_is_as_before(command: str) -> None:
    assert classifier.classify(command, "linux", "/home/m").level == classifier.SAFE
    assert not invest_classify.classify(command).hard_block


def test_windows_commands_that_never_end() -> None:
    for command in ("ping -t h", "Get-Content x.log -Wait"):
        assert classifier.classify(command, "windows", "C:\\Users\\m").level != classifier.SAFE
    assert classifier.classify("ping h", "windows", "C:\\Users\\m").level == classifier.SAFE


def test_installs_get_longer() -> None:
    assert endless.limit_for("sudo apt-get install -y x", 120) == config.SLOW_COMMAND_SEC
    assert endless.limit_for("df -h", 120) == 120 and endless.limit_for("cat /etc/apt/sources.list", 45) == 45
    assert endless.limit_for("cd fw && ~/.local/bin/pio run -t upload", 120) == config.SLOW_COMMAND_SEC
