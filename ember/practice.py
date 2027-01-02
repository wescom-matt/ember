"""Before a command can take files away: a practice run on a throwaway copy, and the list of files it would touch.

A small model writes a clean-up script that deletes the newest backups and says it keeps them. Reading the script again
does not help it: asked to check, it calls right and wrong scripts wrong alike. So Ember does the command for real where
nothing can be lost (practice_helper), shows the exact files, and works out by itself what looks off.
"""

from __future__ import annotations

import base64
import functools
import json
import re
import shlex
import zlib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ember import invest_classify, winside
from ember.classifier import WIN_DELETE, _linux_segments
from ember.runner import RunResult

LIMIT_SEC = 60
START_SEC = 15  # on top: to log in, set up and clean up
CLEAR, LIST, CANNOT = "clear", "list", "cannot"
STATUS = "Doing a practice run first, on a throwaway copy…"
REASON = "it deletes or changes files"
SINCE = "The files have changed since the last practice run, so look again."
SENT_BACK = "The user did not run this."
KINDS = ("deleted", "changed", "moved", "new")
SHOWN = 12  # names in the note for the model

_SHELLS = frozenset({"bash", "sh", "zsh", "dash", "ksh", "source", ".", "eval", "exec"})
_LANGUAGES = frozenset({"python", "python3", "perl", "ruby", "node", "php", "xargs", "parallel"})
_FILES = frozenset({
    "rm", "rmdir", "unlink", "shred", "truncate", "mv", "cp", "rsync", "dd", "tee", "tar", "unzip", "gzip", "gunzip",
    "bzip2", "bunzip2", "xz", "unxz", "7z", "ln", "install", "rename", "sqlite3", "sponge", "patch",
})
_WRAPPERS = frozenset({"timeout", "nice", "nohup", "env", "time", "ionice", "stdbuf", "setsid"})
_GIT = frozenset({"clean", "checkout", "restore", "reset", "rm", "mv", "stash", "switch", "apply", "revert", "merge",
                  "rebase"})
# These build, install or flash: they need the internet or a cable, take minutes, and ask as before.
_BUILDERS = frozenset({
    "pio", "platformio", "arduino-cli", "esptool", "esptool.py", "chirpc", "make", "cmake", "ninja", "pip", "pip3",
    "npm", "npx", "uv", "cargo", "apt", "apt-get", "dpkg", "dnf", "yum", "pacman", "snap", "flatpak", "ollama",
    "curl", "wget", "avrdude", "dfu-util", "openocd", "st-flash", "picotool", "systemctl", "service", "kill", "pkill",
    "killall", "reboot", "shutdown", "poweroff", "halt", "init", "mount", "umount", "ufw", "iptables", "crontab",
    "mkdir", "touch", "chmod", "chown", "chgrp", "chattr", "passwd", "useradd", "userdel", "visudo", "su", "doas",
    "pkexec", "nc", "netcat", "docker-compose", "ember",
})
_DATABASES = frozenset({"psql", "mysql", "mariadb", "redis-cli", "mongosh"})
_CONTAINERS = frozenset({"rm", "rmi", "prune", "down", "volume", "system", "exec", "run"})
_ONLY_ASKS = (["--version"], ["-V"], ["-v"], ["--help"], ["-h"])
_WIN_FILES = WIN_DELETE | {"move-item", "copy-item", "rename-item", "clear-content", "set-content", "out-file", "mi",
                           "move", "copy", "ren", "robocopy", "xcopy", "powershell", "pwsh", "cmd", "cmd.exe",
                           "python", "py"}
# What a command that reached outside the practice run was after.
_WHY_OUTSIDE = (
    ({"sudo", "su", "doas", "pkexec"}, "It uses sudo"),
    ({"docker", "podman", "kubectl"}, "It uses containers"),
    ({"systemctl", "service", "crontab", "at", "reboot", "shutdown", "poweroff"}, "It changes services or schedules"),
    ({"ssh", "scp", "sftp", "rclone"}, "It works on another computer"),
    ({"psql", "mysql", "redis-cli"}, "It uses a database"),
    ({"curl", "wget"}, "It uses the internet"),
    ({"apt", "apt-get", "snap", "flatpak"}, "It installs or removes programs"),
    ({"mount", "umount"}, "It connects or disconnects a disk"),
    ({"cmd.exe", "powershell.exe", "wsl.exe"}, "It starts a Windows program"),
)
_NO_NETWORK = re.compile(r"name resolution|network is unreachable|could not resolve|connection refused", re.I)
_WANTS_COPY = re.compile(r"\b(back ?ups?|back(ed|ing)? up|archive|snapshot|save a copy)\b", re.I)
# Starts the helper from its own text; see practice_helper.SOURCE.
_START = ("import sys,zlib,base64;s=zlib.decompress(base64.b64decode(sys.argv.pop(1))).decode();"
          "g={'__name__':'practice'};exec(s,g);g['SOURCE']=s;sys.exit(g['main'](sys.argv[1:]))")

Runner = Callable[[str, int], RunResult]


@dataclass
class Ask:
    """What there is to practise in a command."""

    needed: bool = False
    chosen: bool = False  # by a script or a pattern, so that nobody typed the names of the files
    outside: str = ""  # why it cannot be practised, when the command itself shows it
    scripts: list[str] = field(default_factory=list)


def look(command: str, os_type: str) -> Ask:
    """Whether a command is a script, or can delete, move, overwrite or empty files."""
    text = command.strip()
    if os_type == "windows":
        said = {w.lower() for w in re.findall(r"[\w.-]+", text)}
        hit = bool(said & _WIN_FILES) or ".ps1" in text.lower() or ">" in text
        return Ask(hit, True, "It runs on Windows" if hit else "")
    ask = Ask(chosen=any(m in text for m in ("$(", "`", "<(", ">(")))
    try:
        segments, redirects = _linux_segments(text)
    except ValueError:
        return Ask(True, True)
    ask.needed = ask.chosen or any(not t.isdigit() and t != "/dev/null" for t in redirects)
    folder = ""
    for segment in segments:
        words = _bare(segment, ask)
        if words[:1] == ["cd"] and len(words) == 2:
            folder = words[1] if words[1][:1] in "/~" else f"{folder}/{words[1]}".lstrip("/") if folder else words[1]
        elif words:
            _one(words, folder, ask)
    if not ask.needed:
        ask.outside = ""
    return ask


def _bare(segment: list[str], ask: Ask) -> list[str]:
    """The command without what stands before it: variables, sudo, timeout 10 …"""
    words = invest_classify._words(segment)
    for _ in range(4):
        name = words[0].rsplit("/", 1)[-1] if words else ""
        if name == "sudo":
            ask.outside = "It uses sudo"
        elif name not in _WRAPPERS:
            break
        words = words[1:]
        while words and (words[0].startswith("-") or re.fullmatch(r"[\d.]+[smhd]?|\w+=.*", words[0])):
            words = words[1:]
    return words


def _one(words: list[str], folder: str, ask: Ask) -> None:
    name, args = words[0].rsplit("/", 1)[-1].lower(), words[1:]
    if args in _ONLY_ASKS or (winside.is_powershell(words[0]) and winside.only_reads(args)):
        return
    if name in _SHELLS or name in _LANGUAGES or re.fullmatch(r"python3\.\d+", name):
        ask.needed = ask.chosen = True
        _script(args, folder, ask)
    elif name == "find" or name == "sed" or name == "git":
        hit = {"find": invest_classify._find, "sed": invest_classify._sed}.get(name)
        if (hit(args) == invest_classify.WRITE) if hit else bool(args and args[0].lower() in _GIT):
            ask.needed = ask.chosen = True
    elif name in _FILES or name.startswith("mkfs"):
        ask.needed = True
        ask.chosen = ask.chosen or any(c in a for a in args for c in "*?[{")
        if any(a.removeprefix("of=").startswith("/dev/") and a.rsplit("/")[-1] not in ("null", "zero") for a in args):
            ask.outside = ask.outside or "It writes to a disk or device"
    elif name in _DATABASES or name in ("docker", "podman", "kubectl", "scp", "sftp", "ssh"):
        _elsewhere(name, args, ask)
    elif name in _BUILDERS and not (name == "make" and any("clean" in a for a in args)):
        return
    elif "/" in words[0] and not words[0].startswith(("/usr/", "/bin/", "/sbin/")):
        ask.needed = ask.chosen = True
        ask.scripts.append(_join(folder, words[0]))
    elif invest_classify._one(words)[0] == invest_classify.WRITE:
        ask.needed = ask.chosen = True


def _elsewhere(name: str, args: list[str], ask: Ask) -> None:
    if name in _DATABASES:
        why = "It uses a database"
    elif name in ("docker", "podman", "kubectl"):
        if not {a.lower() for a in args} & (_CONTAINERS | {"delete"}):
            return
        why = "It uses containers"
    else:
        there = " ".join([a for a in args if not a.startswith("-")][1:])
        if name == "ssh" and there and invest_classify.classify(there).category == invest_classify.INSPECT:
            return
        why = "It works on another computer"
    ask.needed = ask.chosen = True
    ask.outside = ask.outside or why


def _script(args: list[str], folder: str, ask: Ask) -> None:
    for arg in args:
        if arg in ("-c", "-e", "-m"):
            return  # the command shows it
        if not arg.startswith("-"):
            ask.scripts.append(_join(folder, arg))
            return


def _join(folder: str, path: str) -> str:
    return path if path[:1] in "/~" or not folder else f"{folder.rstrip('/')}/{path}"


@functools.cache
def _packed() -> str:
    text = (Path(__file__).parent / "practice_helper.py").read_bytes()
    return base64.b64encode(zlib.compress(text, 9)).decode()


def line_for(command: str, ask: Ask, login: bool) -> str:
    """The command line that does the practice run, or with a known obstacle only looks at the scripts."""
    data = {"command": command, "login": login, "scripts": ask.scripts[:3], "run": not ask.outside}
    return shlex.join(["python3", "-I", "-c", _START, _packed(), json.dumps(data), str(LIMIT_SEC)])


def run(command: str, ask: Ask, login: bool, runner: Runner, question: str = "") -> dict[str, Any]:
    """The card for a command: its state (clear, list or cannot), a headline, warnings and the files."""
    if ask.outside == "It runs on Windows":
        return _card(CANNOT, ask.outside, {}, [])
    result = runner(line_for(command, ask, login), LIMIT_SEC + START_SEC)
    try:
        found = json.loads(result.output.strip().rsplit("\n", 1)[-1])
    except json.JSONDecodeError:
        found = {}
    if not isinstance(found, dict) or "ok" not in found:
        why = result.error or "that computer needs Python 3 for it"
        return _card(CANNOT, f"The practice run did not work: {why[:200]}", {}, [])
    why = ask.outside or _obstacle(found)
    if why:
        return _card(CANNOT, why, found, [])
    warnings = _warnings(command, ask, found, question)
    touched = found["deleted_total"] or found["moved_total"] or found["changed_total"] > found["grew_total"]
    return _card(LIST if touched or found["cut"] else CLEAR, "", found, warnings)


def _obstacle(found: dict[str, Any]) -> str:
    """Why the list of files is not to be trusted. "" when it is."""
    if not found["ok"]:
        return f"The practice run did not work: {found.get('why')}"
    used = set(found["used"])
    for names, why in _WHY_OUTSIDE:
        if used & names:
            return why
    if used:
        return f"It uses {', '.join(sorted(used))}"
    if found["read_only"]:
        return "It writes to a place that can't be copied for practice"
    if found["code"] != 0 and _NO_NETWORK.search(found["tail"]):
        return "It uses the internet or a service"
    if found["ended"] == "time":
        return f"It takes longer than {LIMIT_SEC} seconds"
    return "It writes more than 4 GB" if found["ended"] == "size" else ""


def _files(n: int) -> str:
    return f"{n:,} file{'' if n == 1 else 's'}"


def _warnings(command: str, ask: Ask, found: dict[str, Any], question: str) -> list[str]:
    out = []
    if ask.chosen:
        for group in found["groups"]:
            out += _wrong_end(group)
        texts = " ".join([command, question, *(s["path"] for s in found["scripts"])]).replace("_", " ")
        if found["deleted_total"] and not found["new_total"] and _WANTS_COPY.search(texts):
            out.append("It leaves no new file behind.")
    if found["emptied_total"]:
        out.append(f"It leaves {_files(found['emptied_total'])} empty.")
    if found["code"] != 0:
        last = found["tail"].strip().rsplit("\n", 1)[-1][:200]
        out.append(f"It stopped with an error (code {found['code']}){': ' + last if last else ''}.")
    if found["cut"]:
        out.append("There were too many files to look at them all.")
    return out[:6]


def _wrong_end(group: dict[str, Any]) -> list[str]:
    """One folder and kind of file: whether it deletes newer ones than it keeps, or every one."""
    gone, kept = group["deleted"], group["kept"]
    where = re.sub(r"^/home/[^/]+(?=/|$)", "~", group["folder"])
    if not kept:
        return [f"It deletes all {gone} of these files in {where} and keeps none."] if gone > 1 else []
    if group["oldest_deleted"] >= group["newest_kept"] and group["newest_deleted"] > group["oldest_kept"]:
        which = "the newest file" if gone == 1 else f"the {gone} newest files"
        return [f"It deletes {which} in {where} and keeps {kept} older one{'' if kept == 1 else 's'}."]
    if gone > 1 and group["newest_deleted"] > group["oldest_kept"]:
        return [f"In {where} it deletes some files that are newer than ones it keeps."]
    return []


def _card(state: str, why: str, found: dict[str, Any], warnings: list[str]) -> dict[str, Any]:
    card: dict[str, Any] = {"state": state, "why": why, "warnings": warnings, "mark": found.get("mark", ""),
                            "scripts": [{k: s[k] for k in ("path", "text")} for s in found.get("scripts", [])],
                            "deletes": found.get("deletes", []) if state == CANNOT else []}
    for kind in KINDS:
        card[kind] = {"total": found.get(kind + "_total", 0), "items": found.get(kind, [])}
    card["head"], card["ok"] = _headline(card)
    return card


def _headline(card: dict[str, Any]) -> tuple[str, str]:
    """(what it would do, the words on the button)"""
    if card["state"] == CANNOT:
        return "Ember can't do a practice run of this one.", "Run without a practice run"
    verbs = {"deleted": "delete", "changed": "change", "moved": "move", "new": "make"}
    parts = [f"{verbs[k]} {_files(card[k]['total'])}" for k in KINDS if card[k]["total"]]
    if not parts:
        return "This would delete and change nothing.", "OK, run it"
    said = " and ".join([", ".join(parts[:-1]), parts[-1]]) if len(parts) > 1 else parts[0]
    return f"This would {said}. Nothing has been touched yet.", f"OK, {parts[0]}"


def of(payload: object) -> dict[str, Any] | None:
    """The practice run kept with a command."""
    data = json.loads(str(payload or "{}"))
    seen = data.get("practice") if isinstance(data, dict) else None
    return seen if isinstance(seen, dict) else None


def same(before: dict[str, Any], after: dict[str, Any]) -> bool:
    """Whether the second practice run, right before the real one, would take away and change the same files."""
    if before["state"] == after["state"] == CLEAR:
        return bool(before["scripts"] == after["scripts"])
    return bool(before["mark"]) and before["mark"] == after["mark"] and after["state"] != CANNOT


def note(card: dict[str, Any], wish: str = "", tools: bool = True) -> str:
    """What the model is told when the user wants the command changed. tools: it can save a file."""
    lines = [f"{SENT_BACK} A practice run on a throwaway copy showed what it does.",
             f"The user asks for this change: {wish.strip()[:500]}" if wish.strip() else "Correct what is wrong."]
    lines += [f"- Wrong: {w}" for w in card["warnings"]]
    if card["why"]:
        lines.append(f"- No practice run is possible: {card['why']}.")
    for kind, verb in (("deleted", "deletes"), ("changed", "changes"), ("moved", "moves"), ("new", "makes")):
        part = card[kind]
        names = [i["path"] for i in part["items"][:SHOWN]]
        more = part["total"] - len(names)
        rest = f" and {more} more" if more > 0 else ""
        lines.append(f"- It {verb} {_files(part['total'])}{': ' + ', '.join(names) + rest if names else ''}")
    if card["scripts"] and tools:
        script = card["scripts"][0]
        lines += [f"The script {script['path']} now:", script["text"][:4_000],
                  f"Now call write_file with the path {script['path']} and the whole corrected script. Do not only "
                  "describe it. After it is saved, call run_command with the same command again."]
    else:
        lines.append("Now call run_command with the corrected command. Do not only describe it." if tools else
                     "Now give the corrected command.")
    return "\n".join(lines)
