"""PowerShell, run from the Linux side of a Windows computer.

Los Gatos answers as Linux and runs Windows programs from there. Two things went wrong with that. Bash filled in
`$_` inside the double quotes before PowerShell saw it, so a correct command failed. And every PowerShell command
waited for a click, also one that only reads, after the user had said that reading is fine.
"""

from __future__ import annotations

import re

POWERSHELL = "/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe"
_CALL = re.compile(
    r"""(?:^|[\s;|&])["']?(?:/[\w./ -]{1,160}/)?(?:powershell|pwsh)(?:\.exe)?["']?(?=\s)""", re.IGNORECASE)
_NAMES = frozenset({"powershell", "powershell.exe", POWERSHELL.lower()})
_QUIET_FLAGS = frozenset({"-noprofile", "-nologo", "-noninteractive"})
_COMMAND_FLAGS = frozenset({"-command", "-c"})
# Only these may run without a click. They report and cannot change anything.
_READERS = frozenset({
    "get-pnpdevice", "get-pnpdeviceproperty", "get-ciminstance", "get-process", "get-service", "get-computerinfo",
    "get-volume", "get-disk", "get-physicaldisk", "get-partition", "get-psdrive", "get-netadapter",
    "get-netipaddress", "get-netipconfiguration", "get-netneighbor", "get-date", "get-hotfix", "get-printer",
})
_SHAPERS = frozenset({
    "select-object", "sort-object", "format-table", "format-list", "measure-object", "out-string", "convertto-csv",
})
_VALUE = r"(?:'[^'$`]{0,200}'|[\w.*:,-]{1,120})"
_ARGS = re.compile(rf"(?:\s+(?:-[a-z]{{1,30}}|{_VALUE}))*", re.IGNORECASE)
_TEST = (rf"\$_\.\w{{1,60}}\s+-(?:i|c)?(?:not)?(?:match|like|eq|ne|gt|ge|lt|le|contains)\s+{_VALUE}")
_WHERE = re.compile(rf"where-object\s*\{{\s*{_TEST}(?:\s+-(?:and|or)\s+{_TEST}){{0,8}}\s*\}}", re.IGNORECASE)
_ELSEWHERE = re.compile(r"-(?:computername|cimsession)\b", re.IGNORECASE)
_PIPE = re.compile(r"'[^']*'|\|")
MAX_PARTS = 10


def keep_dollars(command: str) -> str:
    """The same command with `$` and backticks in PowerShell's double-quoted text kept away from bash."""
    found = _CALL.search(command or "")
    if not found:
        return command
    out, quote, skip = [command[:found.end()]], "", False
    for at in range(found.end(), len(command)):
        char = command[at]
        if skip:
            skip = False
        elif char == "\\" and quote != "'":
            skip = True
        elif quote:
            if char == quote:
                quote = ""
            elif quote == '"' and char in "$`":
                out.append("\\")
        elif char in "\"'":
            quote = char
        elif char in ";|&":  # the rest belongs to bash
            out.append(command[at:])
            return "".join(out)
        out.append(char)
    return "".join(out)


_CMDLET = re.compile(r"^(?:Get|Test|Select|Measure|Resolve|Find)-[A-Z]\w{1,40}$")


def is_cmdlet(word: str) -> bool:
    """A PowerShell command by its name, such as Get-PnpDevice. Linux has none that look like this."""
    return bool(_CMDLET.match(word))


def through_powershell(command: str) -> str:
    """A bare PowerShell command, put so that the Linux side can run it. Bash only said "command not found"."""
    words = (command or "").split(maxsplit=1)
    if not words or not is_cmdlet(words[0]) or "\n" in command.strip():
        return command
    inside = command.strip().replace("\\", "\\\\").replace('"', '\\"')
    return f'{POWERSHELL} -NoProfile -Command "{inside}"'


def is_powershell(program: str) -> bool:
    """Only Windows' own PowerShell: a file of that name somewhere else could be anything."""
    return program.lower() in _NAMES


def only_reads(args: list[str]) -> bool:
    """Whether PowerShell called with these arguments can only report. Anything not recognised is a no."""
    rest = list(args)
    while rest and rest[0].lower() in _QUIET_FLAGS:
        rest.pop(0)
    if len(rest) < 2 or rest[0].lower() not in _COMMAND_FLAGS:
        return False
    body = " ".join(rest[1:]).replace("\\$", "$").strip()  # as PowerShell gets it, after bash took the backslash
    if _ELSEWHERE.search(body):
        return False
    parts = _split(body)
    return 0 < len(parts) <= MAX_PARTS and _reader(parts[0]) and all(_shaper(part) for part in parts[1:])


def _split(body: str) -> list[str]:
    """The parts of a pipeline. A bar inside quotes is text."""
    parts, last = [], 0
    for mark in _PIPE.finditer(body):
        if mark.group(0) == "|":
            parts.append(body[last:mark.start()].strip())
            last = mark.end()
    return [*parts, body[last:].strip()]


def _reader(part: str) -> bool:
    name = part.split(None, 1)[0].lower() if part else ""
    return name in _READERS and bool(_ARGS.fullmatch(part[len(name):]))


def _shaper(part: str) -> bool:
    if _WHERE.fullmatch(part):
        return True
    name = part.split(None, 1)[0].lower() if part else ""
    return name in _SHAPERS and bool(_ARGS.fullmatch(part[len(name):]))
