"""Where a missing program really is.

Los Gatos answers as Linux, but it is the Linux side of a Windows computer: nmap was installed, on Windows, and
Ember said four times that it was not there. When a program is missing, Ember looks for it itself and says where
it is, instead of leaving the model to guess.
"""

from __future__ import annotations

import logging
import re
import shlex
from collections.abc import Callable

from ember import config
from ember.runner import RunResult

Look = Callable[[str, int], RunResult]

LOG = logging.getLogger("ember.notfound")
LOOK_SEC = 20
MAX_PATHS = 3
WHERE = "/mnt/c/Windows/System32/where.exe"
_NOT_FOUND = re.compile(r"(?:^|\n)(?:[^\n]*: )?(?P<name>[\w.+-]{1,40}): (?:command not found|not found)", re.M)
_NO_SUCH = re.compile(r"(?:^|\n)(?:bash|sh): (?P<name>[\w.+-]{1,40}): No such file", re.M)
_ASKED = re.compile(r"\b(?:command -v|which|type -p|whereis)\s+(?P<name>[\w.+-]{1,40})")
_NAME_OK = re.compile(r"^[\w.+-]{1,40}$")


def missing_name(command: str, result: RunResult) -> str:
    """The program a command could not find, or "". Covers both "not found" and a fruitless `command -v`."""
    text = f"{result.output or ''}\n{result.error or ''}"
    for pattern in (_NOT_FOUND, _NO_SUCH):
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
            f"/mnt/c/Tools/{safe}/bin/{safe}.exe 2>/dev/null | head -{MAX_PATHS}")


def _paths(output: str) -> list[str]:
    """The Windows paths in the answer, as paths this computer can run."""
    out: list[str] = []
    for raw in (output or "").splitlines()[:2 * MAX_PATHS]:
        line = raw.strip().strip('"')
        if not line:
            continue
        if re.match(r"^[A-Za-z]:\\\\?", line):
            drive, _, rest = line.partition(":")
            line = f"/mnt/{drive.lower()}/{rest.lstrip(chr(92)).replace(chr(92), '/')}"
        if line.startswith("/mnt/") and line not in out:
            out.append(line)
    return out[:MAX_PATHS]


def with_path(command: str, name: str, path: str) -> str:
    """The same command with the bare program name replaced by its real path, quoted."""
    words = (command or "").split()
    if not words or words[0] != name:
        return ""
    return " ".join([shlex.quote(path), *words[1:]])[:config.MAX_COMMAND_CHARS]


READY = "Run exactly this now: "


def found_name(note_text: str) -> str:
    """The program a finding is about, or "". Used to check the new question is still about that program."""
    _, _, rest = (note_text or "").partition("[ember: ")
    name = rest.split(" ", 1)[0].strip() if rest else ""
    return name if _NAME_OK.match(name) else ""


def ready_command(note_text: str) -> str:
    """The command a finding left ready to run, or "". It is the one that failed, with the real path in it."""
    _, _, rest = (note_text or "").partition(READY)
    command = rest.partition(" .")[0].strip() if rest else ""
    return command[:config.MAX_COMMAND_CHARS]


def note(spec_os: str, spec_name: str, name: str, look: Look, command: str = "") -> str:
    """A line for the model about where `name` is, or "". `look` runs one command on that computer."""
    if not name or not _NAME_OK.match(name) or spec_os == "windows":
        return ""
    try:
        result = look(_line(name), LOOK_SEC)
    except (OSError, RuntimeError) as exc:  # a lookup must never cost the user their answer
        LOG.warning("could not look for %s on %s: %s", name, spec_name, exc)
        return ""
    paths = _paths(result.output or "")
    if not paths:
        return (f"\n[ember: {name} is not installed on {spec_name}, and its Windows side does not have it either "
                f"(or there is no Windows side). Do not say it is there, and do not try the bare name again.]")
    where = paths[0]
    fixed = with_path(command, name, where)
    this_one = f" {READY}{fixed} ." if fixed else ""
    return (f"\n[ember: {name} is not on the Linux side of {spec_name}, but Windows has it. Ember looked: "
            f"{', '.join(paths)}. To use it from here, run it by that whole path, quoted.{this_one} "
            f"Anything it prints about drives is Windows' own, not Linux's.]")
