"""Where a missing program really is.

Los Gatos answers as Linux, but it is the Linux side of a Windows computer: nmap was installed, on Windows, and
Ember said four times that it was not there. When a program is missing, Ember looks for it itself and says where
it is, instead of leaving the model to guess.
"""

from __future__ import annotations

import logging
import re
import shlex
import sqlite3
from collections.abc import Callable

from ember import config, winside
from ember.runner import RunResult

Look = Callable[[str, int], RunResult]

LOG = logging.getLogger("ember.notfound")
LOOK_SEC = 20
MAX_PATHS = 3
WHERE = "/mnt/c/Windows/System32/where.exe"
_NOT_FOUND = re.compile(r"(?:^|\n)(?:[^\n]*: )?(?P<name>[\w.+-]{1,40}): (?:command not found|not found)", re.M)
_NO_SUCH = re.compile(r"(?:^|\n)(?:bash|sh): (?P<name>[\w.+-]{1,40}): No such file", re.M)
_NO_CMDLET = re.compile(r"The term '(?P<name>[\w.+-]{1,40})' is not recognized")
_ASKED = re.compile(r"\b(?:command -v|which|type -p|whereis)\s+(?P<name>[\w.+-]{1,40})")
_NAME_OK = re.compile(r"^[\w.+-]{1,40}$")


def missing_name(command: str, result: RunResult) -> str:
    """The program a command could not find, or "". Covers both "not found" and a fruitless `command -v`."""
    text = f"{result.output or ''}\n{result.error or ''}"
    for pattern in (_NO_CMDLET, _NOT_FOUND, _NO_SUCH):
        found = pattern.search(text)
        if found:
            return found.group("name")
    asked = _ASKED.search(command or "")
    if asked and result.exit_code not in (0, None) and not (result.output or "").strip():
        return asked.group("name")
    return ""


def _line(name: str) -> str:
    """One bounded command: ask Windows where the program is, if this computer has a Windows side."""
    safe = shlex.quote(name)
    return (f"test -x {shlex.quote(WHERE)} && {shlex.quote(WHERE)} {safe} 2>/dev/null | head -{MAX_PATHS}; "
            f"ls -d /mnt/c/'Program Files'/*/{safe}.exe /mnt/c/'Program Files (x86)'/*/{safe}.exe "
            f"/mnt/c/Tools/{safe}/bin/{safe}.exe 2>/dev/null | head -{MAX_PATHS}; "
            f"ls -d {shlex.quote(winside.POWERSHELL)} 2>/dev/null")


def _paths(output: str) -> list[str]:
    """The Windows paths in the answer, as paths this computer can run."""
    out: list[str] = []
    for raw in (output or "").splitlines()[:2 * MAX_PATHS + 1]:
        line = raw.strip().strip('"')
        if not line:
            continue
        if re.match(r"^[A-Za-z]:\\\\?", line):
            drive, _, rest = line.partition(":")
            line = f"/mnt/{drive.lower()}/{rest.lstrip(chr(92)).replace(chr(92), '/')}"
        if line.startswith("/mnt/") and line not in out:
            out.append(line)
    return out[:MAX_PATHS + 1]


_IN_POWERSHELL = re.compile(
    r"""powershell(?:\.exe)?["']?\s[^"]{0,80}-c(?:ommand)?\s+"(?P<inside>[^"$|;&`'\\]{1,200})"\s*$""",
    re.IGNORECASE)


def with_path(command: str, name: str, path: str) -> str:
    """The same command with the bare program name replaced by its real path, quoted."""
    # Where a program name can stand: at the start, or after && || ; or |. Both halves of "nmap A && nmap B" change.
    spot = re.compile(rf"(^\s*|(?:&&|\|\||[;|])\s*){re.escape(name)}(?=\s|$)")
    inside = _IN_POWERSHELL.search(command or "")  # "ffmpeg -version" in PowerShell: bash can run it directly
    for line in (command or "", inside.group("inside") if inside else ""):
        fixed, count = spot.subn(lambda found: found.group(1) + shlex.quote(path), line)
        if count:
            return fixed.strip() if len(fixed) <= config.MAX_COMMAND_CHARS else ""
    return ""


READY = "Run exactly this now: "
READY_END = " . Anything it prints"  # a bare " ." would cut a command short at " ./file"


def found_name(note_text: str) -> str:
    """The program a finding is about, or "". Used to check the new question is still about that program."""
    _, _, rest = (note_text or "").partition("[ember: ")
    name = rest.split(" ", 1)[0].strip() if rest else ""
    return name if _NAME_OK.match(name) else ""


def ready_command(note_text: str) -> str:
    """The command a finding left ready to run, or "". It is the one that failed, with the real path in it."""
    _, _, rest = (note_text or "").partition(READY)
    command, end, _ = rest.partition(READY_END)
    return command.strip() if end else ""  # a note that was cut off holds only part of a command


_SHELLS = ("powershell", "powershell.exe")
# What Windows calls the same question. Linux's own USB list is empty there even when it is installed.
_SAME_ON_WINDOWS = {
    "lsusb": "Get-PnpDevice -PresentOnly | Where-Object { $_.InstanceId -match '^(USB|FTDIBUS)' } | "
             "Select-Object Class,FriendlyName,InstanceId | ConvertTo-Csv -NoTypeInformation",
}


# A program by its full path on a Windows disk: "/mnt/c/Tools/ffmpeg/bin/ffmpeg.exe -version".
_ON_WINDOWS_DISK = re.compile(
    r"""^\s*(?P<quote>["']?)(?P<path>/mnt/[a-z]/[^"'\n]{1,200}?\.exe)(?P=quote)(?=\s|$)""", re.IGNORECASE)


def where_it_is(conn: sqlite3.Connection, conv_id: int, command: str, target_id: int) -> int:
    """The computer a program's full path was found on in this chat, or the one that was asked for.

    Ember found ffmpeg on Los Gatos, and the next question ran that same path on the P1, which has no C: drive.
    """
    asked = _ON_WINDOWS_DISK.match(command or "")
    if not asked:
        return target_id
    path = asked.group("path")
    rows = conn.execute(
        "SELECT target_id FROM actions WHERE conversation_id = ? AND target_id > 0 AND status = 'ran' "
        "AND (instr(found, ?) > 0 OR (instr(command, ?) > 0 AND exit_code = 0) OR instr(output, ?) > 0 "
        "AND exit_code = 0) ORDER BY id DESC LIMIT 20", (conv_id, path, path, path)).fetchall()
    places = [int(row["target_id"]) for row in rows]
    return places[0] if places and target_id not in places else target_id


_LOOKED = re.compile(r"Windows has it\. Ember looked: (?P<path>/mnt/[^,\n]{1,200}?\.exe)")


def found_before(conn: sqlite3.Connection, conv_id: int, spec_name: str, name: str, command: str) -> str:
    """The note for a program that this chat found on another computer a moment ago, or "".

    "What version?" after "Los Gatos has ffmpeg, on Windows" ran ffmpeg on the P1 and answered that it is missing.
    """
    rows = conn.execute("SELECT found, target_name FROM actions WHERE conversation_id = ? AND found != '' "
                        "AND target_name != ? ORDER BY id DESC LIMIT 20", (conv_id, spec_name)).fetchall()
    for row in rows:
        looked = _LOOKED.search(str(row["found"]))
        if not looked or found_name(str(row["found"])).lower() != name.lower():
            continue
        fixed = with_path(command, name, looked.group("path"))
        if fixed:
            return (f"\n[ember: {name} is not on {spec_name}, but this chat found it on {row['target_name']}: "
                    f"{looked.group('path')}. {READY}{fixed}{READY_END} comes from {row['target_name']}.]")
    return ""


def has_windows(look: Look) -> bool:
    """Whether this Linux is the Linux side of a Windows computer."""
    return winside.POWERSHELL in (look(f"ls -d {shlex.quote(winside.POWERSHELL)} 2>/dev/null", LOOK_SEC).output or "")


def windows_way(spec_name: str, name: str, why: str = "") -> str:
    """The note for something that is not on the Linux side of a Windows computer: how to ask Windows instead."""
    asks = _SAME_ON_WINDOWS.get(name.lower(), "")
    how = (f"{READY}{winside.POWERSHELL} -NoProfile -Command \"{asks}\"{READY_END} is what Windows sees.]" if asks
           else f"For USB devices and serial ports that is: {winside.POWERSHELL} -NoProfile -Command "
                f"\"{_SAME_ON_WINDOWS['lsusb']}\" . For anything else put another Get- command in it.]")
    return (f"\n[ember: {why or f'{name} is not on {spec_name}'}. {spec_name} is a Windows computer and this is its "
            "Linux side, "
            f"so USB devices, serial ports and drives are asked for through PowerShell. {how}")


_CMDLET = re.compile(r"^[A-Za-z]{2,20}-\w{2,40}$")
_ABOUT_PORTS = re.compile(r"usb|serial|comport|pnp|port$", re.IGNORECASE)


def _no_cmdlet(spec_os: str, spec_name: str, name: str) -> str:
    """The note for a PowerShell command that does not exist. A 4B made up Get-USBDevice and kept to it."""
    head = f"\n[ember: {name} is not a PowerShell command on {spec_name}. Do not use it again. "
    if not _ABOUT_PORTS.search(name):
        return f"{head}Use one that you are sure exists.]"
    asks = _SAME_ON_WINDOWS["lsusb"]
    line = asks if spec_os == "windows" else f"{winside.POWERSHELL} -NoProfile -Command \"{asks}\""
    return f"{head}{READY}{line}{READY_END} is what Windows sees on its USB and serial ports.]"


def note(spec_os: str, spec_name: str, name: str, look: Look, command: str = "") -> str:
    """A line for the model about where `name` is, or "". `look` runs one command on that computer."""
    if _CMDLET.match(name or "") and name[0].isupper():
        return _no_cmdlet(spec_os, spec_name, name)
    if not name or not _NAME_OK.match(name) or spec_os == "windows":
        return ""
    try:
        result = look(_line(name), LOOK_SEC)
    except (OSError, RuntimeError) as exc:  # a lookup must never cost the user their answer
        LOG.warning("could not look for %s on %s: %s", name, spec_name, exc)
        return ""
    paths = _paths(result.output or "")
    windows = winside.POWERSHELL in paths
    if name.lower() not in _SHELLS:
        paths = [p for p in paths if p != winside.POWERSHELL]
    if not paths and windows:
        return windows_way(spec_name, name)
    if not paths:
        return (f"\n[ember: {name} is not installed on {spec_name}, and its Windows side does not have it either "
                f"(or there is no Windows side). Do not say it is there, and do not try the bare name again.]")
    where = paths[0]
    fixed = with_path(command, name, where)
    this_one = f" {READY}{fixed}" if fixed else ""
    return (f"\n[ember: {name} is not on the Linux side of {spec_name}, but Windows has it. Ember looked: "
            f"{', '.join(paths)}. To use it from here, run it by that whole path, quoted.{this_one}"
            f"{READY_END if fixed else ' Anything it prints'} about drives is Windows' own, not Linux's.]")
