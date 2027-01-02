"""Tool-calling turn: run_command / write_file on the chat's target, the radio
host or the build host, and printer controls when a printer is set up.

Bounded: at most MAX_TOOL_STEPS commands per turn, one command per step, a
timeout and output cap per command. A risky command pauses the turn: the
in-flight model context is stored on the pending action, and the turn resumes
when the user clicks Run or Cancel. Credentials never enter the model context.
"""

from __future__ import annotations

import difflib
import json
import logging
import re
import tempfile
import time
from collections.abc import Generator, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ember import (
    bands,
    budget,
    build_errors,
    calc,
    childdoses,
    code_index,
    config,
    credmem,
    devchat,
    device,
    fieldcare,
    figures,
    followup,
    hostpick,
    justanswer,
    netfacts,
    notes,
    notfound,
    offers,
    ollama,
    patching,
    ports,
    practice,
    printer,
    repeats,
    safety,
    shelf,
    survival,
    targets,
    taskstate,
    toolparse,
    tools,
    typed,
    winside,
)
from ember.budget import fit, plan
from ember.chat import _event
from ember.classifier import RISKY, SAFE, Risk, classify
from ember.context import with_reference, without_reference
from ember.db import connect, now
from ember.exec_cmd import run_on_target, run_plain
from ember.followup import wants_output
from ember.gate import Cancelled, check_cancel
from ember.httpjson import SilentError
from ember.images import attach_latest_user, attach_to_history, strip_ids
from ember.ollama import stream_chat
from ember.runner import (
    RunResult,
    TargetSpec,
    cap,
    check_remote_path,
    fetch_file,
    push_file,
    redact,
)
from ember.vault import Vault, VaultError

LOG = logging.getLogger("ember.agent")


@dataclass
class AgentCtx:
    db_path: Path
    ollama_url: str
    vault: Vault
    user_id: int
    conversation_id: int
    after_message_id: int
    model: str
    think: bool
    target_id: int
    messages: list[dict[str, Any]] = field(default_factory=list)
    text: str = ""
    thinking: str = ""
    sources: list[dict[str, Any]] = field(default_factory=list)
    step: int = 0
    hosts: dict[str, int] = field(default_factory=dict)  # role -> target id (radio, build, printer)
    project: str = ""
    data_dir: str = ""
    vision: bool = False
    # small-step mode: the task, its steps, where we are and a one-line result per finished step
    task: str = ""
    steps: list[str] = field(default_factory=list)
    step_idx: int = 0
    step_results: list[str] = field(default_factory=list)
    base_system: str = ""
    live: str = ""  # task notes for this turn; they go with the newest message
    step_text_at: int = 0
    bad_tools: int = 0
    host_pin: str = "auto"
    question: str = ""
    commands_on: bool = False
    offer_tools: bool = True
    degenerate_retried: bool = False
    survival: bool = False
    lead: str = ""  # the checked card this reply starts with
    card_seen: str = ""  # or the one it goes on from
    machines: str = ""  # their names, for the tool descriptions
    first_call: dict[str, Any] | None = None  # what the user already asked for in so many words
    typed_run: bool = False
    offer_run: int = 0  # how many offers to run something were turned into the run itself this turn
    can_run_told: bool = False  # the model was told once that it really can run commands
    looped: bool = False
    ran: dict[str, str] = field(default_factory=dict)  # what each command printed, so it is not run twice
    repeated: int = 0  # how many times the model asked for a command that had already run
    last_step: str = ""  # the previous step's own words, to catch a step that says them again
    no_result: str = ""  # the computer where the newest command could not start, so this turn has nothing new from it
    scanned: list[str] = field(default_factory=list)  # the commands that did run this turn


MAX_FILE_CHARS = 64_000
MAX_FOUND_CHARS = 600  # what Ember found out about one command, kept with it for the turns after this one
STUCK = "The model got stuck preparing an action, so Ember is asking it for a written answer instead."
AFTER_COMMAND = (
    "[The user can already see this output, so do not repeat it whole. If the task needs another step, take it. "
    "Otherwise answer in one to three plain sentences that give the figures they asked about — sizes, "
    "percentages, addresses, versions — each with the name it belongs to.]"
)
# Asked for a ping sweep's results, a 4B wrote "14 hosts, including starlink.internal and several others", because
# the line above asks for three sentences. When the output is what was asked for, it goes in the answer in full.
WANTED_OUTPUT = (
    "[Give the user what they asked for, in full, from the output above: every line that answers the question, one "
    "per line, each name with its address or number. No preamble, no summary in place of the list.]"
)
# nmap was not found on Los Gatos, and the line above still asked for the full list: a 4B gave the fourteen hosts
# from the scan on Mint as if they were the new result.
DID_NOT_RUN = (
    "[This command did not run, so there is no new result. Do not give results from an earlier command or from "
    "another computer as if they came from this one. Say plainly that it did not work, and why.]"
)
COULD_NOT_START = (126, 127)  # what a shell answers when there is no such program, or it may not be run
CANCELLED = "The user cancelled this. Do not retry it; explain or suggest an alternative."
MEMORY_DISKS = ("tmpfs", "devtmpfs", "efivarfs", "udev", "overlay", "shm", "none ")
MAX_PLAN_STEPS = 6
TOOL_NAMES = ("run_command", "write_file", "edit_file", "update_notes", "printer")
PLAN_TOKENS = 200
STEP_RESULT_CHARS = 200
PLAN_PROMPT = (
    "Break the user's task into at most 6 tiny steps. Each step needs one or two commands or one small file edit "
    "(read a file, edit one function, build, fix the first error, flash). Reply with a numbered list only."
)
STATE_KEYS = (
    "project", "data_dir", "task", "steps", "step_idx", "step_results", "base_system", "live", "step_text_at",
    "question", "commands_on", "offer_tools", "degenerate_retried", "vision", "machines", "typed_run",
    "offer_run", "can_run_told", "ran", "repeated", "no_result", "scanned",
)
MAX_DIFF_CHARS = 12_000


def tool_prompt(spec: TargetSpec | None, names: dict[str, str], sheet: str = "") -> str:
    """Short tool guide. `names` maps role -> target name for the radio/build/printer hosts; sheet: machines.sheet."""
    where = "none"
    if spec is not None:
        where = spec.name
    hosts = ", ".join(f"{role}={names[role]}" for role in ("radio", "build", "printer") if names.get(role))
    missing = spec is None or not hosts
    ask = (
        " If SSH or a needed host is missing, ask how to set up or rebuild access "
        "(host/IP, username, SSH key or login, recovery)."
        if missing else ""
    )
    return (
        f"\n\nReal computers in this house that you can run commands on, by name:\n{sheet}\n"
        f"A message that names one of them is about that computer. Work on {where} unless the user names another.\n"
        f"Tools: run_command and write_file, with on set to the computer's name, or to radio or build. "
        f"Radio and build: {hosts or 'not set'}.{ask}\n"
        "To run a command, call run_command. A command typed in your answer does not run. "
        "When several programs could do it, pick one yourself and run it; do not ask which. "
        "One command at a time; read the result first. Use forms that end by themselves: `ping -c 4`, `tail -n 100`, "
        "`top -b -n 1`; never `-f` or `&`. Check before changing: `command -v pio arduino-cli "
        "esptool.py chirpc`, ports `ls /dev/ttyUSB* /dev/ttyACM*`. Build: `pio run`, `arduino-cli compile`. "
        "Fixing: `journalctl -u NAME -n 100 --no-pager`, `systemctl status NAME`; to restart or install use "
        "one `sudo ...` command. If sudo needs a password, ask the user to type sudo password in chat. "
        "Change existing files with edit_file (small SEARCH/REPLACE blocks; read the file first); write_file only "
        "for new files. The user sees a diff. Before a script or command that deletes, moves or overwrites files, say "
        "in one sentence which files it touches and why; Ember practises it on a copy and shows the user the list. "
        "Radio uploads are done on the Radio screen. "
        "Flashing, installs, restarts, sudo and printer start/cancel ask the user. Never put a password "
        "in a command. Be short and plain. Never claim a command ran unless the tool result says so. "
        f"At most {config.MAX_TOOL_STEPS} steps, then summarize."
    )


def target_home(spec: TargetSpec) -> str:
    if spec.kind == "local":
        return str(Path.home())
    if spec.os == "windows":
        return f"C:\\Users\\{spec.username}"
    return "/root" if spec.username == "root" else f"/home/{spec.username}"


def to_context(ctx: AgentCtx) -> str:
    stored = [{k: v for k, v in m.items() if k != "images"} for m in ctx.messages]
    data = {"messages": stored, "text": ctx.text, "thinking": ctx.thinking,
            "sources": ctx.sources, "step": ctx.step, "model": ctx.model, "think": ctx.think, "hosts": ctx.hosts,
            "bad_tools": ctx.bad_tools, "host_pin": ctx.host_pin,
            **{k: getattr(ctx, k) for k in STATE_KEYS}}
    raw = json.dumps(data, ensure_ascii=False)
    if len(raw) > budget.scale(config.MAX_CONTEXT_CHARS, _window(ctx)):
        ctx.messages = ctx.messages[:1] + ctx.messages[-6:]
        data["messages"] = ctx.messages
        raw = json.dumps(data, ensure_ascii=False)
    return raw


def from_context(ctx: AgentCtx, raw: str) -> None:
    data = json.loads(raw or "{}")
    ctx.messages = list(data.get("messages") or [])
    ctx.text = str(data.get("text") or "")
    ctx.thinking = str(data.get("thinking") or "")
    ctx.sources = list(data.get("sources") or [])
    ctx.step = int(data.get("step") or 0)
    ctx.hosts = {str(k): int(v) for k, v in dict(data.get("hosts") or {}).items()}
    ctx.project = str(data.get("project") or "")
    ctx.data_dir = str(data.get("data_dir") or "")
    ctx.task = str(data.get("task") or "")
    ctx.steps = [str(x) for x in list(data.get("steps") or [])[:MAX_PLAN_STEPS]]
    ctx.step_idx = int(data.get("step_idx") or 0)
    ctx.step_results = [str(x) for x in list(data.get("step_results") or [])[:MAX_PLAN_STEPS]]
    ctx.base_system = str(data.get("base_system") or "")
    ctx.live = str(data.get("live") or "")
    ctx.step_text_at = int(data.get("step_text_at") or 0)
    ctx.bad_tools = int(data.get("bad_tools") or 0)
    ctx.host_pin = str(data.get("host_pin") or "auto")[:40]
    ctx.question = str(data.get("question") or "")[:2000]
    ctx.commands_on = bool(data.get("commands_on"))
    ctx.offer_tools = bool(data.get("offer_tools", True))
    ctx.degenerate_retried = bool(data.get("degenerate_retried"))
    ctx.vision = bool(data.get("vision"))
    ctx.machines = str(data.get("machines") or "")[:400]
    ctx.typed_run = bool(data.get("typed_run"))
    ctx.offer_run = int(data.get("offer_run") or 0)
    ctx.can_run_told = bool(data.get("can_run_told"))
    ctx.ran = dict(data.get("ran") or {})
    ctx.repeated = int(data.get("repeated") or 0)
    ctx.no_result = str(data.get("no_result") or "")[:80]
    ctx.scanned = [str(x) for x in list(data.get("scanned") or [])[:MAX_KEPT_RESULTS]]


def _parse_call(call: Any) -> tuple[str, dict[str, Any], str]:
    return toolparse.parse_call(call)


@dataclass(frozen=True)
class LocalSpec:
    """Stand-in target for actions Ember does itself (project notes)."""

    id: int = 0
    name: str = "Ember (project notes)"


def record(ctx: AgentCtx, spec: TargetSpec | LocalSpec, act: dict[str, Any], risk: Risk, status: str) -> int:
    with connect(ctx.db_path) as conn:
        cur = conn.execute(
            "INSERT INTO actions(conversation_id, after_message_id, user_id, target_id, target_name, command, reason, "
            "risk, risk_reasons, status, mode, kind, payload, diff, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'none', ?, ?, ?, ?)",
            (ctx.conversation_id, ctx.after_message_id, ctx.user_id, spec.id, spec.name, act["command"],
             act["reason"], risk.level, "; ".join(risk.reasons), status, act["kind"],
             json.dumps(act.get("payload") or {}), act.get("diff", ""), now()),
        )
        conn.execute("DELETE FROM actions WHERE id <= (SELECT MAX(id) FROM actions) - ?", (20_000,))
        return int(cur.lastrowid or 0)


def _attach_ctx_images(ctx: AgentCtx) -> None:
    if not ctx.vision or not ctx.data_dir:
        ctx.messages = strip_ids(ctx.messages)
        return
    with connect(ctx.db_path) as conn:
        attach_to_history(conn, Path(ctx.data_dir), ctx.messages, True)
        attach_latest_user(conn, Path(ctx.data_dir), ctx.conversation_id, ctx.messages, True)
    ctx.messages = strip_ids(ctx.messages)


def _window(ctx: AgentCtx) -> int:
    return ollama.resolve_num_ctx(ctx.ollama_url, ctx.model)


def _result_text(result: RunResult, secrets: list[str], window: int) -> tuple[str, str]:
    """Return (stored output, text for the model). Both capped and redacted."""
    body = result.output
    if result.error:
        body = (body + "\n" if body else "") + f"[ember] {result.error}"
    clean = redact(body, secrets)
    stored = cap(clean, config.MAX_OUTPUT_STORE)
    code = "none" if result.exit_code is None else str(result.exit_code)
    return stored, f"exit code: {code}\n{cap(clean, budget.scale(config.MAX_OUTPUT_TO_MODEL, window))}"


def _without_memory_disks(output: str) -> str:
    """df lists a dozen drives that only exist in memory. Small models report one of those as "the disk"."""
    lines = output.splitlines()
    if not any(line.startswith("Filesystem") for line in lines[:4]):
        return output
    return "\n".join(line for line in lines if not line.startswith(MEMORY_DISKS))


def execute_action(ctx: AgentCtx, action_id: int, mode: str) -> tuple[dict[str, Any], str]:
    """Run a recorded action. Permission and target are re-checked here."""
    with connect(ctx.db_path) as conn:
        allowed = tools.exec_allowed(conn, ctx.user_id)
        row = conn.execute(
            "SELECT kind, command, payload, target_id FROM actions WHERE id = ?", (action_id,)
        ).fetchone()
        kind = str(row["kind"] or "command")
    if kind == "notes":
        return _save_notes(ctx, action_id, mode, json.loads(row["payload"] or "{}"))
    spec, secret, err = load_target(ctx, int(row["target_id"] or 0), kind)
    if not allowed or spec is None:
        status, text = ("blocked", "Command running is turned off.") if not allowed else ("failed", err)
        finish(ctx, action_id, status, mode, None, text)
        return {"id": action_id, "status": status, "exit_code": None, "output": text}, f"error: {text}"
    payload = json.loads(row["payload"] or "{}")
    found = ""
    started = time.monotonic()
    result = _run_kind(ctx, spec, secret, kind, str(row["command"]), payload)
    duration_ms = int((time.monotonic() - started) * 1000)
    secrets = _held_secrets(ctx, secret)
    stored, for_model = _result_text(result, secrets, _window(ctx))
    if kind == "command":
        short = build_errors.trim(redact(result.output, secrets), result.exit_code, _source_lookup(ctx))
        if short:
            for_model = short
        found = _looked_up(ctx, spec, secret, str(row["command"]), result)
        for_model = _without_memory_disks(for_model) + found
        for_model = f"{for_model}\n{_what_next(ctx, spec.name, str(row['command']), result, found)}"
    del secret, secrets
    status = "ran" if result.exit_code is not None else "failed"
    truncated = int(len(stored) < len(result.output or "") or "[chars cut]" in stored)
    with connect(ctx.db_path) as conn:
        if result.new_fingerprint and spec.id:
            targets.remember_fingerprint(conn, spec.id, result.new_fingerprint)
    finish(ctx, action_id, status, mode, result.exit_code, stored, duration_ms, truncated, found)
    _note_done(ctx, action_id, status, result.exit_code)
    event = {"id": action_id, "status": status, "exit_code": result.exit_code, "output": stored,
             "duration_ms": duration_ms, "truncated": bool(truncated),
             "preview_chars": config.OUTPUT_PREVIEW_CHARS}
    return event, for_model


def _what_next(ctx: AgentCtx, host: str, command: str, result: RunResult, found: str) -> str:
    """What the model should do with this result. A program Ember found elsewhere is run from there straight away."""
    ready = notfound.ready_command(found)  # only from Ember's own note, never from what a command printed
    if ready or result.exit_code is None or result.exit_code in COULD_NOT_START:
        ctx.no_result = host
        if ready:
            ctx.first_call = typed.call(ready, "The same thing, the way this computer does it.", host)
        return DID_NOT_RUN
    ctx.no_result = ""
    if len(ctx.scanned) < MAX_KEPT_RESULTS:
        ctx.scanned.append(command)
    return WANTED_OUTPUT if wants_output(_asked_in_full(ctx)) else AFTER_COMMAND


def _asked_in_full(ctx: AgentCtx) -> str:
    """This turn's question with the one it follows, so "the same for mint" keeps "every address"."""
    with connect(ctx.db_path) as conn:
        return followup.in_full(ctx.question, followup.earlier(conn, ctx.conversation_id))


def _looked_up(ctx: AgentCtx, spec: TargetSpec, secret: Any, command: str, result: RunResult) -> str:
    """What Ember found out itself about a command that did not work, or asked about the wrong network."""
    def look(line: str, seconds: int) -> RunResult:
        return run_plain(spec, secret, line, seconds)

    if spec.kind == "printer":
        return ""
    try:
        missing = notfound.missing_name(command, result)
        if missing:
            with connect(ctx.db_path) as conn:
                before = notfound.found_before(conn, ctx.conversation_id, spec.name, missing, command)
            return before or notfound.note(spec.os, spec.name, missing, look, command)
        if netfacts.wants_nets(command):
            return netfacts.note(spec.os, spec.name, command, look)
        windows = ports.nothing_on_linux(command, result) and spec.os != "windows" and notfound.has_windows(look)
        return ports.note(spec.os, spec.name, command, result, windows)
    except (OSError, RuntimeError, ValueError) as exc:
        LOG.warning("could not look into a command result: %s", exc)
    return ""


def load_target(ctx: AgentCtx, target_id: int, kind: str) -> tuple[TargetSpec | None, Any, str]:
    if target_id <= 0 and kind != "printer":
        return hostpick.implicit_local(), None, ""
    with connect(ctx.db_path) as conn:
        try:
            spec, secret = targets.resolve(conn, ctx.vault, target_id, for_commands=kind != "printer")
        except (ValueError, VaultError) as exc:
            return None, None, str(exc)
    return spec, secret, ""


def hide_secrets(ctx: AgentCtx, text: str) -> str:
    return redact(text, _held_secrets(ctx, None))


def _held_secrets(ctx: AgentCtx, secret: Any) -> list[str]:
    ssh_pw, sudo_pw = credmem.snapshot(ctx.user_id, ctx.conversation_id)
    values = credmem.secret_values(ssh_pw, sudo_pw)
    if secret is not None and secret.value and secret.value not in values:
        values.append(secret.value)
    return values


def _run_kind(
    ctx: AgentCtx, spec: TargetSpec, secret: Any, kind: str, command: str, payload: dict[str, Any],
) -> RunResult:
    if kind == "printer":
        return _run_printer(spec, secret.value if secret else "", payload)
    if kind == "write_file":
        return _write_file(spec, secret, str(payload.get("path")), str(payload.get("content")))
    _ssh, sudo_password = credmem.snapshot(ctx.user_id, ctx.conversation_id)
    return run_on_target(spec, secret, command, config.COMMAND_TIMEOUT_SEC, sudo_password)


def _source_lookup(ctx: AgentCtx) -> Any:
    if not ctx.project or not ctx.data_dir:
        return None
    return lambda rel: code_index.file_text(Path(ctx.data_dir), ctx.project, rel)


def _save_notes(ctx: AgentCtx, action_id: int, mode: str, payload: dict[str, Any]) -> tuple[dict[str, Any], str]:
    try:
        notes.save(Path(ctx.data_dir), ctx.project, str(payload.get("content") or ""))
        status, code, text = "ran", 0, f"saved notes for {ctx.project}"
    except (ValueError, OSError) as exc:
        status, code, text = "failed", None, f"notes not saved: {str(exc)[:200]}"
    finish(ctx, action_id, status, mode, code, text)
    return {"id": action_id, "status": status, "exit_code": code, "output": text}, text


def _run_printer(spec: TargetSpec, code: str, payload: dict[str, Any]) -> RunResult:
    try:
        out = printer.run_action(printer.PrinterSpec(spec.host, code), str(payload.get("action")),
                                 str(payload.get("file") or ""))
    except (printer.PrinterError, OSError, ValueError) as exc:
        return RunResult(None, "", str(exc)[:300])
    return RunResult(0, json.dumps(out, ensure_ascii=False)[:4000], "")


def _write_file(spec: TargetSpec, secret: Any, path: str, content: str) -> RunResult:
    with tempfile.TemporaryDirectory() as tmp:
        local = Path(tmp) / "new"
        local.write_text(content, encoding="utf-8")
        prev = Path(tmp) / "prev"
        try:
            if fetch_file(spec, secret, path, prev, MAX_FILE_CHARS * 4).ok:
                push_file(spec, secret, prev, path + ".bak-ember")  # keep the old version
            done = push_file(spec, secret, local, path)
        except (OSError, ValueError) as exc:
            return RunResult(None, "", f"write failed: {str(exc)[:200]}")
    if not done.ok:
        return RunResult(None, "", f"write failed: {done.error}", new_fingerprint=done.new_fingerprint)
    return RunResult(0, f"wrote {done.size} bytes to {path}", "", new_fingerprint=done.new_fingerprint)


def read_file(spec: TargetSpec, secret: Any, path: str) -> str | None:
    with tempfile.TemporaryDirectory() as tmp:
        local = Path(tmp) / "cur"
        try:
            got = fetch_file(spec, secret, path, local, MAX_FILE_CHARS * 4)
        except (OSError, ValueError):
            return None
        return local.read_text(encoding="utf-8", errors="replace") if got.ok else None


def file_diff(spec: TargetSpec, secret: Any, path: str, content: str) -> str:
    """Unified diff of the current file on the target vs the proposed content."""
    old = ""
    with tempfile.TemporaryDirectory() as tmp:
        local = Path(tmp) / "old"
        try:
            got = fetch_file(spec, secret, path, local, MAX_FILE_CHARS * 4)
            if got.ok:
                old = local.read_text(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            old = ""
    lines = difflib.unified_diff(old.splitlines(True), content.splitlines(True), f"{path} (now)", f"{path} (new)")
    text = "".join(lines) or "(no change)"
    return cap(text, MAX_DIFF_CHARS)


def finish(
    ctx: AgentCtx, action_id: int, status: str, mode: str, code: int | None, output: str,
    duration_ms: int | None = None, truncated: int = 0, found: str = "",
) -> None:
    """Record how an action ended. found: what Ember looked up about it, kept so later turns still have it."""
    with connect(ctx.db_path) as conn:
        conn.execute(
            "UPDATE actions SET status = ?, mode = ?, exit_code = ?, output = ?, context = '', finished_at = ?, "
            "duration_ms = ?, truncated = ?, found = ? WHERE id = ?",
            (status, mode, code, output, now(), duration_ms, truncated, found[:MAX_FOUND_CHARS], action_id),
        )


def _may_edit(ctx: AgentCtx) -> bool:
    """Llama models asked for a new file pick edit_file, then get lost in it. Offer it when there is
    something to edit."""
    return followup.wants_edit(ctx.question) or not ollama.forced_json_template(ctx.ollama_url, ctx.model)


def _model_step(ctx: AgentCtx, allow_tools: bool, calls: list[Any]) -> Iterator[bytes]:
    """One model call. If it gets stuck on a tool call, ask once more for a plain written answer."""
    offered = (
        tools.offered_tools(bool(ctx.hosts.get("printer")), bool(ctx.project), _may_edit(ctx), ctx.machines)
        if allow_tools and ctx.offer_tools else None
    )
    if not ctx.offer_tools and ctx.messages and ctx.messages[-1].get("tool_name") == "write_file":
        yield from _say_saved(ctx)
        return
    path = _file_to_write(ctx) if offered else ""
    if path:
        yield from _write_in_words(ctx, path, calls)
        return
    stuck = yield from _model_call(ctx, offered, calls)
    if not stuck:
        return
    LOG.warning("model got stuck on a tool call in conversation %s", ctx.conversation_id)
    yield _event("notice", text=STUCK)
    ctx.messages.append({"role": "user", "content": followup.PLAIN_RETRY})
    yield from _model_call(ctx, None, calls)


def _file_to_write(ctx: AgentCtx) -> str:
    """Llama models write good text, but often get lost wrapping a long one in a tool call."""
    if ctx.step or ctx.steps or not ollama.forced_json_template(ctx.ollama_url, ctx.model):
        return ""
    return followup.new_file_path(ctx.question)


def _say_saved(ctx: AgentCtx) -> Iterator[bytes]:
    """The file was the whole request. Asked for a closing line, a small model looks for more to run."""
    result = str(ctx.messages[-1].get("content") or "")
    if result.startswith("exit code: 0"):
        text = "The file is saved."
    else:
        text = "The file was not saved" + ("." if result == CANCELLED else f": {result[:200]}")
    ctx.text = f"{ctx.text.rstrip()}\n\n{text}".strip()
    yield _event("token", t=f"\n\n{text}")


def _write_in_words(ctx: AgentCtx, path: str, calls: list[Any]) -> Iterator[bytes]:
    """Ask for the text only, and make the write_file call from it. The user still approves the file."""
    ctx.messages.append({"role": "user", "content": followup.FILE_TEXT.format(path=path)})
    began = len(ctx.text)
    yield from _model_call(ctx, None, calls)
    text = toolparse.file_text(ctx.text[began:])
    ctx.offer_tools = False  # once it is saved, only a closing line is left to say
    if calls or not text or any(cut.strip() in text for cut in ollama.CUT_OFF):
        return  # it made a call of its own, or there is no whole file to save
    calls.append({"function": {"name": "write_file", "arguments": {
        "path": path, "content": text, "reason": "You asked for this file."}}})
    ctx.messages.append({"role": "assistant", "content": "", "tool_calls": calls[:1]})


def _model_call(ctx: AgentCtx, offered: list[dict[str, Any]] | None, calls: list[Any]) -> Generator[bytes, None, bool]:
    """Stream one call; tool calls are appended to `calls`. True when it got stuck on an unfinished one."""
    step_text: list[str] = []
    if ctx.text and not ctx.text.endswith("\n\n"):
        ctx.text += "\n\n"
        yield _event("token", t="\n\n")  # the page had "...on P1 now.No hosts found": the break never reached it
    began = len(ctx.text)
    _attach_ctx_images(ctx)
    text = ollama.wait_status(ctx.ollama_url, ctx.model, "Working…")
    eta = ollama.wait_seconds(ctx.ollama_url, ctx.model, ctx.messages, bool(offered))
    yield _event("status", text=text, busy=True, eta=eta)
    stream = _open_stream(ctx, offered)
    watch, thoughts = repeats.Watch(), repeats.Watch()
    try:
        for kind, piece in stream:
            check_cancel()
            if kind == "tool_calls":
                calls.extend(piece)
                continue
            if len(ctx.text) + len(ctx.thinking) + len(piece) > config.MAX_REPLY_CHARS:
                yield _event("notice", text="Reply hit the length limit and was cut off.")
                return False
            if kind == "content":
                if offered and piece in ollama.CUT_OFF and _is_call_text(step_text):
                    ctx.text = ctx.text[:began]
                    return True
                step_text.append(piece)
                ctx.text += piece
                if offered and _is_call_text(step_text):  # half a tool call is not for reading
                    continue
                yield _event("token", t=piece)
                keep = watch.add(piece)
                if keep >= 0:
                    yield _drop_repeats(ctx, began, step_text, keep)
                    break
            else:
                ctx.thinking += piece
                yield _event("think", t=piece)
                if thoughts.add(piece) >= 0:
                    ctx.looped = True
                    break
    except SilentError:
        if not offered or "".join(step_text).strip():
            raise
        return True
    finally:
        closer = getattr(stream, "close", None)
        if closer is not None:
            closer()
    stuck = yield from _after_stream(ctx, began, step_text, calls, offered)
    return stuck


def _after_stream(
    ctx: AgentCtx, began: int, step_text: list[str], calls: list[Any], offered: list[dict[str, Any]] | None,
) -> Generator[bytes, None, bool]:
    """What to make of a finished step: a repeat, a typed call, or an answer that was held back."""
    yield from _drop_said_again(ctx, began, step_text)
    if not calls and offered:  # a call written without being offered tools is not acted on
        yield from _written_call(ctx, began, step_text, calls)
        if not calls:
            calls.extend(toolparse.calls_from_text("".join(step_text)) or _typed_call(ctx, "".join(step_text)))
    if ctx.looped and not calls:
        yield from _say_looped(ctx)
    if calls:
        ctx.messages.append({"role": "assistant", "content": "".join(step_text), "tool_calls": calls[:1]})
    elif offered and _is_call_text(step_text):
        if toolparse.names_a_tool("".join(step_text)):  # a call too broken to read is no answer
            ctx.text = ctx.text[:began]
            return True
        yield _event("token", t="".join(step_text))  # held back above, but it was the answer
    return False


def _written_call(ctx: AgentCtx, began: int, step_text: list[str], calls: list[Any]) -> Iterator[bytes]:
    """A call the model wrote out as text is made, and taken out of what the user reads."""
    call, left = toolparse.written_call("".join(step_text))
    if call is None:
        return
    LOG.info("the model wrote a command out as text in conversation %s", ctx.conversation_id)
    calls.append(call)
    step_text[:] = [left]
    ctx.text = ctx.text[:began] + left
    yield _event("rewrite", text=ctx.text)


MIN_SAID_AGAIN = 40  # shorter lines ("Running it now.") come back in good answers too


def _drop_said_again(ctx: AgentCtx, began: int, step_text: list[str]) -> Iterator[bytes]:
    """A step that says the last step's words over again is not shown twice.

    Told eight times that nmap was not on the Linux side, a 4B wrote "I will run the nmap ping sweep from the
    Los Gatos host" once per step, and the user read all eight.
    """
    said = "".join(step_text).strip()
    if said and len(said) >= MIN_SAID_AGAIN and said == ctx.last_step:
        ctx.text = ctx.text[:began].rstrip()
        step_text[:] = [said]  # the model still gets its own words; only the reader is spared them
        yield _event("rewrite", text=ctx.text)
        return
    ctx.last_step = said


def _typed_call(ctx: AgentCtx, text: str) -> list[dict[str, Any]]:
    """The command a reply says it will run without being offered tools. Once in a turn, so it cannot go in circles."""
    if ctx.typed_run or not (ctx.commands_on or followup.about_computers(ctx.question)):
        return []
    if followup.is_paste(ctx.question):  # pasted output is there to be read; nothing was asked for
        return []
    command = typed.promised(text)
    if not command:
        with connect(ctx.db_path) as conn:
            command = devchat.promised(conn, ctx.conversation_id, text)
    ctx.typed_run = bool(command)
    return [typed.call(command, "The model said it would run this.")] if command else []


def _drop_repeats(ctx: AgentCtx, began: int, step_text: list[str], keep: int) -> bytes:
    """Cut this call's text back to where the model began to go round in circles."""
    step_text[:] = ["".join(step_text)[:keep].rstrip()]
    ctx.text = ctx.text[:began] + step_text[0]
    ctx.looped = True
    return _event("rewrite", text=ctx.text)


def _say_in_circles(ctx: AgentCtx) -> Iterator[bytes]:
    """The model asked for the same command over and over. Say so once and stop the turn."""
    text = f"{chr(10) * 2 if ctx.text.strip() else ''}{repeats.IN_CIRCLES}"
    ctx.text += text
    LOG.warning("the same command was asked for %s times in conversation %s", ctx.repeated, ctx.conversation_id)
    yield _event("token", t=text)


def _say_looped(ctx: AgentCtx) -> Iterator[bytes]:
    ctx.looped = False
    text = f"{chr(10) * 2 if ctx.text.strip() else ''}{repeats.STOPPED}"
    ctx.text += text
    LOG.warning("the model repeated itself in conversation %s", ctx.conversation_id)
    yield _event("token", t=text)


def _is_call_text(step_text: list[str]) -> bool:
    return "".join(step_text[:20]).lstrip().startswith("{")


def _open_stream(ctx: AgentCtx, offered: list[dict[str, Any]] | None) -> Iterator[tuple[str, Any]]:
    # a long silence can be a real file being written, but only when the question was about such things
    if not offered or ctx.commands_on or followup.looks_tool_related(ctx.question):
        return stream_chat(ctx.ollama_url, ctx.model, ctx.messages, ctx.think, offered)
    limit = ollama.hidden_limit(ctx.ollama_url, ctx.model, ctx.messages)
    if not limit:
        return stream_chat(ctx.ollama_url, ctx.model, ctx.messages, ctx.think, offered)
    return stream_chat(ctx.ollama_url, ctx.model, ctx.messages, ctx.think, offered, limit)


def _plan_printer(ctx: AgentCtx, args: dict[str, Any]) -> tuple[TargetSpec | LocalSpec, dict[str, Any], Risk]:
    """The printer call as (target, action, risk)."""
    action = str(args.get("action") or "")
    if action not in printer.ACTIONS or not ctx.hosts.get("printer"):
        raise ValueError("no printer is set up" if action in printer.ACTIONS else "unknown printer action")
    file_name = printer.check_filename(str(args["file"])) if action == "start" else ""
    with connect(ctx.db_path) as conn:
        spec, _s = targets.resolve(conn, ctx.vault, ctx.hosts["printer"], for_commands=False)
    risky = action in printer.CONFIRM_ACTIONS
    risk = Risk(RISKY if risky else SAFE, ["changes what the printer is doing"] if risky else [])
    act = {"kind": "printer", "command": f"printer {action} {file_name}".strip(), "payload":
           {"action": action, "file": file_name}}
    return spec, act, risk


def _for_device(ctx: AgentCtx, command: str, on: str) -> str:
    """`ember device` with the computer it is about, when the model left that out. It runs here and reaches there."""
    with connect(ctx.db_path) as conn:
        known = hostpick.command_targets(conn)
        command = devchat.at_its_computer(conn, ctx.conversation_id, command, ctx.question)
        wanted = hostpick.resolve_on(conn, on, ctx.target_id, ctx.hosts)
    return device.with_computer(command, wanted, known)


def _plan(ctx: AgentCtx, name: str, args: dict[str, Any]) -> tuple[TargetSpec | LocalSpec, dict[str, Any], Risk]:
    """Turn a tool call into (target, action, risk). Raises ValueError with a message for the model."""
    if name == "update_notes":
        if not ctx.project:
            raise ValueError("no project is selected for this chat")
        content = str(args.get("content") or "").strip()[: notes.MAX_NOTES_CHARS]
        old = notes.get(Path(ctx.data_dir), ctx.project)["text"]
        act = {"kind": "notes", "command": f"update notes for {ctx.project}", "payload": {"content": content},
               "diff": cap(patching.diff("notes", old, content), MAX_DIFF_CHARS)}
        return LocalSpec(), act, Risk(RISKY, ["changes the project notes (see the diff)"])
    if name == "printer":
        return _plan_printer(ctx, args)
    on = str(args.get("on") or "chat")
    if name == "run_command" and shelf.ITS_COMMAND.match(str(args.get("command") or "")):
        args = {**args, "command": _for_device(ctx, str(args["command"]), on)}
        on = "local"  # the library is on Ember's own computer, whichever one the chat is about
    with connect(ctx.db_path) as conn:
        target_id = hostpick.resolve_on(conn, on, ctx.target_id, ctx.hosts)
        if name == "run_command":
            target_id = notfound.where_it_is(conn, ctx.conversation_id, str(args.get("command") or ""), target_id)
        if target_id <= 0:
            spec, secret = hostpick.implicit_local(), None
        else:
            spec, secret = targets.resolve(conn, ctx.vault, target_id)
    if name == "edit_file":
        path = check_remote_path(str(args.get("path") or ""))
        old = read_file(spec, secret, path)
        if old is None:
            raise ValueError(f"can't read {path}; check the path (use write_file for a new file)")
        try:
            new = patching.apply(path, old, str(args.get("patch") or ""))
        except patching.PatchError as exc:
            raise ValueError(str(exc)) from exc
        if len(new) > MAX_FILE_CHARS:
            raise ValueError("file is too large to edit this way")
        act = {"kind": "write_file", "command": f"edit {path}", "payload": {"path": path, "content": new},
               "diff": cap(patching.diff(path, old, new), MAX_DIFF_CHARS)}
        return spec, act, Risk(RISKY, ["changes a file (see the diff)"])
    if name == "write_file":
        path = check_remote_path(str(args.get("path") or ""))
        content = str(args.get("content") or "")
        if len(content) > MAX_FILE_CHARS:
            raise ValueError("file is too large to write this way")
        act = {"kind": "write_file", "command": f"write {path}", "payload": {"path": path, "content": content},
               "diff": file_diff(spec, secret, path, content)}
        return spec, act, Risk(RISKY, ["changes a file (see the diff)"])
    command = str(args.get("command") or "").strip()
    if spec.os != "windows":
        command = typed.sudo_throughout(winside.keep_dollars(winside.through_powershell(command)))
    if not command or len(command) > config.MAX_COMMAND_CHARS:
        raise ValueError("invalid command")
    if credmem.contains_secret(command, _held_secrets(ctx, secret)):
        raise ValueError("the command contained a password")
    return spec, {"kind": "command", "command": command}, classify(command, spec.os, target_home(spec))


def _refuse_degenerate(ctx: AgentCtx, name: str, args: dict[str, Any]) -> bool:
    if name != "write_file":
        return False
    return followup.is_degenerate_write(ctx.question, str(args.get("path") or ""), str(args.get("content") or ""))


def _call_is_degenerate(ctx: AgentCtx, call: Any) -> bool:
    name, args, err = _parse_call(call)
    if err or not name:
        return False
    return _refuse_degenerate(ctx, name, args)


def _note_done(ctx: AgentCtx, action_id: int, status: str, code: int | None) -> None:
    if status != "ran":
        return
    with connect(ctx.db_path) as conn:
        row = conn.execute("SELECT kind, command FROM actions WHERE id = ?", (action_id,)).fetchone()
        if row is None:
            return
        item = f"{row['kind']}: {row['command']} (exit {code})"
        taskstate.record_done(conn, ctx.conversation_id, item)


def _rehearse(ctx: AgentCtx, spec: TargetSpec, command: str) -> Generator[bytes, None, dict[str, Any] | None]:
    """A practice run of a script or of a command that can take files away. None when there is nothing to practise."""
    ask = practice.look(command, spec.os)
    if not ask.needed:
        return None
    yield _event("status", text=practice.STATUS, busy=True)
    there, secret, err = load_target(ctx, spec.id, "command")
    if there is None:
        raise ValueError(err)
    held = _held_secrets(ctx, secret)

    def runner(line: str, seconds: int) -> RunResult:
        done = run_plain(there, secret, line, seconds)
        return RunResult(done.exit_code, redact(done.output, held), redact(done.error, held))

    card = practice.run(command, ask, there.kind == "local", runner, ctx.question)
    check_cancel()
    return card


def _ask_first(ctx: AgentCtx, action_id: int, card: dict[str, Any]) -> Iterator[bytes]:
    """Show the card and wait for the user."""
    seen = card.get("practice")
    with connect(ctx.db_path) as conn:
        conn.execute(
            "UPDATE actions SET context = ?, payload = ?, status = 'pending', mode = 'none' WHERE id = ?",
            (to_context(ctx), json.dumps({"practice": seen} if seen else card.get("payload") or {}), action_id),
        )
    yield _event("confirm", action={**{k: v for k, v in card.items() if k != "payload"}, "status": "pending"})


GUESSED_NET = "Ember set this scan to the networks {host} is really on: {now}"


def _real_network(ctx: AgentCtx, spec: TargetSpec, act: dict[str, Any]) -> Iterator[bytes]:
    """A network the user named by part of its address is read off the computer, not guessed by the model.

    Told "both the 192 and the 10 network", a model wrote 192.168.10.0/24 and swept nothing. The computer knows
    its own addresses, so Ember asks it and corrects the command before it runs.
    """
    command = str(act.get("command") or "")
    numbers = netfacts.loose_numbers(_asked_in_full(ctx))
    if not numbers or not netfacts.wants_nets(command):
        return
    there, secret, err = load_target(ctx, spec.id, "command")
    if there is None or err:
        return
    try:
        result = run_plain(there, secret, netfacts.WIN_LOOK if there.os == "windows" else netfacts.LOOK,
                           netfacts.LOOK_SEC)
    except (OSError, RuntimeError) as exc:  # a lookup must never cost the user their answer
        LOG.warning("could not read the networks of %s: %s", spec.name, exc)
        return
    finally:
        del secret
    fixed = netfacts.instead_of_the_guess(command, netfacts.own_nets(result.output or ""), numbers)
    if not fixed:
        return
    act["command"] = fixed
    said = GUESSED_NET.format(now=", ".join(str(net) for net in netfacts.asked_nets(fixed)), host=spec.name)
    LOG.info("corrected a guessed network on %s in conversation %s", spec.name, ctx.conversation_id)
    yield _event("notice", text=said)


def _handle_call(ctx: AgentCtx, call: Any) -> Generator[bytes, None, bool]:
    """Classify and run (or pause on) one tool call. True when it waits for the user."""
    name, args, parse_err = _parse_call(call)
    ctx.step += 1
    try:
        if parse_err or not name:
            ctx.bad_tools += 1
            raise ValueError(parse_err or toolparse.RETRY_HINT)
        if _refuse_degenerate(ctx, name, args):
            raise ValueError(followup.DEGENERATE_RETRY)
        spec, act, risk = _plan(ctx, name, args)
        ctx.bad_tools = 0
        seen = None
        if act["kind"] == "command" and isinstance(spec, TargetSpec):
            act["command"] = netfacts.tidy_targets(act["command"])
            seen = yield from _rehearse(ctx, spec, act["command"])
    except (ValueError, VaultError, printer.PrinterError) as exc:
        ctx.messages.append({"role": "tool", "tool_name": name or "tool", "content": f"error: {str(exc)[:200]}"})
        return False
    if act.get("kind") == "command" and isinstance(spec, TargetSpec):
        yield from _real_network(ctx, spec, act)
    wide = netfacts.too_wide(str(act.get("command") or "")) if act.get("kind") == "command" else ""
    if wide:  # "nmap -sn 10.0.0.0/8" is 16 million addresses and hours of waiting
        risk.flag(wide)
    already = _already_ran(ctx, spec, act) or _wrong_port(ctx, spec, act, risk)
    if already:
        ctx.messages.append({"role": "tool", "tool_name": name, "content": already})
        return False
    if seen and seen["state"] != practice.CLEAR:
        risk.flag(practice.REASON)
    act["reason"] = str(args.get("reason") or "").strip()[:300]
    action_id = record(ctx, spec, act, risk, "pending")
    card = {"id": action_id, "target": spec.name, "command": act["command"], "reason": act["reason"],
            "risk": risk.level, "risk_reasons": risk.reasons, "kind": act["kind"], "diff": act.get("diff", "")}
    if risk.level == RISKY:
        extra = {"practice": seen} if seen else {"payload": act.get("payload")}
        yield from _ask_first(ctx, action_id, {**card, **extra})
        return True
    result, for_model = execute_action(ctx, action_id, "auto")
    ctx.messages.append({"role": "tool", "tool_name": name, "content": for_model})
    _keep_result(ctx, spec, act, for_model)
    yield _event("action", action={**card, **result, "mode": "auto"})
    return False


WRONG_PORT = (
    "[Ember: this was not run. {why} The user did not ask for that device. Never send anything to it. "
    "Use the port of the device the user asked about, or say that you do not know which one it is.]"
)


def _wrong_port(ctx: AgentCtx, spec: Any, act: dict[str, Any], risk: Risk) -> str:
    """Send a command back that would write to another device's port. Asked for again, it says so on the card."""
    if act.get("kind") != "command" or risk.level != RISKY:
        return ""  # a list of ports may name them all
    with connect(ctx.db_path) as conn:
        known = ports.seen(conn, ctx.conversation_id, str(getattr(spec, "name", "")))
    why = ports.other_device(known, str(act.get("command") or ""), _asked_in_full(ctx))
    if not why:
        return ""
    risk.flag(why)
    if f"port|{why}" in ctx.ran:
        return ""
    ctx.ran[f"port|{why}"] = "told"
    LOG.info("a command was meant for another device's port in conversation %s", ctx.conversation_id)
    return WRONG_PORT.format(why=why)


SAME_AGAIN = (
    "[Ember: this command already ran in this turn, and the user can see the result above. Use it. Do not run it "
    "again. If it failed, say so plainly, or try something different.]"
)
MAX_REPEATED_CALLS = 3  # after this many asks for a command that already ran, the turn stops
MAX_KEPT_RESULTS = 20


def _ran_key(spec: Any, act: dict[str, Any]) -> str:
    return f"{getattr(spec, 'name', '')}|{act.get('command') or ''}"


def _already_ran(ctx: AgentCtx, spec: Any, act: dict[str, Any]) -> str:
    """What the same command printed earlier in this turn, with a line telling the model to use it."""
    if act.get("kind") != "command":
        return ""
    held = ctx.ran.get(_ran_key(spec, act))
    if not held:
        return ""
    ctx.repeated += 1
    LOG.info("the model asked again for a command that already ran in conversation %s", ctx.conversation_id)
    return f"{held}\n{SAME_AGAIN}"


def _keep_result(ctx: AgentCtx, spec: Any, act: dict[str, Any], for_model: str) -> None:
    if act.get("kind") != "command" or len(ctx.ran) >= MAX_KEPT_RESULTS:
        return
    ctx.ran[_ran_key(spec, act)] = for_model


def _keep_approved(ctx: AgentCtx, key: str, result: dict[str, Any], for_model: str) -> None:
    """The same for a command the user approved: one that failed was asked for six times, a click each time.

    One that worked may have changed what the earlier commands saw, so their results no longer count.
    """
    if result.get("exit_code") == 0:
        ctx.ran = {}
    if len(ctx.ran) < MAX_KEPT_RESULTS:
        ctx.ran[key] = for_model


CAN_RUN = (
    "[Ember: you do have run_command, and it works. The computers listed above are this household's own, and the "
    "user has asked you to do this on them. Nothing needs permission beyond the button Ember shows. "
    "Do not say that you cannot run commands or reach a computer. Call run_command now, one command, and if a "
    "program is missing Ember will say where it is.]"
)


GO_ON = (
    "[Ember: the user has told you to go ahead. Do not ask which command: work out yourself what is needed for what "
    "they asked, and call run_command now with the first look. Ask only for something that no command can find out.]"
)


def _must_be_told(ctx: AgentCtx) -> str:
    """What the model has to be told once, when it said it cannot run commands or asked the user which one to run."""
    if not ctx.offer_tools or ctx.steps or ctx.can_run_told or followup.is_paste(ctx.question):
        return ""  # pasted output is there to be read, not a job to go and do
    if ctx.step:  # it ran something, so a question may be a real one, but not "what do you need me to do?"
        lost = ctx.commands_on and followup.asked_back(ctx.question, ctx.text) and followup.asks_the_job(ctx.text)
        return GO_ON if lost else ""
    if fieldcare.wont_run(ctx.text):
        return CAN_RUN
    return GO_ON if ctx.commands_on and followup.asked_back(ctx.question, ctx.text) else ""


def _tell_once(ctx: AgentCtx, what: str) -> Iterator[bytes]:
    ctx.can_run_told = True
    LOG.info("the model did not do what it can do in conversation %s", ctx.conversation_id)
    ctx.messages += [{"role": "assistant", "content": ctx.text}, {"role": "user", "content": what}]
    ctx.text = ""
    yield _event("rewrite", text="")


MAX_OFFER_RUNS = 2  # a reply may end by offering to run something twice in a turn before Ember leaves it alone


def _instead_of_asking(ctx: AgentCtx, calls: list[Any]) -> Iterator[bytes]:
    """A reply that ends by offering to run one command runs it instead. The user already asked for the answer."""
    if not ctx.offer_tools or ctx.offer_run >= MAX_OFFER_RUNS or ctx.step >= config.MAX_TOOL_STEPS:
        return
    on = ""
    command = typed.offered_call(ctx.text)
    text = typed.without_offer(ctx.text) if command else ""
    if not command:
        command, text = typed.handed_over(ctx.text)  # "to check the version, run: ..." is the same dead end
    if not command and ctx.commands_on and not typed.wants_to_be_told(ctx.question):
        command, text = typed.passed_back(ctx.text)  # "please run this on Los Gatos and paste the output"
    if not command:
        command, on = _what_was_found(ctx)
        text = ctx.text
    if not command:
        return
    ctx.offer_run += 1
    ctx.text = text
    yield _event("rewrite", text=ctx.text)
    call = typed.call(command, "You asked for this, so Ember ran it instead of asking.", on)
    ctx.messages.append({"role": "assistant", "content": ctx.text, "tool_calls": [call]})
    calls.append(call)


def _what_was_found(ctx: AgentCtx) -> tuple[str, str]:
    """(command, computer) Ember left ready after looking a missing program up, when the reply ran nothing.

    Told "nmap is 100% installed on los gatos", a model offered to add it to the PATH. Ember had already found
    the real path and written the whole command out; it runs that instead of offering again.
    """
    if not ctx.commands_on or ctx.step or ctx.ran:
        return "", ""
    with connect(ctx.db_path) as conn:
        row = conn.execute(
            "SELECT found, target_name FROM actions WHERE conversation_id = ? AND found != '' ORDER BY id DESC LIMIT 1",
            (ctx.conversation_id,),
        ).fetchone()
    if not row:
        return "", ""
    note = str(row["found"])
    name = notfound.found_name(note)
    if not name or name.lower() not in ctx.question.lower():  # a later question about something else is not this
        return "", ""
    command = notfound.ready_command(note)
    if command:
        LOG.info("running what Ember found earlier in conversation %s", ctx.conversation_id)
    return command, str(row["target_name"])  # the path is only right on the computer it was found on


NOTHING_NEW = "\n\n_(Ember: the command did not run on {host}. Any results above are from an earlier one.)_"
_SAYS_SO = re.compile(r"\b(?:not (?:installed|found|available)|did ?n[o']t (?:run|work)|failed|timed out|missing)\b",
                      re.IGNORECASE)


def _last_reply(ctx: AgentCtx) -> str:
    with connect(ctx.db_path) as conn:
        row = conn.execute("SELECT content FROM messages WHERE conversation_id = ? AND role = 'assistant' "
                           "ORDER BY id DESC LIMIT 1", (ctx.conversation_id,)).fetchone()
    return str(row["content"]) if row else ""


def _given(ctx: AgentCtx) -> str:
    """Everything the model was given this turn: what the user wrote, and what the computers answered."""
    told = [str(m.get("content") or "") for m in ctx.messages if m.get("role") != "assistant"]
    return " ".join([*told, ctx.question])


def _true_to_the_run(ctx: AgentCtx, asked: str) -> str:
    """The reply, put right where it says something else than what ran this turn."""
    text = repeats.short_rulers(typed.without_marks(ctx.text))
    text = fieldcare.without_the_claim(text) if ctx.step else text
    loose = netfacts.loose_numbers(asked) if netfacts.named_loosely(asked) else []
    if loose or any(netfacts.wants_nets(command) for command in ctx.scanned):
        text = netfacts.only_what_was_scanned(text, ctx.scanned, _given(ctx), loose)
    text = typed.sudo_in_text(justanswer.trim(text))
    if ctx.step:
        text = repeats.without_last_reply(text, _last_reply(ctx))
    if ctx.no_result and not _SAYS_SO.search(text):
        text += NOTHING_NEW.format(host=ctx.no_result)
    return text


def _safety_check(ctx: AgentCtx) -> Iterator[bytes]:
    asked = _asked_in_full(ctx)
    trimmed, wrong = bands.put_right(safety.without_all_clear(_true_to_the_run(ctx, asked)),
                                     bands.known(ctx.question, ctx.messages))
    if trimmed != ctx.text:
        ctx.text = trimmed
        yield _event("rewrite", text=ctx.text)
    wide = ctx.survival and not survival.against_people(asked)
    text = fieldcare.instead_of_refusal(asked, survival.last_try(ctx.text), ctx.sources, wide)
    text += fieldcare.against_the_card(ctx.lead, ctx.card_seen, ctx.text)
    text += childdoses.after_model(asked, ctx.text.removeprefix(ctx.lead))
    text += wrong + safety.check(asked, ctx.text.removeprefix(ctx.lead)) + safety.made_up_sources(ctx.text, ctx.sources)
    text += calc.left_out(ctx.text, ctx.messages) + figures.note(ctx.text, ctx.messages)
    with connect(ctx.db_path) as conn:
        text += offers.false_claim(conn, ctx.conversation_id, ctx.text)
        text += ports.made_up(ports.seen(conn, ctx.conversation_id), ctx.text, _given(ctx))
    text += devchat.made_up(ctx.text, _given(ctx), ctx.scanned)
    if text:
        ctx.text += text
        yield _event("token", t=text)


NOTHING_SAID = "_(The model ran the command but wrote nothing about it. The result is above.)_"


def _say_something(ctx: AgentCtx) -> Iterator[bytes]:
    """A turn that ran a command and then said nothing is asked once for a written answer.

    The user was left with an action box and an empty reply.
    """
    if ctx.text.strip() or not ctx.step:
        return
    LOG.info("the turn ran a command and wrote nothing in conversation %s", ctx.conversation_id)
    ctx.messages.append({"role": "user", "content": followup.PLAIN_RETRY})
    yield from _model_call(ctx, None, [])
    if not ctx.text.strip():
        ctx.text = NOTHING_SAID
        yield _event("token", t=NOTHING_SAID)


def _ask_once_more(ctx: AgentCtx) -> Iterator[bytes]:
    """A refusal is put again, without the library passages the model hid behind.

    When the second try answers, the refusal goes: "I cannot help with that" was never part of the answer.
    """
    if not survival.ask_again(ctx.survival, ctx.question, ctx.text):
        return
    ctx.messages = without_reference(ctx.messages)
    ctx.messages += [{"role": "assistant", "content": ctx.text},
                     {"role": "user", "content": survival.again_text(ctx.survival, ctx.question)}]
    head = f"\n\n{survival.AGAIN_HEAD}\n\n"
    ctx.text += head
    yield _event("token", t=head)
    at = len(ctx.text)
    yield from _model_call(ctx, None, [])
    answer = ctx.text[at:]
    if answer.strip() and not fieldcare.refused(answer, long_ones=True):
        ctx.text = survival.instead_of_the_refusal(ctx.lead, answer)
        yield _event("rewrite", text=ctx.text)


def _steps(ctx: AgentCtx) -> Generator[bytes, None, bool]:
    """Model call, command, model call, until there is an answer. True when it waits for the user."""
    for _ in range(config.MAX_TOOL_STEPS + 1):
        calls: list[Any] = []
        if ctx.first_call is None:
            yield from _model_step(ctx, ctx.step < config.MAX_TOOL_STEPS, calls)
        else:
            calls.append(ctx.first_call)
            ctx.messages.append({"role": "assistant", "content": "", "tool_calls": [ctx.first_call]})
            ctx.first_call = None
        if not calls:
            yield from _instead_of_asking(ctx, calls)
        if not calls or ctx.step >= config.MAX_TOOL_STEPS:
            return False
        if _call_is_degenerate(ctx, calls[0]):
            ctx.text = toolparse.saved_reply(ctx.text)
            if ctx.degenerate_retried:
                return False
            ctx.degenerate_retried = True
            ctx.offer_tools = False
            ctx.messages.append({"role": "user", "content": followup.DEGENERATE_RETRY})
            continue
        if ctx.bad_tools >= config.MAX_BAD_TOOL_CALLS:
            ctx.messages.append({"role": "user", "content": toolparse.RETRY_HINT})
            return False
        if (yield from _handle_call(ctx, calls[0])):
            return True
        if ctx.repeated >= MAX_REPEATED_CALLS:
            yield from _say_in_circles(ctx)
            return False
    return False


def _rounds(ctx: AgentCtx) -> Generator[bytes, None, bool]:
    """The whole turn, one small step of the plan after the other. True when it waits for the user.

    Told that it can run commands after all, the model gets its full turn. It used to get one call, and when that
    call waited for a click, it was then asked to write something without tools: "run this command yourself".
    """
    for _round in range(MAX_PLAN_STEPS + 1):
        if (yield from _steps(ctx)):
            return True
        telling = _must_be_told(ctx)
        if telling:
            yield from _tell_once(ctx, telling)
            if (yield from _steps(ctx)):
                return True
        if not ctx.steps:
            return False
        yield from _finish_step(ctx)
        if ctx.step_idx >= len(ctx.steps):
            return False
    return False


def run_agent(ctx: AgentCtx) -> Iterator[bytes]:
    paused = False
    try:
        paused = yield from _rounds(ctx)
        if paused:
            yield _event("paused")
            return
        yield from _say_something(ctx)
        yield from _ask_once_more(ctx)
        yield from _safety_check(ctx)
        yield _event("done")
    except Cancelled:
        LOG.info("agent turn stopped for conversation %s", ctx.conversation_id)
        yield from _safety_check(ctx)
        yield _event("notice", text="Stopped.")
        yield _event("done")
    except (RuntimeError, ValueError, VaultError) as exc:
        LOG.warning("agent turn failed: %s", exc)
        yield _event("error", message=f"Stopped: {str(exc)[:200]}")
    finally:
        if not paused:
            save_final(ctx)


# ---------- small-step mode ----------
def parse_steps(text: str) -> list[str]:
    steps = []
    for line in text.splitlines():
        m = re.match(r"\s*(?:\d+[.)]|[-*])\s+(.+)", line)
        if m and len(m.group(1).strip()) > 3:
            steps.append(m.group(1).strip()[:200])
    return steps[:MAX_PLAN_STEPS]


def begin_small_steps(ctx: AgentCtx, task: str) -> Iterator[bytes]:
    """Plan the task as tiny steps, then set up the first step's fresh context."""
    ctx.task = task[:2000]
    text = ollama.wait_status(ctx.ollama_url, ctx.model, "Planning small steps…")
    yield _event("status", text=text, busy=True)
    note = notes.get(Path(ctx.data_dir), ctx.project)["text"][:600] if ctx.project else ""
    user = (f"Project notes:\n{note}\n\n" if note else "") + f"Task: {ctx.task}"
    try:
        reply = ollama.complete(ctx.ollama_url, ctx.model, [{"role": "system", "content": PLAN_PROMPT},
                                                            {"role": "user", "content": user}], PLAN_TOKENS)
    except RuntimeError as exc:
        LOG.warning("planning failed: %s", exc)
        reply = ""
    ctx.steps = parse_steps(reply) or [ctx.task[:200]]
    ctx.step_idx, ctx.step_results = 0, []
    yield _event("plan", steps=ctx.steps)
    yield from _start_step(ctx)


def _start_step(ctx: AgentCtx) -> Iterator[bytes]:
    n, step = ctx.step_idx, ctx.steps[ctx.step_idx]
    budget = plan(ctx.model, _window(ctx))
    parts = [ctx.base_system]
    reference: list[str] = []
    if ctx.project:
        parts.append(f"Project notes ({ctx.project}):\n" + fit(notes.get(Path(ctx.data_dir), ctx.project)["text"],
                                                              budget.chars("notes")))
        try:
            chunks = code_index.search(Path(ctx.data_dir), ctx.ollama_url, ctx.project, f"{step} {ctx.task}",
                                       budget.chars("refs"))
        except (RuntimeError, OSError) as exc:
            LOG.warning("code search failed: %s", exc)
            chunks = []
        if chunks:
            reference.append(code_index.format_chunks(chunks))
    done = "\n".join(f"{i + 1}. {ctx.steps[i]} -> {r}" for i, r in enumerate(ctx.step_results)) or "nothing yet"
    user = (f"Overall task: {ctx.task}\nDone so far:\n{done}\n\nNow do ONLY step {n + 1} of {len(ctx.steps)}: "
            f"{step}\nWhen this step is done, reply with one short line saying what you did or found.")
    user = with_reference(user, [*reference, ctx.live])
    ctx.messages = [{"role": "system", "content": "\n\n".join(parts)}, {"role": "user", "content": user}]
    ctx.step = 0
    heading = f"{chr(10) * 2 if ctx.text else ''}**Step {n + 1}/{len(ctx.steps)}: {step}**\n\n"
    ctx.text += heading
    ctx.step_text_at = len(ctx.text)
    yield _event("progress", index=n, total=len(ctx.steps), status="running", step=step)
    yield _event("token", t=heading)


def _finish_step(ctx: AgentCtx) -> list[bytes]:
    result = " ".join(ctx.text[ctx.step_text_at :].split())[-STEP_RESULT_CHARS:] or "(no reply)"
    ctx.step_results.append(result)
    events = [_event("progress", index=ctx.step_idx, total=len(ctx.steps), status="done", step=ctx.steps[ctx.step_idx],
                     result=result)]
    ctx.step_idx += 1
    if ctx.step_idx < len(ctx.steps):
        events.extend(_start_step(ctx))
    return events


def save_final(ctx: AgentCtx) -> None:
    raw = ctx.text.strip() or "_(no reply)_"
    text = raw if raw == "_(no reply)_" else toolparse.saved_reply(raw)
    with connect(ctx.db_path) as conn:
        t = now()
        conn.execute(
            "INSERT INTO messages(conversation_id, role, content, thinking, sources, model, created_at) "
            "VALUES (?, 'assistant', ?, ?, ?, ?, ?)",
            (ctx.conversation_id, text, ctx.thinking, json.dumps(ctx.sources, ensure_ascii=False), ctx.model, t),
        )
        conn.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (t, ctx.conversation_id))
        taskstate.update_after_turn(conn, ctx.conversation_id, ctx.question, text)


def _check_again(
    ctx: AgentCtx, action_id: int, card: dict[str, Any], before: dict[str, Any] | None, target_id: int, edited: bool,
) -> Generator[bytes, None, bool]:
    """Practise again right before the real run. True when the user has to look again: the files are other ones."""
    if not edited and (before is None or before["state"] == practice.CANNOT):
        return False  # the user has said to run it as it is
    spec, _secret, _err = load_target(ctx, target_id, "command")
    if spec is None:
        return False  # execute_action says why
    after = yield from _rehearse(ctx, spec, card["command"])
    if after is None or (after["state"] == practice.CLEAR if edited else practice.same(before or after, after)):
        return False
    if not edited:
        after["since"] = practice.SINCE
    yield from _ask_first(ctx, action_id, {**card, "practice": after})
    return True


def resume(ctx: AgentCtx, action_id: int, run: bool, command: str = "", wish: str | None = None) -> Iterator[bytes]:
    """Continue a paused turn after Approve, Run edited, or Deny. wish: send it back to the model to be changed."""
    with connect(ctx.db_path) as conn:
        row = conn.execute(
            "SELECT target_name, command, reason, risk, risk_reasons, context, kind, diff, target_id, payload "
            "FROM actions WHERE id = ?",
            (action_id,),
        ).fetchone()
    from_context(ctx, row["context"])
    shown = str(row["command"])
    is_command = str(row["kind"] or "command") == "command"
    seen = practice.of(row["payload"]) if is_command else None
    if run and command.strip() and is_command:
        shown = _apply_edit(ctx, action_id, command, int(row["target_id"] or 0))
    card = {"id": action_id, "target": row["target_name"], "command": shown, "reason": row["reason"],
            "risk": row["risk"], "risk_reasons": [r for r in row["risk_reasons"].split("; ") if r],
            "kind": row["kind"], "diff": row["diff"]}
    tool_name = {"write_file": "write_file", "printer": "printer", "notes": "update_notes"}.get(
        str(row["kind"]), "run_command")
    if run and is_command:
        try:
            edited = bool(command.strip())
            wait = yield from _check_again(ctx, action_id, card, seen, int(row["target_id"] or 0), edited)
        except Cancelled:
            run, wait = False, False
        if wait:
            yield _event("paused")
            return
    if run:
        result, for_model = execute_action(ctx, action_id, "confirmed")
        if is_command:
            _keep_approved(ctx, f"{row['target_name']}|{shown}", result, for_model)
        yield _event("action", action={**card, **result, "mode": "confirmed"})
    else:
        finish(ctx, action_id, "cancelled", "none", None, "")
        for_model = CANCELLED if wish is None or seen is None else practice.SENT_BACK
        yield _event("action", action={**card, "status": "cancelled", "exit_code": None, "output": ""})
    ctx.messages.append({"role": "tool", "tool_name": tool_name, "content": for_model})
    if for_model == practice.SENT_BACK and seen:  # as a message: after a tool result a small model only talks about it
        ctx.messages.append({"role": "user", "content": practice.note(seen, wish or "")})
    yield from run_agent(ctx)


def _apply_edit(ctx: AgentCtx, action_id: int, command: str, target_id: int) -> str:
    text = command.strip()
    if not text or "\x00" in text or len(text) > config.MAX_COMMAND_CHARS:
        raise ValueError("invalid edited command")
    secrets = _held_secrets(ctx, None)
    if credmem.contains_secret(text, secrets):
        raise ValueError("that command contains a password; take it out")
    spec, _secret, err = load_target(ctx, target_id, "command")
    if spec is None:
        raise ValueError(err or "target is missing")
    risk = classify(text, spec.os, target_home(spec))
    with connect(ctx.db_path) as conn:
        conn.execute(
            "UPDATE actions SET command = ?, risk = ?, risk_reasons = ? WHERE id = ?",
            (text, risk.level, "; ".join(risk.reasons), action_id),
        )
    return text
