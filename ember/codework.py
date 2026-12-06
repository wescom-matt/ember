"""Offline code tab: plan a change, fill one step, apply it inside one git checkout.

The planner and worker only return JSON. Ember checks the path, applies the
edit or runs the command, and refuses anything outside the chosen project.
Nothing is written until the caller passes confirm=True, and risky steps
refuse to run without that. Force pushes are refused.
"""

from __future__ import annotations

import ast
import json
import logging
import os
import re
import shlex
import shutil
import subprocess  # nosec B404
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

from ember import config, patching
from ember.classifier import RISKY, classify
from ember.runner import run_local

LOG = logging.getLogger("ember.code")

MAX_STEPS = 6
MAX_FIXES = 3
MAX_REPOS = 40
MAX_WALK_DIRS = 200
MAX_SOURCE_FILES = 400
MAX_WRITE = 60_000
MAX_READ = 80_000
MAX_DIFF = 12_000
MAX_DEPTH = 8
GIT_TIMEOUT = 60

FORBIDDEN_ROOTS = frozenset({
    "/", "/etc", "/usr", "/bin", "/sbin", "/lib", "/lib64", "/boot", "/root",
    "/proc", "/sys", "/dev", "/var", "/opt", "/run", "/home",
})
SKIP_DIRS = frozenset({
    ".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build",
    ".pio", ".mypy_cache", ".ruff_cache", "coverage",
})
SOURCE_EXT = frozenset({
    ".py", ".js", ".ts", ".tsx", ".jsx", ".c", ".h", ".cpp", ".hpp", ".cc", ".ino",
    ".cs", ".md", ".txt", ".json", ".toml", ".yml", ".yaml", ".html", ".css",
    ".sh", ".rs", ".go", ".java", ".dart", ".ini", ".cfg",
})
_REPO_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,60}$")
_REMOTE = re.compile(r"^[A-Za-z][A-Za-z0-9._-]{0,39}$")
_IDENTITY_EMAIL = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9]([A-Za-z0-9.-]{0,61}[A-Za-z0-9])?$")
_BRANCH = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,79}$")
_EDIT_LINE = re.compile(r"^(\d+)[.)]\s+edit\s+(\S+)\s+[—-]\s+(.+)$", re.IGNORECASE)
_RUN_LINE = re.compile(r"^(\d+)[.)]\s+run\s+[—-]\s+(.+)$", re.IGNORECASE)

PLAN_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "steps": {"type": "array", "items": {"type": "object"}},
    },
    "required": ["summary", "steps"],
}
WORKER_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"mode": {"type": "string"}, "text": {"type": "string"}},
    "required": ["mode", "text"],
}
STEP_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "kind": {"type": "string"}, "path": {"type": "string"},
        "summary": {"type": "string"}, "command": {"type": "string"},
    },
    "required": ["kind", "summary"],
}
PLANNER_SYSTEM = (
    "You plan code changes. Return JSON only. "
    "summary is one sentence. steps has 1 to 6 items. "
    "Each step is kind edit (one relative path and a short summary, no file contents) "
    "or kind run (one command and a short summary). "
    "Never use .., absolute paths, git push, git commit, or force."
)
WORKER_SYSTEM = (
    "You fill in one code step. Return JSON only. "
    "For an edit, mode is diff (a unified diff) or replace (the full new file), "
    "and text is that diff or file. Change only what the step asks. "
    "For a command, mode is command and text is one command. Do not explain."
)
CompleteFn = Callable[[str, list[dict[str, str]], dict[str, Any], int], str]


class CodeError(ValueError):
    """A code-tab failure whose message is safe to show."""

    status = 400


class NeedConfirm(CodeError):
    status = 409


class CodeDenied(CodeError):
    status = 403


def check_repos_root(raw: str) -> Path:
    text = (raw or "").strip()
    if not text or len(text) > 300:
        raise CodeError("set the folder of projects first")
    path = Path(text).expanduser()
    if not path.is_absolute():
        raise CodeError("the folder of projects must be a full path")
    resolved = path.resolve()
    if resolved.as_posix() in FORBIDDEN_ROOTS:
        raise CodeError("that folder is not allowed")
    if not resolved.is_dir():
        raise CodeError("that folder does not exist")
    return resolved


def check_remote(name: str) -> str:
    text = (name or "").strip()
    if not _REMOTE.fullmatch(text):
        raise CodeError("the git remote name is not allowed")
    return text


def check_branch(name: str) -> str:
    text = (name or "").strip()
    parts = text.split("/")
    if not _BRANCH.fullmatch(text) or ".." in parts or text.endswith("/") or text.endswith(".lock"):
        raise CodeError("that branch name is not allowed")
    return text


def repo_path(root: Path, name: str) -> Path:
    if not _REPO_NAME.fullmatch(name or ""):
        raise CodeError("pick a project from the list")
    child = root / name
    if not child.is_dir() or not ((child / ".git").is_dir() or (child / ".git").is_file()):
        raise CodeError("that project is not in the folder")
    resolved = child.resolve()
    if resolved.as_posix() in FORBIDDEN_ROOTS:
        raise CodeError("that project is not allowed")
    return resolved


def inside_repo(repo: Path, rel: str) -> Path:
    """Resolved path of rel, or CodeError if it leaves the project."""
    text = (rel or "").strip()
    if not text or text.startswith(("/", "\\", "-")) or "\\" in text or "\x00" in text:
        raise CodeError("that path is outside the project")
    parts = text.split("/")
    if len(parts) > 12 or any(part in ("", ".", "..") for part in parts):
        raise CodeError("that path is outside the project")
    root = repo.resolve()
    candidate = root.joinpath(*parts).resolve()
    if candidate != root and root not in candidate.parents:
        raise CodeError("that path is outside the project")
    return candidate


def _words(text: str) -> list[str]:
    words: list[str] = []
    token: list[str] = []
    for ch in text.lower()[:2000]:
        if ch.isalnum() or ch == "_":
            token.append(ch)
            continue
        if len(token) >= 3 and len(words) < 24:
            words.append("".join(token))
        token = []
    if len(token) >= 3 and len(words) < 24:
        words.append("".join(token))
    return words


def _list_sources(repo: Path) -> list[str]:
    root = repo.resolve()
    found: list[str] = []
    seen_dirs = 0
    for dirpath, dirnames, filenames in os.walk(root):
        seen_dirs += 1
        if seen_dirs > MAX_WALK_DIRS or len(found) >= MAX_SOURCE_FILES:
            break
        here = Path(dirpath).resolve()
        if here != root and root not in here.parents:
            dirnames[:] = []
            continue
        rel_dir = here.relative_to(root)
        if len(rel_dir.parts) > 6:
            dirnames[:] = []
            continue
        dirnames[:] = [d for d in sorted(dirnames) if d not in SKIP_DIRS and not d.startswith(".")][:30]
        _collect_names(root, rel_dir, filenames, found)
    return found


def _collect_names(root: Path, rel_dir: Path, filenames: list[str], found: list[str]) -> None:
    for name in sorted(filenames)[:60]:
        if len(found) >= MAX_SOURCE_FILES:
            return
        if "/" in name or name.startswith(".") or Path(name).suffix.lower() not in SOURCE_EXT:
            continue
        rel = (rel_dir / name).as_posix()
        if rel.startswith("../"):
            continue
        found.append(rel)


def read_excerpt(repo: Path, rel: str, limit: int) -> str:
    path = inside_repo(repo, rel)
    if not path.is_file() or path.stat().st_size > 200_000:
        return ""
    data = path.read_bytes()[: limit + 1]
    if b"\x00" in data:
        return ""
    return data[:limit].decode("utf-8", "replace")


def pick_files(repo: Path, request: str) -> tuple[list[str], list[dict[str, str]]]:
    """Up to 20 names and 3 short excerpts. Bounded so a 4k model can read them."""
    words = _words(request)
    names = _list_sources(repo)

    def score(rel: str) -> int:
        low = rel.lower()
        return sum(3 for word in words if word in low)

    ranked = sorted(names, key=lambda rel: (-score(rel), rel))[:20]
    excerpts: list[dict[str, str]] = []
    total = 0
    for rel in ranked:
        if len(excerpts) >= 3 or total >= 4500:
            break
        if score(rel) == 0 and excerpts:
            break
        text = read_excerpt(repo, rel, 1200)
        excerpts.append({"path": rel, "excerpt": text})
        total += len(text)
    if not excerpts:
        for rel in ranked[:3]:
            excerpts.append({"path": rel, "excerpt": read_excerpt(repo, rel, 800)})
    return ranked, excerpts


def loads_object(text: str) -> dict[str, Any]:
    raw = (text or "").strip()
    if not raw or len(raw) > 80_000:
        raise CodeError("the model reply was empty or too long")
    if raw.startswith("```"):
        lines = raw.splitlines()[:400]
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        raw = "\n".join(lines).strip()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        start, end = raw.find("{"), raw.rfind("}")
        if start < 0 or end <= start:
            raise
        data = json.loads(raw[start : end + 1])
    if not isinstance(data, dict):
        raise CodeError("the model did not return a JSON object")
    return data


def _blank_step(n: int, kind: str, summary: str, path: str, command: str) -> dict[str, Any]:
    return {
        "n": n, "kind": kind, "path": path, "summary": summary[:300], "command": command,
        "status": "pending", "mode": "", "text": "", "new_text": "", "diff": "",
        "risk": "", "reasons": [], "output": "", "error": "", "fix": False,
    }


def _one_step(raw: Any, n: int) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise CodeError("a step was not readable")
    kind = str(raw.get("kind") or "").strip().lower()
    summary = " ".join(str(raw.get("summary") or "").split())
    path = str(raw.get("path") or "").strip()[:240]
    command = str(raw.get("command") or "").strip()[: config.MAX_COMMAND_CHARS]
    if kind not in ("edit", "run") or len(summary) < 3:
        raise CodeError("each step needs a kind and a short description")
    if kind == "edit" and (not path or len(path) > 240):
        raise CodeError("an edit step needs a file")
    if kind == "run" and not command:
        summary = summary or "Run a command"
    return _blank_step(n, kind, summary, path if kind == "edit" else "", command if kind == "run" else "")


def parse_plan(data: dict[str, Any]) -> dict[str, Any]:
    summary = " ".join(str(data.get("summary") or "").split())
    steps = data.get("steps")
    if not summary or len(summary) > 400:
        raise CodeError("the plan needs a short summary")
    if not isinstance(steps, list) or not steps or len(steps) > MAX_STEPS:
        raise CodeError("the plan needs 1 to 6 steps")
    clean = [_one_step(raw, i + 1) for i, raw in enumerate(steps)]
    return {"summary": summary, "steps": clean}


def check_plan(repo: Path, plan: dict[str, Any]) -> None:
    for step in plan["steps"][:MAX_STEPS]:
        if step["kind"] == "edit":
            inside_repo(repo, str(step["path"]))
        if step["command"]:
            guard_command(str(step["command"]))


def _edited_line(line: str, n: int) -> dict[str, Any]:
    edit = _EDIT_LINE.match(line)
    if edit:
        path, summary = edit.group(2).strip(), " ".join(edit.group(3).split())
        if len(summary) < 3:
            raise CodeError("each step needs a short description")
        return _blank_step(n, "edit", summary, path, "")
    run = _RUN_LINE.match(line)
    if not run:
        raise CodeError("use lines like: 1. edit src/main.py — what to change")
    command = run.group(2).strip()[: config.MAX_COMMAND_CHARS]
    guard_command(command)
    return _blank_step(n, "run", command[:300], "", command)


def parse_edited_plan(text: str) -> list[dict[str, Any]]:
    if len(text or "") > 4000:
        raise CodeError("that plan is too long")
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()][: MAX_STEPS + 1]
    if len(lines) > MAX_STEPS:
        raise CodeError("use at most 6 steps")
    steps = [_edited_line(line, i + 1) for i, line in enumerate(lines)]
    if not steps:
        raise CodeError("use lines like: 1. edit src/main.py — what to change")
    return steps


def format_plan(steps: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for step in steps[:MAX_STEPS]:
        if step.get("kind") == "edit":
            lines.append(f"{step['n']}. edit {step['path']} — {step['summary']}")
        else:
            lines.append(f"{step['n']}. run — {step.get('command') or step.get('summary')}")
    return "\n".join(lines)


def ask_json(
    complete: CompleteFn, model: str, messages: list[dict[str, str]], schema: dict[str, Any],
    check: Callable[[dict[str, Any]], dict[str, Any]], max_tokens: int, give_up: str,
) -> dict[str, Any]:
    """Call the model, check the JSON, and try once more. Then stop and ask."""
    last = "empty reply"
    prompt = messages
    for _attempt in range(2):
        try:
            text = complete(model, prompt, schema, max_tokens)
            if not isinstance(text, str):
                raise CodeError("the model reply was empty")
            return check(loads_object(text))
        except (json.JSONDecodeError, CodeError, RuntimeError, TypeError, ValueError) as exc:
            last = (str(exc) or "bad reply")[:240]
            LOG.info("code model reply rejected: %s", last)
            prompt = [*messages, {"role": "user", "content": "Rejected: " + last + ". Return JSON only."}]
    raise CodeError(give_up + " (" + last + ")")


def plan_messages(request: str, names: list[str], excerpts: list[dict[str, str]]) -> list[dict[str, str]]:
    lines = ["Files:", *names[:20], "", "Excerpts:"]
    for item in excerpts[:3]:
        lines.append("--- " + item["path"])
        lines.append(item["excerpt"][:1200])
    lines.extend(["", "Change requested:", request[:4000]])
    return [{"role": "system", "content": PLANNER_SYSTEM}, {"role": "user", "content": "\n".join(lines)[:7000]}]


def make_plan(complete: CompleteFn, model: str, repo: Path, request: str) -> dict[str, Any]:
    names, excerpts = pick_files(repo, request)

    def check(data: dict[str, Any]) -> dict[str, Any]:
        plan = parse_plan(data)
        check_plan(repo, plan)
        return plan

    messages = plan_messages(request, names, excerpts)
    give_up = "I couldn't make a plan from that. Try a smaller change, or write the plan yourself."
    return ask_json(complete, model, messages, PLAN_SCHEMA, check, 700, give_up)


def _worker_body(step: dict[str, Any], file_text: str | None) -> str:
    if step["kind"] == "edit":
        body = f"Step: edit {step['path']}\nWhat to do: {step['summary']}\n"
        if file_text is None:
            return body + "The file does not exist. Use mode replace and the full new file.\n"
        note = "\n(file truncated; prefer mode diff)\n" if len(file_text) > 6000 else ""
        return body + "Current file:\n" + file_text[:6000] + note
    body = f"Step: run a command\nWhat to do: {step['summary']}\n"
    if step.get("command"):
        body += "Suggested command: " + str(step["command"]) + "\n"
    return body + "Use mode command and put one command in text.\n"


def parse_worker(data: dict[str, Any], kind: str) -> dict[str, str]:
    mode = str(data.get("mode") or "").strip().lower()
    text = data.get("text")
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_WRITE:
        raise CodeError("the step came back empty or too long")
    if "\x00" in text:
        raise CodeError("the step contained a binary file")
    if kind == "edit" and mode not in ("diff", "replace"):
        raise CodeError("an edit must be a diff or the whole file")
    if kind == "run":
        if mode not in ("command", "run"):
            raise CodeError("a command step came back in the wrong shape")
        command = text.strip()
        if len(command) > config.MAX_COMMAND_CHARS:
            raise CodeError("that command is too long")
        return {"mode": "command", "text": command}
    return {"mode": mode, "text": text}


def fill_step(complete: CompleteFn, model: str, step: dict[str, Any], file_text: str | None) -> dict[str, Any]:
    """Worker fills edit text. A run step that already has a command is kept."""
    out = dict(step)
    if step["kind"] == "run" and step.get("command"):
        guard_command(str(step["command"]))
        out["mode"] = "command"
        out["text"] = str(step["command"])
        return out
    messages = [
        {"role": "system", "content": WORKER_SYSTEM},
        {"role": "user", "content": _worker_body(step, file_text)[:8000]},
    ]

    def check(data: dict[str, Any]) -> dict[str, str]:
        filled = parse_worker(data, str(step["kind"]))
        if step["kind"] == "run":
            guard_command(filled["text"])
        return filled

    filled = ask_json(
        complete, model, messages, WORKER_SCHEMA, check, 1800,
        "I couldn't fill in this step. Change the plan or try again.",
    )
    out["mode"] = filled["mode"]
    out["text"] = filled["text"]
    if step["kind"] == "run":
        out["command"] = filled["text"]
    return out


def guard_command(command: str) -> None:
    text = (command or "").strip()
    if not text or len(text) > config.MAX_COMMAND_CHARS:
        raise CodeError("that command is empty or too long")
    if any(mark in text for mark in ("$(", "`", "<(", ">(")):
        raise CodeError("that command is not allowed")
    try:
        parts = shlex.split(text)
    except ValueError as exc:
        raise CodeError("could not read that command") from exc
    if not parts or len(parts) > 40:
        raise CodeError("that command is not allowed")
    _guard_git(parts)


def _guard_git(parts: list[str]) -> None:
    base = parts[0].rsplit("/", 1)[-1]
    if base != "git":
        return
    if any(token in ("-C", "--git-dir", "--work-tree") for token in parts):
        raise CodeError("that git command is not allowed here")
    sub = ""
    for token in parts[1:6]:
        if not token.startswith("-"):
            sub = token
            break
    allowed = {"status", "diff", "log", "show", "rev-parse"}
    if sub not in allowed:
        raise CodeError("that git command is not allowed here. Use Commit and send to Jenkins to send your work.")
    if any(token in ("--force", "--force-with-lease", "-f") for token in parts):
        raise CodeError("force push is not allowed")


def _read_old(repo: Path, rel: str) -> tuple[Path, str]:
    path = inside_repo(repo, rel)
    if path.exists() and not path.is_file():
        raise CodeError("that path is not a file")
    if not path.is_file():
        return path, ""
    raw = path.read_bytes()[: MAX_READ + 1]
    if b"\x00" in raw[:4096]:
        raise CodeError("that file looks binary")
    if len(raw) > MAX_READ:
        raise CodeError("that file is too big to change this way")
    return path, raw.decode("utf-8", "replace")


def build_edit(repo: Path, rel: str, mode: str, text: str) -> tuple[str, str]:
    path, old = _read_old(repo, rel)
    if mode == "diff":
        if not path.is_file():
            raise CodeError("that file does not exist yet. The step should write the whole file.")
        try:
            new = patching.apply(rel, old, text)
        except patching.PatchError as exc:
            raise CodeError(str(exc)) from exc
    elif mode == "replace":
        try:
            patching.validate(rel, old, text)
        except patching.PatchError as exc:
            raise CodeError(str(exc)) from exc
        new = text
    else:
        raise CodeError("an edit must be a diff or the whole file")
    return new, patching.diff(rel, old, new)


def file_for_worker(repo: Path, step: dict[str, Any]) -> str | None:
    if step.get("kind") != "edit":
        return None
    path, old = _read_old(repo, str(step["path"]))
    if not path.is_file():
        return None
    return old


def preview(repo: Path, step: dict[str, Any]) -> dict[str, Any]:
    out = dict(step)
    if step["kind"] == "edit":
        new, diff = build_edit(repo, str(step["path"]), str(step["mode"]), str(step["text"]))
        out["new_text"] = new
        out["diff"] = diff[:MAX_DIFF]
        out["risk"] = RISKY
        out["reasons"] = ["This changes a file. Look at the diff, then apply it."]
    else:
        command = str(step.get("text") or step.get("command") or "")
        guarded = _command_risk(repo, command)
        out["command"] = command
        out["risk"] = guarded[0]
        out["reasons"] = guarded[1]
        out["diff"] = ""
    out["status"] = "proposed"
    out["error"] = ""
    return out


def _command_risk(repo: Path, command: str) -> tuple[str, list[str]]:
    guard_command(command)
    risk = classify(command, "linux", repo.resolve().as_posix())
    if any("outside" in reason for reason in risk.reasons):
        raise CodeError("that command would change files outside the project")
    return risk.level, risk.reasons[:6]


def _atomic_write(path: Path, text: str) -> None:
    fd, tmp = tempfile.mkstemp(prefix=".ember-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except OSError as exc:
        try:
            os.unlink(tmp)
        except OSError:
            LOG.warning("could not remove temp file after a failed write")
        raise CodeError("could not write that file") from exc


def write_file(repo: Path, rel: str, text: str) -> None:
    path = inside_repo(repo, rel)
    if not isinstance(text, str) or len(text) > MAX_WRITE or "\x00" in text:
        raise CodeError("refusing to write that file")
    parent = path.parent
    root = repo.resolve()
    if parent.resolve() != root and root not in parent.resolve().parents:
        raise CodeError("that path is outside the project")
    try:
        parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise CodeError("could not write that file") from exc
    old = path.read_text(encoding="utf-8") if path.is_file() else ""
    if rel.lower().endswith(".py"):
        try:
            ast.parse(text)
        except SyntaxError as exc:
            raise CodeError(f"Python syntax error after edit, line {exc.lineno}") from exc
    if old:
        bak_rel = str(path.relative_to(root)) + ".bak-ember"
        _atomic_write(inside_repo(repo, bak_rel), old)
    _atomic_write(path, text)


def apply_prepared(repo: Path, step: dict[str, Any], *, confirm: bool, exec_on: bool) -> dict[str, Any]:
    """Apply one prepared step. Risky steps do nothing unless confirm is true."""
    if step.get("status") != "proposed":
        raise CodeError("this step is not ready to apply")
    if not exec_on:
        raise CodeDenied("Command running is turned off.")
    if not confirm:
        if step.get("risk") == RISKY:
            raise NeedConfirm("This needs your OK before it runs.")
        raise NeedConfirm("Click the button to run this step.")
    out = dict(step)
    if step["kind"] == "edit":
        write_file(repo, str(step["path"]), str(step.get("new_text") or ""))
        out["status"] = "applied"
        out["output"] = "Applied."
        out["error"] = ""
        return out
    return _apply_command(repo, out)


def _apply_command(repo: Path, step: dict[str, Any]) -> dict[str, Any]:
    command = str(step.get("command") or "")
    _command_risk(repo, command)
    result = run_local(command, config.COMMAND_TIMEOUT_SEC, cwd=repo.resolve().as_posix())
    output = result.output or ""
    if result.error:
        output = (output + "\n" + result.error).strip()
    step["output"] = output[:8000]
    if result.exit_code == 0:
        step["status"] = "applied"
        step["error"] = ""
    else:
        code = "timed out" if result.exit_code is None else f"exited with code {result.exit_code}"
        step["status"] = "failed"
        step["error"] = (result.error or f"the command {code}")[:400]
    return step


def _git_bin() -> str:
    found = shutil.which("git")
    if not found or not found.startswith("/"):
        raise CodeError("git is not available on this computer")
    return found


def _git_env() -> dict[str, str]:
    home = str(Path.home())
    return {
        "HOME": home,
        "PATH": f"{home}/.local/bin:/usr/local/bin:/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "GIT_TERMINAL_PROMPT": "0",
    }


def git_run(
    repo: Path, args: list[str], timeout: int = GIT_TIMEOUT, *, identity: tuple[str, str] | None = None,
) -> tuple[int, str]:
    """One allowlisted git command, as an argument list, inside this project."""
    _check_git_args(args)
    cmd, env = _git_cmd(repo.resolve(), args, identity)
    try:
        proc = subprocess.run(  # noqa: S603 # nosec B603
            cmd,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            timeout=timeout, check=False, env=env,
        )
    except subprocess.TimeoutExpired as exc:
        raise CodeError("git took too long") from exc
    except OSError as exc:
        raise CodeError("git is not available on this computer") from exc
    return proc.returncode, proc.stdout.decode("utf-8", "replace")[:8000]


def _git_cmd(
    folder: Path, args: list[str], identity: tuple[str, str] | None,
) -> tuple[list[str], dict[str, str]]:
    """Build one git command. A commit identity is per command, never saved config."""
    cmd = [_git_bin(), "-C", str(folder)]
    env = _git_env()
    if identity is not None and args[0] == "commit":
        name, email = _checked_identity(identity)
        cmd.extend(["-c", f"user.name={name}", "-c", f"user.email={email}"])
        env["GIT_AUTHOR_NAME"] = name
        env["GIT_AUTHOR_EMAIL"] = email
        env["GIT_COMMITTER_NAME"] = name
        env["GIT_COMMITTER_EMAIL"] = email
    cmd.extend(args)
    return cmd, env


def _checked_identity(identity: tuple[str, str]) -> tuple[str, str]:
    name, email = identity
    bad = "Set a name and email under Account before saving."
    if not isinstance(name, str) or not isinstance(email, str):
        raise CodeError(bad)
    name = " ".join(name.split())
    email = email.strip()
    if not name or len(name) > 80 or any(ord(ch) < 32 or ord(ch) == 127 for ch in name):
        raise CodeError(bad)
    if len(email) > 120 or _IDENTITY_EMAIL.fullmatch(email) is None:
        raise CodeError(bad)
    return name, email


def _check_git_args(args: list[str]) -> None:
    if not args or len(args) > 8 or any(len(a) > 300 or "\x00" in a or not isinstance(a, str) for a in args):
        raise CodeError("that git command is not allowed")
    name = args[0]
    if name == "status" and args != ["status", "--porcelain", "-z"]:
        raise CodeError("that git command is not allowed")
    if name == "rev-parse" and args != ["rev-parse", "--abbrev-ref", "HEAD"]:
        raise CodeError("that git command is not allowed")
    if name == "for-each-ref" and args != ["for-each-ref", "--format=%(refname:short)", "refs/heads"]:
        raise CodeError("that git command is not allowed")
    if name == "remote":
        if len(args) != 3 or args[1] != "get-url":
            raise CodeError("that git command is not allowed")
        check_remote(args[2])
    if name == "add" and (len(args) != 3 or args[1] != "--"):
        raise CodeError("that git command is not allowed")
    if name == "commit" and (len(args) != 3 or args[1] != "-m"):
        raise CodeError("that git command is not allowed")
    if name == "checkout" and (len(args) != 2 or args[1].startswith("-")):
        raise CodeError("that git command is not allowed")
    if name == "push":
        _check_push_args(args)
    if name not in {"status", "rev-parse", "for-each-ref", "remote", "add", "commit", "checkout", "push"}:
        raise CodeError("that git command is not allowed")


def _check_push_args(args: list[str]) -> None:
    if len(args) != 3 or any(flag in args for flag in ("-f", "--force", "--force-with-lease", "--mirror", "--all")):
        raise CodeError("force push is not allowed")
    check_remote(args[1])
    if args[2].count(":") != 1 or args[2].startswith("+"):
        raise CodeError("that git command is not allowed")
    left, right = args[2].split(":", 1)
    if left != right:
        raise CodeError("that git command is not allowed")
    check_branch(left)


def current_branch(repo: Path) -> str:
    code, out = git_run(repo, ["rev-parse", "--abbrev-ref", "HEAD"])
    name = out.strip()
    if code != 0 or not name or name == "HEAD":
        raise CodeError("this project is not on a branch")
    return check_branch(name)


def local_branches(repo: Path) -> list[str]:
    code, out = git_run(repo, ["for-each-ref", "--format=%(refname:short)", "refs/heads"])
    if code != 0:
        raise CodeError("could not list branches")
    names: list[str] = []
    for line in out.splitlines()[:40]:
        try:
            names.append(check_branch(line.strip()))
        except CodeError:
            continue
    return names


def list_repos(root: Path, remote_name: str = "origin") -> list[dict[str, str]]:
    remote = ""
    try:
        remote = check_remote(remote_name)
    except CodeError:
        remote = ""
    out: list[dict[str, str]] = []
    try:
        children = sorted(root.iterdir(), key=lambda item: item.name)[:80]
    except OSError as exc:
        raise CodeError("could not read the folder of projects") from exc
    for child in children:
        if len(out) >= MAX_REPOS or not _REPO_NAME.fullmatch(child.name) or not child.is_dir():
            continue
        if not ((child / ".git").is_dir() or (child / ".git").is_file()):
            continue
        out.append(_repo_row(child, remote))
    return out


def _repo_row(child: Path, remote: str) -> dict[str, str]:
    branch = ""
    try:
        branch = current_branch(child.resolve())
    except CodeError:
        branch = ""
    url = _remote_url(child.resolve(), remote) if remote else ""
    return {"name": child.name, "branch": branch, "remote": url}


def _remote_url(repo: Path, remote: str) -> str:
    code, out = git_run(repo, ["remote", "get-url", remote])
    if code != 0:
        return ""
    return _public_remote(out)


def _public_remote(raw: str) -> str:
    """Show a remote without a password or token that might be embedded in it."""
    text = (raw or "").strip()
    line = text.splitlines()[0] if text else ""
    if not line or len(line) > 300 or any(ord(ch) < 32 for ch in line):
        return ""
    if "://" in line and "@" in line.split("://", 1)[1]:
        scheme, rest = line.split("://", 1)
        line = f"{scheme}://{rest.split('@', 1)[1]}"
    return line[:200]


def changed_paths(repo: Path) -> list[str]:
    code, out = git_run(repo, ["status", "--porcelain", "-z"])
    if code != 0:
        raise CodeError("could not read what changed")
    return _porcelain_paths(out)


def _porcelain_paths(out: str) -> list[str]:
    parts = out.split("\0")
    paths: list[str] = []
    index = 0
    while index < len(parts) and len(paths) < 100:
        rec = parts[index]
        index += 1
        if len(rec) < 4:
            continue
        status, path = rec[:2], rec[3:]
        if "R" in status or "C" in status:
            if index >= len(parts):
                break
            path = parts[index]
            index += 1
        if path and not path.endswith(".bak-ember") and ".." not in path.split("/"):
            paths.append(path)
    return paths


def ensure_branch(repo: Path, branch: str) -> str:
    current = current_branch(repo)
    chosen = check_branch(branch) if branch else current
    if chosen == current:
        return current
    if changed_paths(repo):
        raise CodeError("this project has unsaved changes, so I won't switch branches")
    if chosen not in local_branches(repo):
        raise CodeError("that branch is not on this computer")
    code, _out = git_run(repo, ["checkout", chosen])
    if code != 0:
        raise CodeError("could not switch to that branch")
    return chosen


def clean_message(text: str, fallback: str) -> str:
    raw = (text or fallback or "Update from Ember").replace("\n", " ").replace("\r", " ")
    raw = "".join(ch for ch in raw if ch.isprintable() or ch == " ")
    raw = " ".join(raw.split())[:200]
    if len(raw) < 3:
        raise CodeError("the message is too short")
    return raw


def _stage_and_commit(repo: Path, message: str, identity: tuple[str, str]) -> bool:
    paths: list[str] = []
    for rel in changed_paths(repo):
        if rel.endswith(".bak-ember"):
            continue
        inside_repo(repo, rel)
        paths.append(rel)
    if not paths:
        return False
    for rel in paths:
        code, _out = git_run(repo, ["add", "--", rel])
        if code != 0:
            raise CodeError("could not stage the changes")
    code, out = git_run(repo, ["commit", "-m", message], identity=identity)
    if code != 0:
        raise CodeError("could not save the changes: " + " ".join(out.split())[:200])
    return True


def commit_and_push(repo: Path, remote: str, branch: str, message: str, identity: tuple[str, str]) -> str:
    """Commit inside this project and push that one branch. Never a force push.

    The name and email are passed only on this commit command. Nothing is written
    to global or per-repo git config.
    """
    remote_name = check_remote(remote)
    branch_name = check_branch(branch)
    _checked_identity(identity)
    if current_branch(repo) != branch_name:
        raise CodeError("the project is not on the chosen branch, so nothing was sent")
    staged = _stage_and_commit(repo, message, identity)
    ref = f"{branch_name}:{branch_name}"
    code, out = git_run(repo, ["push", remote_name, ref])
    if code != 0:
        raise CodeError("saved here, but sending to Jenkins failed: " + " ".join(out.split())[:200])
    if not staged and "everything up-to-date" in out.lower():
        return "Nothing new to send. Jenkins already has this branch."
    return f"Saved and sent to Jenkins on {remote_name} ({branch_name})."


def make_fix(
    complete: CompleteFn, model: str, repo: Path, request: str, step: dict[str, Any], error: str,
) -> dict[str, Any]:
    excerpt = ""
    if step.get("kind") == "edit" and step.get("path"):
        try:
            excerpt = read_excerpt(repo, str(step["path"]), 1500)
        except CodeError:
            excerpt = ""
    user = (
        f"The task: {request[:1000]}\nThis step failed: {step.get('summary', '')}\n"
        f"Error: {error[:800]}\n{('File excerpt:\n' + excerpt) if excerpt else ''}\n"
        "Propose ONE next step as JSON with kind, summary, and path or command."
    )
    messages = [{"role": "system", "content": PLANNER_SYSTEM}, {"role": "user", "content": user[:4000]}]

    def check(data: dict[str, Any]) -> dict[str, Any]:
        plan = parse_plan({"summary": "Fix the failed step", "steps": [data]})
        check_plan(repo, plan)
        fixed = cast(dict[str, Any], plan["steps"][0])
        fixed["fix"] = True
        fixed["summary"] = ("Fix: " + str(fixed["summary"]))[:300]
        return fixed

    return ask_json(
        complete, model, messages, STEP_SCHEMA, check, 500,
        "I couldn't suggest a fix. Change the plan or stop.",
    )


def view_step(step: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(step, dict):
        return None
    keys = ("n", "kind", "path", "summary", "command", "status", "risk", "reasons", "diff", "output", "error", "fix")
    out: dict[str, Any] = {}
    for key in keys:
        if key in step:
            out[key] = step[key]
    if isinstance(out.get("diff"), str):
        out["diff"] = out["diff"][:MAX_DIFF]
    if isinstance(out.get("output"), str):
        out["output"] = out["output"][:4000]
    if isinstance(out.get("command"), str):
        out["command"] = out["command"][: config.MAX_COMMAND_CHARS]
    return out


def fix_count(steps: list[dict[str, Any]]) -> int:
    return sum(1 for step in steps if step.get("fix"))
