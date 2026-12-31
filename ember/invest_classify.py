"""How Investigate sorts a command.

Read-only looking-around and network scans are allowed while Allow changes is off.
Anything else, including a command this list does not know, is a change and is
blocked until Allow changes is on. A command that cannot be parsed, or that hides
another command inside ``$()`` or backticks, is never run.
"""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass

from ember import config, endless
from ember.classifier import _linux_segments, left_running

INSPECT = "inspect"
NETWORK = "network"
WRITE = "write"
PRIVILEGED = "privileged"
AUTO_CATEGORIES = (INSPECT, NETWORK, WRITE, PRIVILEGED)
CATEGORY_LABEL = {
    INSPECT: "looking around",
    NETWORK: "network scan",
    WRITE: "changes files or the system",
    PRIVILEGED: "sudo or privileged",
}
_RANK = {INSPECT: 0, NETWORK: 1, WRITE: 2, PRIVILEGED: 3}

_INSPECT = frozenset({
    "ls", "cat", "head", "tail", "grep", "egrep", "fgrep", "rg", "find", "df", "du", "free",
    "uptime", "uname", "whoami", "id", "hostname", "ps", "pgrep", "pwd", "date", "cal", "ip",
    "ss", "netstat", "lsusb", "lsblk", "lscpu", "lspci", "dmesg", "journalctl", "which",
    "whereis", "type", "file", "stat", "wc", "sort", "uniq", "cut", "awk", "sed", "tr", "diff",
    "cmp", "md5sum", "sha256sum", "tree", "basename", "dirname", "realpath", "readlink", "xxd",
    "hexdump", "od", "strings", "nproc", "locale", "hostnamectl", "timedatectl", "findmnt",
    "blkid", "lsattr", "getent", "echo", "printf", "true", "false", "test", "[", "printenv",
    "env", "mountpoint", "column", "nl", "tac", "rev", "fold", "paste",
})
_NETWORK = frozenset({"nmap", "ping", "traceroute", "tracepath", "dig", "host", "nslookup"})
_WRITE = frozenset({
    "rm", "mv", "cp", "mkdir", "touch", "ln", "tee", "chmod", "chown", "chgrp", "mount", "umount",
    "apt", "apt-get", "dpkg", "dd", "shred", "mkfs", "bash", "sh", "zsh", "curl", "wget", "nc",
    "netcat", "ssh", "scp", "python", "python3", "perl", "ruby", "node", "tar", "unzip", "zip",
})
_PRIV = frozenset({"sudo", "sudoedit", "su", "doas", "pkexec"})
_READ_SYSTEMCTL = frozenset({
    "status", "is-active", "is-enabled", "is-failed", "show", "list-units", "list-unit-files",
    "list-jobs", "cat", "help", "--version", "-h",
})
_READ_UDISKS = frozenset({"dump", "status", "info", "monitor", "help"})
_READ_UDEV = frozenset({"info", "test", "test-builtin", "settle", "monitor"})
_READ_GIT = frozenset({"status", "diff", "log", "show", "rev-parse", "remote", "blame", "grep"})
_IP_WRITE = frozenset({
    "add", "del", "delete", "set", "change", "replace", "flush", "append", "save", "restore",
})
_SUB = ("$(", "`", "<(", ">(")
_USER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9._-]{0,31}$")


@dataclass(frozen=True)
class Verdict:
    category: str
    reason: str
    via_sudo: bool = False
    hard_block: str = ""


def timeout_for(category: str) -> int:
    if category == NETWORK:
        return config.INVEST_TIMEOUT_NETWORK
    if category == INSPECT:
        return config.INVEST_TIMEOUT_INSPECT
    return config.INVEST_TIMEOUT_OTHER


def allowed(verdict: Verdict, write_mode: bool) -> bool:
    """False when the command must not run. A hard block is never allowed."""
    if verdict.hard_block:
        return False
    if verdict.category in (INSPECT, NETWORK):
        return True
    return write_mode


def block_reason(verdict: Verdict, write_mode: bool) -> str:
    if verdict.hard_block:
        return verdict.hard_block
    if not allowed(verdict, write_mode):
        return f"{CATEGORY_LABEL.get(verdict.category, 'this')} is blocked until Allow changes is on"
    return ""


def _worse(left: str, right: str) -> str:
    return left if _RANK[left] >= _RANK[right] else right


def _base(token: str) -> str:
    return token.rsplit("/", 1)[-1].lower()


def _words(segment: list[str]) -> list[str]:
    words = list(segment)
    for _ in range(len(segment)):
        if words and "=" in words[0] and not words[0].startswith("-") and words[0].split("=", 1)[0].isidentifier():
            words.pop(0)
        else:
            break
    return words


def _systemctl(args: list[str]) -> str:
    flags = [a for a in args if not a.startswith("-")]
    if flags and flags[0].lower() in _READ_SYSTEMCTL:
        return INSPECT
    return WRITE


def _udisks(args: list[str]) -> str:
    flags = [a for a in args if not a.startswith("-")]
    if flags and flags[0].lower() in _READ_UDISKS:
        return INSPECT
    return WRITE


def _udev(args: list[str]) -> str:
    if any(a == "--update" for a in args):
        return WRITE
    flags = [a for a in args if not a.startswith("-")]
    if flags and flags[0].lower() in _READ_UDEV:
        return INSPECT
    return WRITE


def _ip(args: list[str]) -> str:
    if any(a.lower() in _IP_WRITE for a in args):
        return WRITE
    return INSPECT


def _git(args: list[str]) -> str:
    if not args:
        return INSPECT
    if args[0].lower() == "branch" and any(a in ("-d", "-D") for a in args[1:]):
        return WRITE
    if args[0].lower() in _READ_GIT:
        return INSPECT
    return WRITE


def _find(args: list[str]) -> str:
    bad = {"-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprintf"}
    if any(a in bad for a in args):
        return WRITE
    return INSPECT


def _sed(args: list[str]) -> str:
    for arg in args:
        if arg in ("-i", "--in-place") or (arg.startswith("-i") and not arg.startswith("--")):
            return WRITE
    return INSPECT


def _one(segment: list[str]) -> tuple[str, str]:
    """Return (category, reason) for one simple command."""
    words = _words(segment)
    if not words:
        return INSPECT, ""
    cmd = _base(words[0])
    args = words[1:]
    if cmd in _PRIV:
        return PRIVILEGED, f"uses {cmd}"
    if cmd == "command":
        if args[:1] in (["-v"], ["-V"]):
            return INSPECT, ""
        return WRITE, "command can hide another program"
    special = {
        "systemctl": _systemctl, "udisksctl": _udisks, "udevadm": _udev, "ip": _ip, "git": _git,
        "find": _find, "sed": _sed,
    }
    if cmd in special:
        category = special[cmd](args)
        if category == WRITE:
            return WRITE, f"{cmd} would change something"
        return category, ""
    if cmd in _WRITE:
        return WRITE, f"{cmd} would change something"
    if cmd in _NETWORK:
        return NETWORK, "network scan"
    if cmd in _INSPECT:
        return INSPECT, ""
    return WRITE, f"unknown command '{cmd[:40]}'"


def _redirect_write(redirects: list[str]) -> bool:
    for target in redirects:
        if target in ("/dev/null",) or target.isdigit():
            continue
        return True
    return False


def classify(command: str) -> Verdict:
    """Sort one command line. Unknown and unreadable commands count as changes."""
    text = (command or "").strip()
    if not text:
        return Verdict(WRITE, "empty command", hard_block="empty command")
    if "\x00" in text or len(text) > config.MAX_COMMAND_CHARS:
        return Verdict(WRITE, "command is too long", hard_block="command is too long or not text")
    if any(marker in text for marker in _SUB):
        return Verdict(PRIVILEGED, "command substitution", hard_block="use one simple command, not $() or backticks")
    try:
        segments, redirects = _linux_segments(text)
    except ValueError:
        return Verdict(WRITE, "could not parse the command", hard_block="could not parse the command")
    if not segments:
        return Verdict(WRITE, "empty command", hard_block="empty command")
    if left_running(text):
        return Verdict(WRITE, endless.BACKGROUND, hard_block=f"do not use &: {endless.BACKGROUND}")
    category = INSPECT
    reason = ""
    via = False
    for segment in segments:
        words = _words(segment)
        words = words[1:] if words[:1] == ["sudo"] else words
        never = endless.why(_base(words[0]), words[1:]) if words else ""
        if never:
            return Verdict(WRITE, never, hard_block=never)
        part, why = _one(segment)
        category = _worse(category, part)
        if why and not reason:
            reason = why
        words = _words(segment)
        if words and _base(words[0]) == "sudo":
            via = True
    if _redirect_write(redirects) and category in (INSPECT, NETWORK):
        category = WRITE
        reason = reason or "writes output to a file"
    if via and (len(segments) != 1 or any(op in text for op in ("|", ";", "&&", "||", "\n"))):
        via = False
        category = PRIVILEGED
        reason = "run one sudo command at a time"
        return Verdict(category, reason, False, "run one sudo command at a time")
    if not reason:
        reason = CATEGORY_LABEL[category]
    return Verdict(category, reason, via and category == PRIVILEGED)


def sudo_inner(command: str) -> tuple[str, str]:
    """Return ``(command to run as root, error)``. The password is not part of either."""
    if any(op in command for op in ("|", ";", "&&", "||", "\n")):
        return "", "run one sudo command at a time"
    try:
        words = shlex.split(command)
    except ValueError:
        return "", "could not parse the sudo command"
    if len(words) < 2 or words[0] != "sudo":
        return "", "Ember will not run that. Use one sudo command."
    index = 1
    run_as = ""
    while index < len(words):
        word = words[index]
        if word == "--":
            index += 1
            break
        if word in ("-u", "--user") and index + 1 < len(words):
            run_as = words[index + 1]
            index += 2
            continue
        if word.startswith("--user="):
            run_as = word.split("=", 1)[1]
            index += 1
            continue
        if word.startswith("-"):
            if not word.startswith("--") and "u" in word[1:]:
                return "", "write sudo -u user as its own word"
            index += 1
            continue
        break
    inner = words[index:]
    if not inner:
        return "", "sudo had no command"
    if run_as:
        if not _USER_RE.match(run_as):
            return "", "that user name is not allowed"
        inner = ["sudo", "-n", "-u", run_as, "--", *inner]
    return shlex.join(inner), ""
