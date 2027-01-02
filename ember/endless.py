"""Commands that never end by themselves, and those that must not be cut off early.

A check of the disk or a log ends in seconds. `ping` without a count or `tail -f` never does, so it is not a plain look
around: a person is asked first, or in Investigate the model is told how to ask for a piece instead.
"""

from __future__ import annotations

import re

from ember import config

LONG_SLEEP_SEC = 60
_STREAMS = frozenset({"/dev/zero", "/dev/urandom", "/dev/random", "/dev/full"})
_UNITS = {"s": 1, "m": 60, "h": 3_600, "d": 86_400}
_LIMIT = f"it would run until Ember stops it after {config.COMMAND_TIMEOUT_SEC} s"
BACKGROUND = "it keeps running in the background after the answer"


def _short(args: list[str], letters: str) -> bool:
    """Whether one of these one-letter flags is given, alone, joined ("-fn"), or with its number ("-c4")."""
    return any(re.fullmatch(r"-[A-Za-z\d]+", a) and set(a[1:]) & set(letters) for a in args)


def _long(args: list[str], *names: str) -> bool:
    return any(a == name or a.startswith(name + "=") for a in args for name in names)


def _sleeps(args: list[str]) -> bool:
    total = 0.0
    for arg in args:
        found = re.fullmatch(r"(\d+(?:\.\d+)?)([smhd]?)", arg)
        if not found:
            return not arg.startswith("--")
        total += float(found[1]) * _UNITS[found[2] or "s"]
    return total > LONG_SLEEP_SEC


def why(cmd: str, args: list[str]) -> str:
    """Why this Linux command does not end by itself, with the form that does. "" when it ends."""
    if cmd in ("ping", "ping6") and not _short(args, "cw") and "-V" not in args:
        return f"ping without -c never ends: {_LIMIT}. Use ping -c 4"
    if cmd == "tail" and (_short(args, "fF") or _long(args, "--follow")):
        return f"tail -f never ends: {_LIMIT}. Use tail -n 100"
    if cmd == "journalctl" and (_short(args, "f") or _long(args, "--follow")):
        return f"journalctl -f never ends: {_LIMIT}. Use journalctl -n 100 --no-pager"
    if cmd == "dmesg" and (_short(args, "wW") or _long(args, "--follow", "--follow-new")):
        return f"dmesg -w never ends: {_LIMIT}. Use dmesg"
    if cmd == "top" and not _short(args, "nhv"):
        return f"top never ends: {_LIMIT}. Use top -b -n 1"
    if cmd in ("udevadm", "udisksctl", "ip") and "monitor" in args:
        return f"{cmd} monitor never ends: {_LIMIT}"
    if cmd == "sleep" and _sleeps(args):
        return f"a long wait: {_LIMIT}"
    if cmd != "head" and any(a in _STREAMS or a.removeprefix("if=") in _STREAMS for a in args):
        return f"it reads a device that never ends: {_LIMIT}"
    return ""


def why_windows(cmd: str, args: list[str]) -> str:
    low = [a.lower() for a in args]
    if cmd in ("ping", "ping.exe") and ("-t" in low or "/t" in low):
        return f"ping -t never ends: {_LIMIT}. Use ping without -t"
    if cmd in ("get-content", "gc", "cat", "type") and any(a in ("-wait", "-w", "-wai") for a in low):
        return f"-Wait never ends: {_LIMIT}. Use Get-Content -Tail 100"
    return ""


def background(token: str) -> bool:
    """A lone & between or after commands; not && and not |&."""
    return "&" in token.replace("&&", "").replace("|&", "")


# Cut off halfway, these can leave a computer or a radio broken.
_SLOW_CHANGES = re.compile(
    r"(?:^|[;&|(\n]\s*|\bsudo\s+(?:-\S+\s+)*)(?:\S*/)?"
    r"(?:apt|apt-get|aptitude|dpkg|dnf|yum|pacman|zypper|snap|flatpak|fwupdmgr|do-release-upgrade|needrestart|winget"
    r"|choco|msiexec|pip3?|npm|cargo|docker(?:-compose)?|pio|platformio|arduino-cli|esptool(?:\.py)?|chirpc|avrdude"
    r"|dfu-util|openocd|st-flash|picotool|dd|mkfs\S*|fsck\S*|e2fsck|resize2fs|parted|rsync|scp|make|cmake|ninja|ember\s+library)\b")


def limit_for(command: str, normal: int) -> int:
    """How long a command may take. Installs, builds, copies and flashing get far longer."""
    return max(normal, config.SLOW_COMMAND_SEC) if _SLOW_CHANGES.search(command) else normal
