"""Run one command on a target: locally (the P1) or over SSH (paramiko).

- Local: ["bash", "-lc", command] as an argument list (never shell=True). The
  command string is shell by design; the classifier and Confirm card gate it.
- SSH: keys or passwords from the vault, host key trust-on-first-use with a
  stored SHA-256 fingerprint; a changed key is refused.
- Every run has a timeout and an output cap. Known secrets are redacted.
"""

from __future__ import annotations

import base64
import os
import shlex
import time
from dataclasses import dataclass
from io import StringIO
from pathlib import Path
from typing import Any

import paramiko

from ember import config, procrun
from ember.gate import current_cancel

READ_CHUNK = 4096
REMOTE_EXTRA_SEC = 6  # the other computer ends it first; this is for one that does not


@dataclass(frozen=True)
class TargetSpec:
    id: int
    name: str
    kind: str
    host: str
    port: int
    username: str
    os: str
    fingerprint: str


@dataclass(frozen=True)
class Secret:
    kind: str  # 'key' or 'password'
    value: str


@dataclass
class RunResult:
    exit_code: int | None
    output: str
    error: str = ""
    new_fingerprint: str = ""


class HostKeyChanged(Exception):
    pass


def redact(text: str, secrets: list[str]) -> str:
    out = text
    for s in secrets:
        if s and len(s) >= 4:
            out = out.replace(s, "[redacted]")
    return out


def cap(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    head = limit * 2 // 3
    tail = limit - head - 40
    return text[:head] + f"\n…[{len(text) - head - tail} chars cut]…\n" + text[-tail:]


def run_local(command: str, timeout_sec: int, cwd: str | None = None) -> RunResult:
    """Run with a small environment. cwd defaults to the home directory.

    A set cwd must be an absolute directory. The command string is still gated
    by the classifier and the confirm step before this is called.
    """
    if cwd is None:
        work = str(Path.home())
    else:
        folder = Path(cwd)
        if not folder.is_absolute() or not folder.is_dir():
            return RunResult(exit_code=None, output="", error="working folder is missing")
        work = str(folder)
    env = {
        "HOME": str(Path.home()),
        "PATH": f"{Path.home()}/.local/bin:/usr/local/bin:/usr/bin:/bin",
        "LANG": os.environ.get("LANG", "C.UTF-8"),
        "TERM": "dumb",
    }
    done = procrun.run(["/bin/bash", "-lc", command], timeout_sec, cwd=work, env=env, keep=config.MAX_OUTPUT_STORE * 4)
    return RunResult(exit_code=done.code, output=done.data.decode("utf-8", "replace"), error=done.error)


_WATCHDOG = ("$emberWatch=[PowerShell]::Create().AddScript({param($p,$s) Start-Sleep -Seconds $s; "
             "taskkill.exe /PID $p /T /F}).AddArgument($PID).AddArgument(%d); [void]$emberWatch.BeginInvoke()\n")


def windows_wrap(command: str, timeout_sec: int = 0) -> str:
    """PowerShell via -EncodedCommand so quoting cannot break out. With a limit, it ends itself and its children."""
    command = (_WATCHDOG % timeout_sec if timeout_sec else "") + command
    encoded = base64.b64encode(command.encode("utf-16-le")).decode("ascii")
    return f"powershell -NoProfile -NonInteractive -EncodedCommand {encoded}"


def host_fingerprint(key: paramiko.PKey) -> str:
    return str(key.fingerprint)


class _TofuPolicy(paramiko.MissingHostKeyPolicy):
    """Accept an unknown host only if no fingerprint is stored; refuse a changed key."""

    def __init__(self, expected: str) -> None:
        self.expected = expected
        self.seen = ""

    def missing_host_key(self, client: paramiko.SSHClient, hostname: str, key: paramiko.PKey) -> None:
        self.seen = host_fingerprint(key)
        if self.expected and self.seen != self.expected:
            raise HostKeyChanged(f"host key for {hostname} changed (now {self.seen})")


def _load_pkey(secret: Secret) -> paramiko.PKey:
    return paramiko.Ed25519Key.from_private_key(StringIO(secret.value))


def _connect(target: TargetSpec, secret: Secret, policy: _TofuPolicy) -> paramiko.SSHClient:
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(policy)
    client.connect(
        target.host, port=target.port, username=target.username,
        pkey=_load_pkey(secret) if secret.kind == "key" else None,
        password=secret.value if secret.kind == "password" else None,
        timeout=config.SSH_CONNECT_TIMEOUT_SEC, banner_timeout=config.SSH_CONNECT_TIMEOUT_SEC,
        auth_timeout=config.SSH_CONNECT_TIMEOUT_SEC, allow_agent=False, look_for_keys=False,
    )
    return client


def _ssh_error(exc: Exception) -> str:
    if isinstance(exc, HostKeyChanged):
        return f"refused: {exc}. If the host was reinstalled, an admin can reset its fingerprint."
    if isinstance(exc, paramiko.AuthenticationException):
        return "SSH login failed (check the user and that the public key is installed)"
    return f"SSH error: {type(exc).__name__}: {str(exc)[:200]}"


def run_ssh(
    target: TargetSpec, secret: Secret | None, command: str, timeout_sec: int, stdin_text: str = "",
) -> RunResult:
    """Run a command. ``stdin_text`` is for sudo -S and is never logged or stored."""
    if secret is None:
        return RunResult(None, "", "no credential set for this target")
    policy = _TofuPolicy(target.fingerprint)
    if target.os == "windows":
        remote = windows_wrap(command, timeout_sec)
    else:  # a sudo line brings its own limit, because only root can end what root started
        remote = command if stdin_text else procrun.keeper(f'"$SHELL" -c {shlex.quote(command)}', timeout_sec)
    client: paramiko.SSHClient | None = None
    try:
        client = _connect(target, secret, policy)
        result = _exec(client, remote, timeout_sec, stdin_text)
    except (HostKeyChanged, paramiko.AuthenticationException, TimeoutError, paramiko.SSHException, OSError) as exc:
        return RunResult(None, "", _ssh_error(exc))
    finally:
        if client is not None:
            client.close()
    if not target.fingerprint and policy.seen:
        result.new_fingerprint = policy.seen
    return result


@dataclass
class Transfer:
    ok: bool
    error: str = ""
    size: int = 0
    new_fingerprint: str = ""


REMOTE_PATH_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-/~ :\\")


def check_remote_path(path: str) -> str:
    """Accept a plain file path: no '..', no control or shell characters, bounded length."""
    clean = (path or "").strip()
    if not clean or len(clean) > 300 or not set(clean) <= REMOTE_PATH_CHARS:
        raise ValueError("file path has unsupported characters")
    parts = clean.replace("\\", "/").split("/")
    if ".." in parts:
        raise ValueError("file path must not contain '..'")
    return clean


def _sftp_path(target: TargetSpec, path: str) -> str:
    """SFTP starts in the home folder; '~/x' -> 'x'. Windows drive paths become /C:/..."""
    p = path.replace("\\", "/")
    if p.startswith("~/"):
        return p[2:]
    if target.os == "windows" and len(p) > 1 and p[1] == ":":
        return "/" + p
    return p


def _local_path(path: str) -> Path:
    p = path[2:] if path.startswith("~/") else path
    return Path(p) if p.startswith("/") else Path.home() / p


def fetch_file(target: TargetSpec, secret: Secret | None, remote: str, local: Path, max_bytes: int) -> Transfer:
    """Copy a file from the target to a local path (size-capped)."""
    remote = check_remote_path(remote)
    if target.kind == "local":
        src = _local_path(remote)
        if not src.is_file() or src.stat().st_size > max_bytes:
            return Transfer(False, "file missing or too large")
        local.write_bytes(src.read_bytes())
        return Transfer(True, size=local.stat().st_size)
    return _sftp(target, secret, lambda sftp: _get(sftp, _sftp_path(target, remote), local, max_bytes))


def push_file(target: TargetSpec, secret: Secret | None, local: Path, remote: str) -> Transfer:
    """Copy a local file to the target, creating the parent folder if it is missing."""
    remote = check_remote_path(remote)
    if target.kind == "local":
        dst = _local_path(remote)
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(local.read_bytes())
        return Transfer(True, size=dst.stat().st_size)
    return _sftp(target, secret, lambda sftp: _put(sftp, local, _sftp_path(target, remote)))


def _get(sftp: paramiko.SFTPClient, remote: str, local: Path, max_bytes: int) -> Transfer:
    size = int(sftp.stat(remote).st_size or 0)
    if size > max_bytes:
        return Transfer(False, f"remote file is too large ({size} bytes)")
    sftp.get(remote, str(local))
    return Transfer(True, size=size)


def _put(sftp: paramiko.SFTPClient, local: Path, remote: str) -> Transfer:
    parent = remote.rsplit("/", 1)[0] if "/" in remote else ""
    if parent:
        try:
            sftp.stat(parent)
        except OSError:
            sftp.mkdir(parent)
    sftp.put(str(local), remote)
    return Transfer(True, size=local.stat().st_size)


def _sftp(target: TargetSpec, secret: Secret | None, work: Any) -> Transfer:
    if secret is None:
        return Transfer(False, "no credential set for this target")
    policy = _TofuPolicy(target.fingerprint)
    client: paramiko.SSHClient | None = None
    try:
        client = _connect(target, secret, policy)
        sftp = client.open_sftp()
        sftp.get_channel().settimeout(config.COMMAND_TIMEOUT_SEC)
        result: Transfer = work(sftp)
        sftp.close()
    except (HostKeyChanged, paramiko.AuthenticationException, TimeoutError, paramiko.SSHException, OSError) as exc:
        return Transfer(False, _ssh_error(exc))
    finally:
        if client is not None:
            client.close()
    if not target.fingerprint and policy.seen:
        result.new_fingerprint = policy.seen
    return result


def _exec(client: paramiko.SSHClient, command: str, timeout_sec: int, stdin_text: str = "") -> RunResult:
    transport = client.get_transport()
    if transport is None:
        return RunResult(None, "", "SSH transport closed")
    chan = transport.open_session(timeout=config.SSH_CONNECT_TIMEOUT_SEC)
    chan.set_combine_stderr(True)
    chan.settimeout(0.2)
    # Running the user-approved command is the feature; gated by classifier + Confirm.
    chan.exec_command(command)  # nosec B601
    if stdin_text:
        if len(stdin_text) > config.MAX_PASSWORD + 1:
            chan.close()
            return RunResult(None, "", "refused to send a long stdin")
        chan.sendall(stdin_text.encode("utf-8"))
        chan.shutdown_write()
    return _collect(chan, timeout_sec)


def _collect(chan: paramiko.Channel, timeout_sec: int) -> RunResult:
    """Read until the command ends. Closing the channel is what ends it on the other computer (procrun.keeper)."""
    began, cancel = time.monotonic(), current_cancel()
    buf, total, limit, why = bytearray(), 0, config.MAX_OUTPUT_STORE * 4, ""
    while not why:  # ends REMOTE_EXTRA_SEC after the limit at the latest
        if time.monotonic() - began > timeout_sec + REMOTE_EXTRA_SEC:
            why = f"timed out after {timeout_sec}s"
        elif cancel is not None and cancel.is_set():
            why = procrun.STOPPED
        elif total > config.MAX_OUTPUT_READ:
            why = procrun.too_much()
        if why:
            break
        try:
            chunk = chan.recv(READ_CHUNK)
        except TimeoutError:
            chunk = b""
        total += len(chunk)
        buf += chunk[: max(0, limit - len(buf))]
        if not chunk and chan.exit_status_ready():
            break
        if not chunk:
            time.sleep(0.05)
    code = chan.recv_exit_status() if not why else None
    if code in procrun.TIMED_OUT and time.monotonic() - began >= timeout_sec:
        code, why = None, f"timed out after {timeout_sec}s"
    if why:
        chan.close()
    return RunResult(code, buf.decode("utf-8", "replace"), why)
