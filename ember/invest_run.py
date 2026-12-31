"""Run one Investigate command locally or over SSH.

Passwords go to sudo on stdin (``sudo -S``) or to SSH as a paramiko password.
They are never placed on a command line and never written to a log.
"""

from __future__ import annotations

import os
import re
import shlex
from pathlib import Path

from ember import config, endless, procrun
from ember.credmem import scrub
from ember.gate import GATE
from ember.invest_classify import sudo_inner
from ember.runner import RunResult, Secret, TargetSpec, run_local, run_ssh

_USER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9._-]{0,31}$")


ROOT_EXTRA_SEC = 5  # root's own time limit comes first


def ssh_exec_line(command: str, via_sudo: bool, timeout_sec: int = config.COMMAND_TIMEOUT_SEC) -> str:
    """The remote command string. A sudo password is not included."""
    if not via_sudo:
        return command
    return "sudo -S -p '' -- " + shlex.join(procrun.as_root(timeout_sec, command))


def _env() -> dict[str, str]:
    user = os.environ.get("USER") or os.environ.get("LOGNAME") or ""
    env = {
        "HOME": str(Path.home()),
        "PATH": f"{Path.home()}/.local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
        "LANG": os.environ.get("LANG", "C.UTF-8"),
        "TERM": "dumb",
    }
    if _USER_RE.match(user):
        env["USER"] = user
        env["LOGNAME"] = user
    return env


def run_with_sudo(inner: str, password: str, timeout_sec: int) -> RunResult:
    """Run ``inner`` as root. ``password`` is written only to sudo's stdin."""
    if not password:
        return RunResult(None, "", "sudo needs a password typed in this chat")
    if len(password) > config.MAX_PASSWORD:
        return RunResult(None, "", "that password is too long")
    done = procrun.run(
        ["/usr/bin/sudo", "-S", "-p", "", "--", *procrun.as_root(timeout_sec, inner)],
        timeout_sec + ROOT_EXTRA_SEC, cwd=str(Path.home()), env=_env(), keep=config.MAX_OUTPUT_STORE * 4,
        typed=(password + "\n").encode("utf-8"),
    )
    text, error = scrub(done.data.decode("utf-8", "replace"), [password]), done.error
    if error == procrun.STOPPED:
        error = f"{error}; a sudo command that is still running ends within {timeout_sec} s"
    if done.code in procrun.TIMED_OUT and not error:
        return RunResult(None, text, f"timed out after {timeout_sec}s")
    return RunResult(done.code, text, error)


def _local(command: str, via_sudo: bool, sudo_password: str, timeout_sec: int) -> RunResult:
    if not via_sudo:
        return run_local(command, timeout_sec)
    inner, err = sudo_inner(command)
    if err:
        return RunResult(None, "", err)
    return run_with_sudo(inner, sudo_password, timeout_sec)


def _remote(
    command: str, host: str, user: str, port: int, via_sudo: bool, sudo_password: str,
    ssh_password: str, private_key: str, fingerprint: str, timeout_sec: int,
) -> RunResult:
    if via_sudo:
        inner, err = sudo_inner(command)
        if err:
            return RunResult(None, "", err)
        if not sudo_password:
            return RunResult(None, "", "sudo needs a password typed in this chat")
        line = ssh_exec_line(inner, True, timeout_sec)
        stdin = sudo_password + "\n"
    else:
        line = command
        stdin = ""
    if not private_key and not ssh_password:
        return RunResult(None, "", "no SSH key or password for this chat")
    spec = TargetSpec(0, f"{user}@{host}", "ssh", host, port, user, "linux", fingerprint)
    if private_key:
        result = run_ssh(spec, Secret("key", private_key), line, timeout_sec, stdin)
        if "login failed" not in result.error:
            return result
        if not ssh_password:
            return result
    return run_ssh(spec, Secret("password", ssh_password), line, timeout_sec, stdin)


def perform(
    command: str, *, target: str, host: str, user: str, port: int, via_sudo: bool,
    sudo_password: str, ssh_password: str, private_key: str, fingerprint: str, timeout_sec: int,
) -> RunResult:
    """Run a command. The returned text has passwords and the private key removed."""
    secrets = [item for item in (ssh_password, sudo_password, private_key) if item]
    timeout_sec = endless.limit_for(command, timeout_sec)
    GATE.allow(config.OLLAMA_STREAM_WALL_TIMEOUT_SEC + timeout_sec)  # a slow install must not end the turn
    if target == "ssh":
        result = _remote(
            command, host, user, port, via_sudo, sudo_password, ssh_password, private_key,
            fingerprint, timeout_sec,
        )
    else:
        result = _local(command, via_sudo, sudo_password, timeout_sec)
    return RunResult(
        result.exit_code, scrub(result.output, secrets), scrub(result.error, secrets), result.new_fingerprint,
    )
