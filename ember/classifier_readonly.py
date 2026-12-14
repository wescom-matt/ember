"""Commands that look read-only but can write, send data, or run other programs.

Each check is an allowlist where the tool has many ways to do harm (curl, wget,
awk, sed). Anything not recognised is reported, so the user is asked first.
"""

from __future__ import annotations

import re

CURL_SHORT = frozenset("sSfIiLvk46")
CURL_LONG = frozenset(
    ["--silent", "--show-error", "--fail", "--head", "--include", "--location", "--verbose", "--insecure",
     "--ipv4", "--ipv6"]
)
CURL_VALUE = frozenset(["-m", "--max-time", "--connect-timeout"])
AWK_UNSAFE = re.compile(r"system\s*\(|getline|\||>>|\bprintf?\b[^;}\n]*>|@load|@include")
_ADDR = r"(?:\d+|\$|/(?:[^/\;]|\\.)*/)"
SED_PRINT = re.compile(rf"^\s*(?:{_ADDR}(?:\s*,\s*{_ADDR})?)?\s*!?\s*[pdq=]?\s*$")
SED_SUBST = re.compile(r"^\s*s([/|#,:])(?:(?!\1)[^\\]|\\.)*\1(?:(?!\1)[^\\]|\\.)*\1[gpiI0-9]*\s*$")
SED_FLAGS = frozenset("nErsuz")
RUNS_PROGRAM = {
    "tar": ("--to-command", "--checkpoint-action", "--use-compress-program", "-i", "--rmt-command"),
    "sort": ("--compress-program", "--output", "-o"),
    "rg": ("--pre",),
    "find": ("-fprint", "-fprint0", "-fprintf", "-fls"),
    "zip": ("-tt", "--unzip-command"),
    "git": ("-c", "--exec-path", "--upload-pack", "--receive-pack", "--extcmd", "--open-files-in-pager"),
}


def _curl_ok(args: list[str]) -> bool:
    skip = False
    for i, arg in enumerate(args):
        if skip:
            skip = False
        elif arg in CURL_VALUE or (arg in ("-o", "--output") and args[i + 1 : i + 2] == ["/dev/null"]):
            skip = True
        elif arg.startswith("--"):
            if arg not in CURL_LONG:
                return False
        elif arg.startswith("-") and not set(arg[1:]) <= CURL_SHORT or arg.startswith("@"):
            return False
    return True


def _wget_ok(args: list[str]) -> bool:
    """Safe only when nothing is saved or uploaded: --spider, or output to stdout."""
    flags = [a for a in args if a.startswith("-")]
    if any(a.startswith(("--post", "--body", "--method", "--input", "--config")) for a in flags):
        return False
    if any(a.startswith(("-e", "-i", "--execute", "-o", "-a", "--output-file")) for a in flags):
        return False
    return "--spider" in args or "-qO-" in args or "-O-" in args


def _awk_ok(args: list[str]) -> bool:
    if any(a.startswith(("-f", "-i", "-l", "-E", "-e", "--")) for a in args):
        return False
    return not any(AWK_UNSAFE.search(a) for a in args)


def _sed_ok(args: list[str]) -> bool:
    scripts: list[str] = []
    expect = False
    for arg in args:
        if expect:
            scripts.append(arg)
            expect = False
        elif arg == "-e":
            expect = True
        elif arg.startswith("--"):
            if arg not in ("--quiet", "--silent", "--regexp-extended"):
                return False
        elif arg.startswith("-") and len(arg) > 1:
            if not set(arg[1:]) <= SED_FLAGS | {"i"}:
                return False
        elif not scripts and "-e" not in args:
            scripts.append(arg)
    return all(SED_SUBST.match(s) or all(SED_PRINT.match(p) for p in s.split(";")) for s in scripts)


def hidden_effect(cmd: str, args: list[str]) -> str:
    """Return why this command needs a confirm, or an empty string."""
    if cmd == "curl" and not _curl_ok(args):
        return "curl may send data, change a server, or save a file"
    if cmd == "wget" and not _wget_ok(args):
        return "wget may send data or save a file"
    if cmd == "awk" and not _awk_ok(args):
        return "awk script may run commands or write files"
    if cmd == "sed" and not _sed_ok(args):
        return "sed script may run commands or write files"
    for flag in RUNS_PROGRAM.get(cmd, ()):
        if any(a.lower() == flag or a.lower().startswith(flag + "=") for a in args):
            return f"{cmd} {flag} can run a program or write a file"
    return ""
