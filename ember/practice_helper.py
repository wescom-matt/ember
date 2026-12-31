"""Runs on the computer a command is meant for: does the command on a throwaway layer and lists what it touched.

practice.py sends it there as text, so it uses only the standard library, and nothing from Ember. The real folders
are the read-only bottom of an overlay; every write lands in a folder that is thrown away. No network, no services, no
devices, own processes. Needs no root: bubblewrap where user namespaces are restricted, else unshare.
"""

from __future__ import annotations

import ctypes
import filecmp
import glob
import hashlib
import json
import os
import re
import resource
import shlex
import shutil
import signal
import stat
import subprocess  # nosec B404
import sys
import tempfile
import time
from typing import Any

PREFIX = "ember-practice-"
# A private folder is made in it; on disk, not in memory.
BASE = "/var/tmp"  # noqa: S108 # nosec B108
DISKS = {"ext2", "ext3", "ext4", "xfs", "btrfs", "tmpfs", "f2fs"}
SYSTEM = {"proc", "sys", "dev", "run", "boot", "usr", "bin", "sbin", "lib", "lib32", "lib64", "libx32", "etc", "var",
          "snap", "lost+found", "init", "home", "cdrom"}
LISTS = (60, 30, 12, 5, 1)  # as many files of each kind as fit in the answer
MAX_ANSWER, MAX_SCRIPT, MAX_MATCH = 26_000, 6_000, 100_000
MAX_WALK, MAX_WRITE = 200_000, 4_000_000_000
KEEP_FREE = 3_000_000_000
TMP = "/tmp"  # noqa: S108 # nosec B108
TMP_FILES, TMP_BYTES = 300, 10_000_000
STALE_SEC = 3_600
# Proof that the command began: without it a failed set-up would look like a command that touches nothing. What the
# login files of the shell say and use comes before it, and is not the command's doing.
STARTED = "+ember-started"
BEGIN = f"echo {STARTED} >> /dev/ember-notes; echo {STARTED}\n"
NODES = ("null", "zero", "full", "random", "urandom")
# What cannot be practised: it acts through a service, as root, or on another computer.
OUTSIDE = ("sudo", "su", "doas", "pkexec", "docker", "podman", "systemctl", "service", "kubectl", "crontab", "at",
           "curl", "wget", "ssh", "scp", "sftp", "apt", "apt-get", "snap", "flatpak", "psql", "mysql", "redis-cli",
           "nmcli", "reboot", "shutdown", "poweroff", "mount", "umount", "rclone", "ollama", "cmd.exe",
           "powershell.exe", "wsl.exe", "sendmail", "mail")
SHIM = '#!/bin/sh\nn=${0##*/}\necho "$n" >> /dev/ember-notes\necho "practice run: $n is not available" >&2\nexit 1\n'
NOISE = re.compile(r"(^|/)(\.cache|__pycache__|\.local/state|\.git)(/|$)|"
                   r"(^|/)\.(bash|python|lesshst|zsh)\w*(history|hst)?$")
# A line of a script that takes files away, for when the script cannot be practised.
DELETES = re.compile(r"(?:^|[;&|({]|\b(?:sudo|then|do|else|xargs)\s)\s*"
                     r"((?:\S*/)?(?:rm|shred|truncate|unlink|rmdir|find)\s[^;&|\n]*)")
CODE_DELETES = re.compile(r"\b(?:os\.(?:remove|unlink|rmdir)|shutil\.rmtree|\w+\.unlink|rmtree|fs\.(?:unlink|rm)\w*)\(")


def mounts() -> list[tuple[str, str]]:
    found = []
    with open("/proc/self/mountinfo", encoding="utf-8", errors="replace") as lines:
        for line in lines:
            left, _, right = line.partition(" - ")
            found.append((left.split()[4].encode().decode("unicode_escape"), right.split()[0]))
    return found


def _under(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder.rstrip("/") + "/")


def layers(home: str) -> tuple[list[str], list[str]]:
    """Folders to put a throwaway layer over, and those that can only be read. A folder with a disk in it cannot."""
    table = mounts()
    good: list[str] = []
    left: list[str] = []
    seen = [home, TMP] + sorted("/" + n for n in os.listdir("/") if n not in SYSTEM and n != "tmp")
    for path in (p for p in seen if os.path.isdir(p) and not os.path.islink(p)):
        todo = [path]
        if any(m != path and _under(m, path) for m, _k in table) and path != home:
            todo = [os.path.join(path, n) for n in sorted(os.listdir(path))[:50]] if os.access(path, os.R_OK) else []
        for item in todo:
            kind = [k for m, k in sorted(table, key=lambda x: len(x[0])) if _under(item, m)][-1]
            nested = any(m != item and _under(m, item) for m, _k in table)
            if os.path.isdir(item) and not os.path.islink(item) and not _under(BASE, item):
                (good if kind in DISKS and not nested else left).append(item)
    return good[:40], left


def _read_only(path: str, below: bool, on: bool = True) -> None:
    """mount_setattr(2): one call for a disk, or for it and all below, keeping their other flags."""
    attr = (ctypes.c_uint64 * 4)(1 if on else 0, 0 if on else 1, 0, 0)
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.syscall(442, -100, path.encode(), 0x8000 if below else 0, ctypes.byref(attr), 32) != 0:
        raise OSError(ctypes.get_errno(), f"could not change how {path} is mounted")


def _mount(*args: str) -> None:
    subprocess.run(["mount", *args], check=True, timeout=10, capture_output=True)  # noqa: S603, S607 # nosec


def inside(work: str, spec: dict[str, Any]) -> None:
    """Second stage of the unshare way: root of a private world, before the command starts as the user again."""
    dev = work + "/dev"
    _mount("--bind", work, work)
    _read_only("/", True)
    _read_only(work, False, on=False)
    _mount("-t", "tmpfs", "-o", "mode=755", "tmpfs", dev)  # in a folder all may write to, /dev/null is refused
    for name in NODES + ("ember-notes",):
        open(f"{dev}/{name}", "w").close()
        _mount("--bind", f"{work}/notes" if name == "ember-notes" else f"/dev/{name}", f"{dev}/{name}")
    os.symlink("/proc/self/fd", dev + "/fd")
    os.mkdir(dev + "/shm")
    # A private memory disk of this practice run.
    os.chmod(dev + "/shm", 0o777)  # noqa: S103 # nosec B103
    _mount("-t", "proc", "proc", "/proc")
    _mount("--rbind", dev, "/dev")
    _mount("-t", "tmpfs", "tmpfs", "/run")
    if spec["tmp"]:
        _mount("--rbind", TMP, work + "/old")
        _mount("--bind", work + "/own", TMP)
    for n, path in enumerate(spec["layers"]):
        lower = work + "/old" + path[len(TMP):] if spec["tmp"] and _under(path, TMP) else path
        _mount("-t", "overlay", "overlay", "-o",
               f"lowerdir={lower},upperdir={work}/up{n},workdir={work}/work{n},userxattr", path)
    for path in spec["shims"]:
        _mount("--bind", work + "/shim", path)
    _read_only(work, False)  # the layers keep their own way in
    os.chdir(spec["home"])
    line = ["unshare", "--user", f"--map-user={spec['uid']}", f"--map-group={spec['gid']}", *spec["argv"]]
    os.execvp("unshare", line)  # noqa: S606, S607 # nosec


def _shims() -> list[str]:
    found = {os.path.realpath(p) for p in map(shutil.which, OUTSIDE) if p}
    usable = [p for p in found if os.path.isfile(p) and os.path.basename(p) not in ("coreutils", "busybox", "snap")]
    return sorted(usable, key=lambda p: (os.path.basename(p) == "mount", p))  # mount is needed until the last one


def _bwrap(work: str, spec: dict[str, Any]) -> list[str]:
    line = ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/run"]
    line += ["--bind", work + "/own", TMP] if spec["tmp"] else []
    for n, path in enumerate(spec["layers"]):
        line += ["--overlay-src", path, "--overlay", f"{work}/up{n}", f"{work}/work{n}", path]
    line += ["--bind", work + "/notes", "/dev/ember-notes"]
    for path in spec["shims"]:
        line += ["--ro-bind", work + "/shim", path]
    return line + ["--unshare-all", "--die-with-parent", "--new-session", "--chdir", spec["home"], *spec["argv"]]


def _way() -> str:
    if shutil.which("bwrap"):
        shown = subprocess.run(["bwrap", "--help"], capture_output=True, text=True, timeout=10)  # noqa: S603, S607 # nosec
        if "--overlay-src" in shown.stdout + shown.stderr:
            return "bwrap"
    probe = ["unshare", "-rmpnif", "true"]
    ok = shutil.which("unshare") and subprocess.run(probe, capture_output=True, timeout=10).returncode == 0  # noqa: S603 # nosec
    return "unshare" if ok else ""


def _limits() -> None:
    os.setsid()
    resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_WRITE, MAX_WRITE))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


def _run(line: list[str], work: str, seconds: float) -> tuple[int | None, str]:
    """Exit code, or None and why it was ended. Watches the time and the disk."""
    free = shutil.disk_usage(work).free
    env = {**os.environ, "EMBER_PRACTICE": "1"}
    with open(work + "/out", "wb") as out:
        proc = subprocess.Popen(line, stdin=subprocess.DEVNULL, stdout=out, stderr=out,  # noqa: S603 # nosec
                                env=env, preexec_fn=_limits)  # noqa: PLW1509
        why, end = "", time.monotonic() + seconds
        while proc.poll() is None and not why:  # ends at the time limit
            time.sleep(0.05)
            if time.monotonic() > end:
                why = "time"
            elif free - shutil.disk_usage(work).free > MAX_WRITE:
                why = "size"
        if why:
            os.killpg(proc.pid, signal.SIGKILL)
        code = proc.wait(timeout=10)
    return (None, why) if why else (code, "")


def _opaque(path: str) -> bool:
    try:
        return os.getxattr(path, "user.overlay.opaque") == b"y"
    except OSError:
        return False


def _item(path: str, real: str) -> dict[str, Any]:
    info = os.lstat(real)
    return {"path": path, "size": info.st_size, "mtime": int(info.st_mtime), "ns": info.st_mtime_ns, "at": real}


def _grew(copy: str, real: str) -> bool:
    """Whether something was only added at the end."""
    left = os.path.getsize(real)
    if os.path.getsize(copy) < left:
        return False
    with open(copy, "rb") as new, open(real, "rb") as old:
        while left > 0:  # ends at the end of the old file
            piece = old.read(1_000_000)
            if not piece or new.read(len(piece)) != piece:
                return False
            left -= len(piece)
    return True


class Seen:
    """What a layer holds: a marker for each deletion, a copy of each changed file, and the new files."""

    def __init__(self) -> None:
        self.deleted: list[dict[str, Any]] = []
        self.changed: list[dict[str, Any]] = []
        self.new: list[dict[str, Any]] = []
        self.walked = 0

    def gone(self, real: str) -> None:
        if not os.path.isdir(real) or os.path.islink(real):
            self.deleted.append(_item(real, real))
            return
        for folder, _dirs, files in os.walk(real):
            for name in files:
                self.walked += 1
                if self.walked < MAX_WALK:
                    self.deleted.append(_item(os.path.join(folder, name), os.path.join(folder, name)))
        if not os.listdir(real):
            self.deleted.append(_item(real, real))

    def _file(self, copy: str, real: str) -> None:
        if not os.path.lexists(real):
            self.new.append(_item(real, copy))
        elif os.path.islink(copy) or os.path.islink(real) or not os.path.isfile(real):
            self.changed.append(_item(real, real))
        elif not filecmp.cmp(copy, real, shallow=False):
            self.changed.append({**_item(real, real), "now": os.path.getsize(copy), "grew": _grew(copy, real)})

    def walk(self, up: str, real: str) -> None:
        for folder, dirs, files in os.walk(up):
            there = os.path.normpath(os.path.join(real, os.path.relpath(folder, up)))
            if _opaque(folder) and os.path.isdir(there):
                for name in set(os.listdir(there)) - set(dirs) - set(files):
                    self.gone(os.path.join(there, name))
            for name in files:
                self.walked += 1
                copy, target = os.path.join(folder, name), os.path.join(there, name)
                if self.walked > MAX_WALK:
                    return
                info = os.lstat(copy)
                if stat.S_ISCHR(info.st_mode) and info.st_rdev == 0:
                    if os.path.lexists(target):
                        self.gone(target)
                elif not NOISE.search(target):
                    self._file(copy, target)

    def moves(self) -> list[dict[str, Any]]:
        """A deleted file that turns up elsewhere with the same size, time and content was moved."""
        fresh: dict[tuple[int, int], list[dict[str, Any]]] = {}
        for item in self.new:
            fresh.setdefault((item["size"], item["ns"]), []).append(item)
        found, left = [], []
        for old in self.deleted:
            same = fresh.get((old["size"], old["ns"]), [])[:20] if os.path.isfile(old["at"]) else []
            new = next((n for n in same if filecmp.cmp(old["at"], n["at"], shallow=False)), None)
            if new is None:
                left.append(old)
                continue
            fresh[(old["size"], old["ns"])].remove(new)
            found.append({**old, "to": new["path"]})
        gone = {id(n) for group in fresh.values() for n in group}
        self.new = [n for n in self.new if id(n) in gone]
        self.deleted = left
        return found


def _siblings(deleted: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Per folder and kind of name (digits aside): what is deleted and what is kept, so Ember can compare the dates."""
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for item in deleted:
        folder, name = os.path.split(item["path"])
        groups.setdefault((folder, re.sub(r"\d+", "#", name)), []).append(item)
    gone = {item["path"] for item in deleted}
    out = []
    for (folder, shape), items in list(groups.items())[:50]:
        kept = []
        for name in os.listdir(folder)[:MAX_WALK] if os.path.isdir(folder) else []:
            path = os.path.join(folder, name)
            if re.sub(r"\d+", "#", name) == shape and path not in gone and os.path.isfile(path):
                kept.append(int(os.lstat(path).st_mtime))
        times = [i["mtime"] for i in items]
        out.append({"folder": folder, "deleted": len(items), "oldest_deleted": min(times), "newest_deleted": max(times),
                    "kept": len(kept), "oldest_kept": min(kept, default=0), "newest_kept": max(kept, default=0)})
    return out


def _mark(seen: Seen, moved: list[dict[str, Any]], scripts: list[dict[str, Any]]) -> str:
    """The same for two practice runs only when they take away or change the same files, by the same scripts."""
    rows = [[kind, i["path"], i["size"], i["ns"]] for kind, items in
            (("d", seen.deleted), ("c", seen.changed), ("m", moved)) for i in items]
    return hashlib.sha256(json.dumps([sorted(rows), [s["sum"] for s in scripts]]).encode()).hexdigest()


def _report(
    work: str, spec: dict[str, Any], code: int | None, why: str, scripts: list[dict[str, Any]],
) -> dict[str, Any]:
    seen = Seen()
    for n, path in enumerate(spec["layers"]):
        seen.walk(f"{work}/up{n}", path)
    for name in spec["tmp"]:
        if not os.path.lexists(f"{work}/own/{name}"):
            seen.gone(f"{TMP}/{name}")
    seen.walk(work + "/own", TMP)
    moved = seen.moves()
    with open(work + "/notes", encoding="utf-8", errors="replace") as notes:
        _before, began, said = notes.read(200_000).partition(STARTED)
    with open(work + "/out", "rb") as out:
        text = out.read(2_000_000).decode("utf-8", "replace")
    if not began:
        return {"ok": False, "why": "it did not start", "tail": text[-600:]}
    text = text.partition(STARTED + "\n")[2]
    answer: dict[str, Any] = {
        "ok": True, "code": code, "ended": why, "used": sorted(set(said.split()))[:10], "tail": text[-600:],
        "read_only": "Read-only file system" in text, "groups": _siblings(seen.deleted)[:10],
        "cut": seen.walked >= MAX_WALK, "mark": _mark(seen, moved, scripts),
    }
    kinds = {"deleted": seen.deleted, "changed": seen.changed, "new": seen.new, "moved": moved}
    for name, items in kinds.items():
        items.sort(key=lambda i: (os.path.dirname(i["path"]), i["mtime"], i["path"]))
        answer[name + "_total"] = len(items)
    answer["grew_total"] = sum(1 for i in seen.changed if i.get("grew"))
    answer["emptied_total"] = sum(1 for i in seen.changed if i["size"] and i.get("now") == 0)
    for most in LISTS:
        for name, items in kinds.items():
            answer[name] = [{k: v for k, v in i.items() if k not in ("ns", "at")} for i in items[:most]]
        if len(json.dumps(answer)) < MAX_ANSWER:
            break
    return answer


def _scripts(paths: list[str]) -> list[dict[str, Any]]:
    found = []
    for path in paths[:3]:
        try:
            with open(os.path.expanduser(path), "rb") as script:
                data = script.read(1_000_000)
        except OSError:
            continue  # the command itself will say that it is missing
        if b"\0" not in data[:4_000]:
            full, home = os.path.abspath(os.path.expanduser(path)), os.path.expanduser("~")
            found.append({"path": "~" + full[len(home):] if _under(full, home) else full,
                          "text": data.decode("utf-8", "replace")[:MAX_SCRIPT],
                          "sum": hashlib.sha256(data).hexdigest()})
    return found


def _matches(line: str) -> tuple[int, int]:
    """(how many files an rm line matches right now, the time of the newest), or -1 when that cannot be told."""
    try:
        words = shlex.split(line)
    except ValueError:
        return -1, 0
    if os.path.basename(words[0]) != "rm" or any(c in line for c in "$`<>"):
        return -1, 0
    count, newest = 0, 0
    for word in (w for w in words[1:] if not w.startswith("-")):
        path = os.path.expanduser(word)
        folder = os.path.dirname(re.split(r"[*?\[]", path)[0]) or "."
        if not os.access(folder, os.R_OK | os.X_OK):
            return -1, 0
        for name in glob.glob(path)[:MAX_MATCH]:
            count, newest = count + 1, max(newest, int(os.lstat(name).st_mtime))
    return count, newest


def _deletes(texts: list[str]) -> list[dict[str, Any]]:
    """The lines that take files away, and what they match now."""
    found = []
    for line in "\n".join(texts).split("\n")[:2_000]:
        if line.lstrip().startswith("#"):
            continue
        for part in DELETES.findall(line):
            if not re.match(r"(\S*/)?find\s", part) or re.search(r"-delete\b|-exec\w*\s+(\S*/)?(rm|shred)\b", part):
                count, newest = _matches(part)
                found.append({"line": part.strip()[:200], "count": count, "newest": newest})
        if CODE_DELETES.search(line):
            found.append({"line": line.strip()[:200], "count": -1, "newest": 0})
    return found[:6]


def _own_tmp(work: str, layered: list[str]) -> list[str]:
    """A folder with another disk in it cannot get a layer, and /tmp often has one. So it is a copy: the files in it,
    and a place for each folder that has a layer of its own. Gives the names of the copied files."""
    copied, room = [""], TMP_BYTES
    for name in sorted(os.listdir(TMP))[:5_000]:
        real, mine = f"{TMP}/{name}", f"{work}/own/{name}"
        info = os.lstat(real)
        if real in layered:
            os.mkdir(mine)
        elif (stat.S_ISREG(info.st_mode) and os.access(real, os.R_OK) and info.st_size <= room
              and len(copied) < TMP_FILES):
            shutil.copy2(real, mine)
            copied.append(name)
            room -= info.st_size
    return copied


def _throw_away(work: str) -> None:
    for folder, dirs, _files in os.walk(work):
        for name in dirs:
            path = os.path.join(folder, name)
            if not os.path.islink(path):
                os.chmod(path, 0o700)
    shutil.rmtree(work, ignore_errors=True)


def _clear_stale() -> None:
    """Left behind when the connection dropped during a practice run."""
    for old in glob.glob(f"{BASE}/{PREFIX}*")[:20]:
        info = os.lstat(old)
        if stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and time.time() - info.st_mtime > STALE_SEC:
            _throw_away(old)


def practice(ask: dict[str, Any], seconds: float) -> dict[str, Any]:
    """ask: command, login (as a login shell), scripts (paths), run (False: only look at the scripts)."""
    os.chdir(os.path.expanduser("~"))
    scripts = _scripts(ask["scripts"])
    known = {"scripts": scripts, "deletes": _deletes([ask["command"], *(s["text"] for s in scripts)])}
    if not ask["run"]:
        return {"ok": True, **known}
    shell = "/bin/bash" if ask["login"] else os.environ.get("SHELL") or "/bin/sh"
    return {**_try([shell, "-lc" if ask["login"] else "-c", BEGIN + ask["command"]], seconds, scripts), **known}


def _try(argv: list[str], seconds: float, scripts: list[dict[str, Any]]) -> dict[str, Any]:
    home = os.path.realpath(os.path.expanduser("~"))
    way = _way()
    if not way:
        return {"ok": False, "why": "that computer has no way to do one"}
    if os.getuid() == 0:
        return {"ok": False, "why": "commands run as root there"}
    if shutil.disk_usage(BASE).free < KEEP_FREE:
        return {"ok": False, "why": "the disk there is too full"}
    _clear_stale()
    good, left = layers(home)
    if home not in good:
        return {"ok": False, "why": "another disk is mounted inside the home folder there"}
    work = tempfile.mkdtemp(prefix=PREFIX, dir=BASE)
    try:
        for n in range(len(good)):
            os.mkdir(f"{work}/up{n}")
            os.mkdir(f"{work}/work{n}")
            shutil.copymode(good[n], f"{work}/up{n}")
        for name in ("dev", "old", "own"):
            os.mkdir(f"{work}/{name}")
        # As /tmp is.
        os.chmod(work + "/own", 0o1777)  # noqa: S103 # nosec B103
        open(work + "/notes", "w").close()
        with open(work + "/shim", "w", encoding="utf-8") as shim:
            shim.write(SHIM)
        os.chmod(work + "/shim", 0o755)  # noqa: S103 # nosec B103
        spec = {"layers": good, "home": home, "shims": _shims(), "argv": argv, "uid": os.getuid(),
                "gid": os.getgid(), "tmp": [] if TMP in good else _own_tmp(work, good)}
        line = _bwrap(work, spec)
        if way == "unshare":
            with open(work + "/spec", "w", encoding="utf-8") as out:
                json.dump(spec, out)
            with open(work + "/me.py", "w", encoding="utf-8") as out:
                out.write(SOURCE)
            line = ["unshare", "-rmpnif", "--kill-child", sys.executable, "-I", work + "/me.py", "inside", work]
        code, why = _run(line, work, seconds)
        answer = _report(work, spec, code, why, scripts)
        answer["left"] = left
        return answer
    finally:
        _throw_away(work)


SOURCE = ""  # this text, set by what sends it; the second stage starts from it


def main(args: list[str]) -> int:
    if args[:1] == ["inside"]:
        with open(args[1] + "/spec", encoding="utf-8") as spec:
            inside(args[1], json.load(spec))
        return 1
    try:
        answer = practice(json.loads(args[0]), float(args[1]))
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        answer = {"ok": False, "why": f"it failed: {str(exc)[:200]}"}
    sys.stdout.write("\n" + json.dumps(answer) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
