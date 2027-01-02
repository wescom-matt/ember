"""Investigate loop: the model proposes one command, the user approves it, Ember runs it.

Small models get one JSON object per step, a short error when that object is bad,
and a hard step limit. Passwords are read from memory and scrubbed before anything
is saved or sent back to the model.
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
from collections.abc import Generator, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ember import config, credmem, ollama, practice
from ember.chat import _event
from ember.db import audit, connect, now
from ember.gate import Cancelled, check_cancel
from ember.invest_classify import (
    CATEGORY_LABEL,
    PRIVILEGED,
    WRITE,
    Verdict,
    allowed,
    block_reason,
    classify,
    sudo_inner,
    timeout_for,
)
from ember.invest_db import load_flags, load_fp, load_key, save_fp, set_warned
from ember.invest_run import perform
from ember.memory import for_conversation
from ember.prompts import SURVIVAL_PROMPT
from ember.runner import RunResult, cap
from ember.vault import Vault, VaultError

LOG = logging.getLogger("ember.investigate")

PROMPT = (
    "You investigate a computer for the user. Reply with ONE JSON object and nothing else.\n"
    '{"action":"run","command":"lsblk -f","target":"local","reason":"list disks"}\n'
    '{"action":"run","command":"nmap -sn 192.168.1.0/24","target":"ssh","host":"192.168.1.177",'
    '"user":"matt","port":22,"reason":"scan the LAN"}\n'
    '{"action":"report","report":"what you found and what to fix"}\n'
    '{"action":"need_password","reason":"SSH login"}\n'
    '{"action":"need_sudo","reason":"read a protected file"}\n'
    "Rules:\n"
    "- One simple command per step. Read the result before the next command.\n"
    "- This computer is target local. For USB disks use lsblk -f, udevadm info, dmesg, and findmnt.\n"
    "- Mount a USB disk only with udisksctl mount -b /dev/sdX1, and only when write mode is on.\n"
    "- Another computer is target ssh. Put host and user in the JSON. The command runs there. "
    "Do not type ssh, and never type a password.\n"
    "- If SSH host, user, or login is missing, ask the user for those details.\n"
    "- For nmap use nmap -sn or nmap -sT. Do not use nmap -sS.\n"
    "- Looking and network scans work when write mode is off. "
    "Mounting, writing, installing, and sudo need write mode on.\n"
    "- If a result says blocked, tell the user what to turn on, or pick a read-only command.\n"
    "- When you have enough, use action report. Do not invent command output.\n"
)
STEP_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "action": {"type": "string"},
        "command": {"type": "string"},
        "target": {"type": "string"},
        "host": {"type": "string"},
        "user": {"type": "string"},
        "port": {"type": "integer"},
        "reason": {"type": "string"},
        "report": {"type": "string"},
    },
    "required": ["action"],
}
_HOST_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._:-]{0,251}[A-Za-z0-9])?$")
_USER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9._-]{0,31}$")
_ACTIONS = frozenset({"run", "report", "need_password", "need_sudo"})
SSH_ASK = (
    "I need a way to log in to {where}. An SSH key is safer: click Make an SSH key and put the public key "
    "on that computer. Or type the password in the chat as: password: (your password). "
    "Ember will warn you the first time and will not save it."
)
SUDO_ASK = (
    "That needs sudo on {where}. Turn on Allow changes if it is off, then type: "
    "sudo password: (your password). Ember will warn you the first time and will not save it."
)


@dataclass
class InvestState:
    db_path: Path
    ollama_url: str
    vault: Vault
    user_id: int
    conv_id: int
    after_id: int
    model: str
    goal: str
    step: int = 0
    notes: list[str] = field(default_factory=list)
    bad_json: int = 0

    def __repr__(self) -> str:
        return f"InvestState(conv={self.conv_id}, step={self.step}, notes={len(self.notes)})"


@dataclass(frozen=True)
class Step:
    action: str
    command: str = ""
    target: str = "local"
    host: str = ""
    user: str = ""
    port: int = 22
    reason: str = ""
    report: str = ""
    error: str = ""


@dataclass(frozen=True)
class Plan:
    target: str
    host: str
    user: str
    port: int
    via_sudo: bool
    category: str
    where: str


@dataclass
class Live:
    write_mode: bool
    auto: frozenset[str]
    ssh_password: str
    sudo_password: str
    private_key: str

    def __repr__(self) -> str:
        return (
            f"Live(write_mode={self.write_mode}, auto={sorted(self.auto)}, "
            f"ssh={bool(self.ssh_password)}, sudo={bool(self.sudo_password)}, key={bool(self.private_key)})"
        )


def _secrets(live: Live) -> list[str]:
    return credmem.secret_values(live.ssh_password, live.sudo_password)


def _host_ok(host: str) -> bool:
    return bool(host) and ".." not in host and bool(_HOST_RE.match(host))


def _port(value: object) -> int:
    if value is None or value == "":
        return 22
    if isinstance(value, bool | float):
        return 0
    if isinstance(value, int) and 1 <= value <= 65535:
        return value
    if isinstance(value, str) and value.isdigit():
        number = int(value)
        return number if 1 <= number <= 65535 else 0
    return 0


def _where(target: str, user: str, host: str, port: int) -> str:
    if target != "ssh":
        return "this computer"
    return f"{user}@{host}" if port == 22 else f"{user}@{host}:{port}"


def parse_step(text: str) -> Step:
    """Read one model reply. ``error`` is set when it is not a usable action."""
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = raw.strip("`")
        if raw.lower().startswith("json"):
            raw = raw[4:]
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end <= start:
        return Step("", error="reply was not JSON")
    try:
        data = json.loads(raw[start:end + 1])
    except json.JSONDecodeError:
        return Step("", error="reply was not valid JSON")
    if not isinstance(data, dict):
        return Step("", error="reply was not a JSON object")
    action = str(data.get("action") or "").strip()
    if action not in _ACTIONS:
        return Step("", error="action must be run, report, need_password, or need_sudo")
    return _step_from(action, data)


def _step_from(action: str, data: dict[str, Any]) -> Step:
    reason = str(data.get("reason") or "").strip()[:300]
    report = str(data.get("report") or "").strip()[:8_000]
    if action != "run":
        return Step(action, reason=reason, report=report)
    command = str(data.get("command") or "").strip()
    target = str(data.get("target") or "local").strip()
    if target not in ("local", "ssh"):
        return Step("", error="target must be local or ssh")
    host = str(data.get("host") or "").strip()
    user = str(data.get("user") or "").strip()
    port = _port(data.get("port"))
    if not command or "\x00" in command or len(command) > config.MAX_COMMAND_CHARS:
        return Step("", error="invalid command")
    if target == "ssh" and (not _host_ok(host) or not _USER_RE.match(user) or port == 0):
        return Step("", error="ssh needs a host, a user, and a port")
    return Step(action, command, target, host, user, port, reason, report)


def _load_live(state: InvestState) -> Live:
    ssh_password, sudo_password = credmem.snapshot(state.user_id, state.conv_id)
    with connect(state.db_path) as conn:
        flags = load_flags(conn, state.conv_id)
        _public, private = load_key(conn, state.vault, state.user_id)
    return Live(flags.write_mode, flags.auto, ssh_password, sudo_password, private)


def _history(state: InvestState, secrets: list[str]) -> str:
    with connect(state.db_path) as conn:
        rows = conn.execute(
            "SELECT role, content FROM messages WHERE conversation_id = ? ORDER BY id DESC LIMIT 6",
            (state.conv_id,),
        ).fetchall()
    lines = []
    for row in reversed(list(rows)):
        text = credmem.scrub(str(row["content"]), secrets).replace("\n", " ")[:500]
        lines.append(f"{row['role']}: {text}")
    return "\n".join(lines)[:3500]


def _messages(state: InvestState, live: Live) -> list[dict[str, str]]:
    secrets = _secrets(live)
    notes = "\n\n".join(state.notes[-config.INVEST_MAX_NOTES:])
    user = f"Conversation:\n{_history(state, secrets)}"
    if notes:
        user += f"\n\nResults so far:\n{notes}"
    user += "\n\nReply with one JSON object."
    return [
        {"role": "system", "content": _invest_system(state, live)},
        {"role": "user", "content": credmem.scrub(user, secrets)[:12_000]},
    ]


def _survival_on(state: InvestState) -> bool:
    with connect(state.db_path) as conn:
        row = conn.execute("SELECT survival FROM conversations WHERE id = ?", (state.conv_id,)).fetchone()
    return bool(row is not None and int(row["survival"] or 0))


def _invest_system(state: InvestState, live: Live) -> str:
    base = PROMPT + _status(live)
    with connect(state.db_path) as conn:
        facts = for_conversation(conn, state.conv_id)
    if facts:
        base = f"{base}\n{facts}"
    if _survival_on(state):
        return f"{SURVIVAL_PROMPT}\n{base}\nStill reply with one JSON object only."
    return base


def _status(live: Live) -> str:
    key = "ready" if live.private_key else "not created"
    ssh = "available" if live.ssh_password else "not provided"
    sudo = "available" if live.sudo_password else "not provided"
    mode = "on" if live.write_mode else "off"
    return f"\nWrite mode: {mode}.\nSSH key: {key}.\nSSH password: {ssh}.\nsudo password: {sudo}."


def _add_note(state: InvestState, text: str, secrets: list[str]) -> None:
    state.notes.append(credmem.scrub(text, secrets)[: config.INVEST_NOTE_CHARS])
    if len(state.notes) > config.INVEST_MAX_NOTES:
        del state.notes[: len(state.notes) - config.INVEST_MAX_NOTES]


def _context(state: InvestState) -> str:
    notes = list(state.notes[-config.INVEST_MAX_NOTES:])
    data = {"goal": state.goal[:4000], "model": state.model, "step": state.step, "notes": notes}
    raw = json.dumps(data, ensure_ascii=False)
    while notes and len(raw) > config.MAX_CONTEXT_CHARS:
        notes.pop(0)
        data["notes"] = notes
        raw = json.dumps(data, ensure_ascii=False)
    return raw


def _plan(step: Step, verdict: Verdict) -> Plan:
    return Plan(
        step.target, step.host, step.user, step.port, verdict.via_sudo, verdict.category,
        _where(step.target, step.user, step.host, step.port),
    )


def _payload(plan: Plan) -> str:
    return json.dumps({
        "target": plan.target, "host": plan.host, "user": plan.user, "port": plan.port,
        "via_sudo": plan.via_sudo, "category": plan.category,
    })


def _card(action_id: int, plan: Plan, command: str, reason: str, status: str, mode: str,
          output: str = "", exit_code: int | None = None, seen: dict[str, Any] | None = None) -> dict[str, Any]:
    risky = plan.category in (WRITE, PRIVILEGED)
    return {
        **({"practice": seen} if seen else {}),
        "id": action_id, "target": plan.where, "command": command, "reason": reason,
        "risk": "risky" if risky else "safe", "risk_reasons": [CATEGORY_LABEL.get(plan.category, plan.category)],
        "kind": "investigate", "status": status, "mode": mode, "output": output, "exit_code": exit_code, "diff": "",
    }


def _insert(
    state: InvestState, plan: Plan, command: str, reason: str, status: str, mode: str,
    output: str, exit_code: int | None, context: str, secrets: list[str],
) -> int:
    clean_cmd = credmem.scrub(command, secrets)[: config.MAX_COMMAND_CHARS]
    clean_out = cap(credmem.scrub(output, secrets), config.MAX_OUTPUT_STORE)
    done = None if status == "pending" else now()
    with connect(state.db_path) as conn:
        cur = conn.execute(
            "INSERT INTO actions(conversation_id, after_message_id, user_id, target_id, target_name, command, "
            "reason, risk, risk_reasons, status, mode, kind, payload, diff, output, exit_code, context, "
            "created_at, finished_at) VALUES (?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, 'investigate', ?, '', ?, ?, ?, ?, ?)",
            (state.conv_id, state.after_id, state.user_id, plan.where, clean_cmd, reason[:300],
             "risky" if plan.category in (WRITE, PRIVILEGED) else "safe",
             CATEGORY_LABEL.get(plan.category, plan.category), status, mode, _payload(plan), clean_out, exit_code,
             context, now(), done),
        )
        conn.execute("DELETE FROM actions WHERE id <= (SELECT MAX(id) FROM actions) - ?", (20_000,))
        audit(conn, state.user_id, "invest_cmd", f"{status} {plan.category} {plan.where} {clean_cmd[:80]}")
        return int(cur.lastrowid or 0)


def _update(state: InvestState, action_id: int, status: str, mode: str, output: str, exit_code: int | None,
            secrets: list[str], command: str, category: str, where: str) -> None:
    clean_out = cap(credmem.scrub(output, secrets), config.MAX_OUTPUT_STORE)
    with connect(state.db_path) as conn:
        conn.execute(
            "UPDATE actions SET status = ?, mode = ?, exit_code = ?, output = ?, context = '', finished_at = ? "
            "WHERE id = ?",
            (status, mode, exit_code, clean_out, now(), action_id),
        )
        audit(conn, state.user_id, "invest_cmd", f"{status} {category} {where} {credmem.scrub(command, secrets)[:80]}")


def _save_reply(state: InvestState, text: str) -> None:
    with connect(state.db_path) as conn:
        stamp = now()
        conn.execute(
            "INSERT INTO messages(conversation_id, role, content, thinking, sources, model, created_at) "
            "VALUES (?, 'assistant', ?, '', '[]', ?, ?)",
            (state.conv_id, text, state.model, stamp),
        )
        conn.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (stamp, state.conv_id))


def _tokens(text: str) -> Iterator[bytes]:
    for start in range(0, len(text), 400):
        yield _event("token", t=text[start:start + 400])


def _finish_text(state: InvestState, text: str) -> Iterator[bytes]:
    live = _load_live(state)
    clean = credmem.scrub(text, _secrets(live)).strip()[: config.MAX_REPLY_CHARS] or "Done."
    yield from _tokens(clean)
    _save_reply(state, clean)
    yield _event("done")


def _limit_text(state: InvestState) -> str:
    if not state.notes:
        return "I stopped after the step limit before running anything. Ask again with a smaller question."
    lines = "\n".join(f"- {note.split(chr(10), 1)[0][:180]}" for note in state.notes[-config.INVEST_MAX_NOTES:])
    return f"I stopped after {config.INVEST_MAX_STEPS} steps.\n{lines}"


def _store_user(state_bits: dict[str, Any], content: str) -> tuple[int, str, str]:
    """Insert the redacted user message. Returns (message id, stored text, new title or '')."""
    stored = content[: config.MAX_MESSAGE_CHARS]
    with connect(state_bits["db_path"], write=True) as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM messages WHERE conversation_id = ?", (state_bits["conv_id"],),
        ).fetchone()
        if count is None or int(count[0]) >= config.MAX_MESSAGES_PER_CONVERSATION - 1:
            raise ValueError("this chat is full")
        conn.execute(
            "UPDATE actions SET status = 'expired', context = '' WHERE conversation_id = ? AND status = 'pending'",
            (state_bits["conv_id"],),
        )
        stamp = now()
        cur = conn.execute(
            "INSERT INTO messages(conversation_id, role, content, model, created_at) VALUES (?, 'user', ?, ?, ?)",
            (state_bits["conv_id"], stored, state_bits["model"], stamp),
        )
        row = conn.execute("SELECT title FROM conversations WHERE id = ?", (state_bits["conv_id"],)).fetchone()
        title = str(row["title"]) if row else "New chat"
        new_title = ""
        if title == "New chat":
            new_title = " ".join(stored.split())[:60] or "New chat"
            title = new_title
        conn.execute(
            "UPDATE conversations SET title = ?, model = ?, invest_on = 1, updated_at = ? WHERE id = ?",
            (title, state_bits["model"], stamp, state_bits["conv_id"]),
        )
        return int(cur.lastrowid or 0), stored, new_title


def _dummy_state(bits: dict[str, Any]) -> InvestState:
    return InvestState(
        bits["db_path"], bits["ollama_url"], bits["vault"], bits["user_id"], bits["conv_id"], 0, bits["model"], "",
    )


def _open_goal(bits: dict[str, Any]) -> tuple[str, bool, str]:
    """Return (text to store, refused, warning). Refused turns do not call the model."""
    scanned = credmem.scan(bits["raw"])
    held_ssh, held_sudo = credmem.snapshot(bits["user_id"], bits["conv_id"])
    text = credmem.scrub(scanned.redacted, credmem.secret_values(held_ssh, held_sudo))
    with connect(bits["db_path"]) as conn:
        flags = load_flags(conn, bits["conv_id"])
        if scanned.private_key:
            if scanned.found:
                set_warned(conn, bits["conv_id"])
            audit(conn, bits["user_id"], "invest_cred_refused", "private key pasted in chat")
            return text, True, credmem.KEY_WARNING
        if scanned.found and not flags.warned:
            set_warned(conn, bits["conv_id"])
            audit(conn, bits["user_id"], "invest_cred_refused", "password offered and refused")
            return text, True, credmem.CRED_WARNING
        if scanned.found:
            credmem.remember(bits["user_id"], bits["conv_id"], scanned.ssh_password, scanned.sudo_password)
            kind = "sudo" if scanned.sudo_password and not scanned.ssh_password else "ssh"
            if scanned.ssh_password and scanned.sudo_password:
                kind = "ssh,sudo"
            audit(conn, bits["user_id"], "invest_cred_accepted", kind)
    return text, False, ""


def _all_secrets(live: Live) -> list[str]:
    values = _secrets(live)
    if live.private_key and live.private_key not in values:
        values.append(live.private_key)
    return values


def _blocked(
    state: InvestState, live: Live, plan: Plan, command: str, reason: str, why: str, action_id: int = 0,
) -> Iterator[bytes]:
    secrets = _all_secrets(live)
    if action_id:
        _update(state, action_id, "blocked", "none", why, None, secrets, command, plan.category, plan.where)
    else:
        action_id = _insert(state, plan, command, reason, "blocked", "none", why, None, "", secrets)
    clean = credmem.scrub(command, secrets)
    yield _event("action", action=_card(action_id, plan, clean, reason, "blocked", "none", why))
    _add_note(state, f"$ {clean}\nblocked: {why}", secrets)


def _rehearse(
    state: InvestState, live: Live, plan: Plan, command: str,
) -> Generator[bytes, None, dict[str, Any] | None]:
    """A practice run of a script or of a command that can take files away. None when there is nothing to practise."""
    ask = practice.look(command, "linux")
    if not ask.needed:
        return None
    yield _event("status", text=practice.STATUS, busy=True)
    fingerprint = ""
    if plan.target == "ssh":
        with connect(state.db_path) as conn:
            fingerprint = load_fp(conn, state.user_id, plan.host, plan.port)

    def runner(line: str, seconds: int) -> RunResult:
        return perform(
            line, target=plan.target, host=plan.host, user=plan.user, port=plan.port, via_sudo=False,
            sudo_password=live.sudo_password, ssh_password=live.ssh_password, private_key=live.private_key,
            fingerprint=fingerprint, timeout_sec=seconds,
        )

    seen = practice.run(command, ask, plan.target != "ssh", runner, state.goal)
    check_cancel()
    return seen


def _queue(state: InvestState, live: Live, plan: Plan, command: str, reason: str, seen: dict[str, Any] | None = None,
           action_id: int = 0) -> Iterator[bytes]:
    """Show the card and wait for the user. action_id: a card that is already there."""
    secrets = _all_secrets(live)
    clean = credmem.scrub(command, secrets)
    action_id = action_id or _insert(state, plan, clean, reason, "pending", "none", "", None, "", secrets)
    kept = json.dumps({**json.loads(_payload(plan)), **({"practice": seen} if seen else {})})
    with connect(state.db_path) as conn:
        conn.execute("UPDATE actions SET context = ?, payload = ?, status = 'pending', mode = 'none' WHERE id = ?",
                     (_context(state), kept, action_id))
    yield _event("confirm", action=_card(action_id, plan, clean, reason, "pending", "none", seen=seen))
    yield _event("paused")


def _auth_stop(plan: Plan, live: Live, command: str) -> str:
    if plan.target == "ssh" and not live.private_key and not live.ssh_password:
        return f"I was going to run: {command}\n\n" + SSH_ASK.format(where=plan.where)
    if plan.via_sudo and not live.sudo_password:
        return f"I was going to run: {command}\n\n" + SUDO_ASK.format(where=plan.where)
    return ""


def refuse_reason(verdict: Verdict, command: str, write_mode: bool) -> str:
    why = block_reason(verdict, write_mode)
    if not why and verdict.via_sudo:
        _inner, err = sudo_inner(command)
        why = err
    if not why and verdict.category == PRIVILEGED and not verdict.via_sudo:
        why = "Ember will not run that. Use one sudo command."
    return why


def _execute(
    state: InvestState, live: Live, plan: Plan, command: str, reason: str, action_id: int, mode: str,
) -> Iterator[bytes]:
    secrets = _all_secrets(live)
    fingerprint = ""
    if plan.target == "ssh":
        with connect(state.db_path) as conn:
            fingerprint = load_fp(conn, state.user_id, plan.host, plan.port)
    result = perform(
        command, target=plan.target, host=plan.host, user=plan.user, port=plan.port, via_sudo=plan.via_sudo,
        sudo_password=live.sudo_password, ssh_password=live.ssh_password, private_key=live.private_key,
        fingerprint=fingerprint, timeout_sec=timeout_for(plan.category),
    )
    if result.new_fingerprint and plan.target == "ssh":
        with connect(state.db_path) as conn:
            save_fp(conn, state.user_id, plan.host, plan.port, result.new_fingerprint)
    output = result.output
    if result.error:
        output = f"{output}\n{result.error}" if output else result.error
    status = "ran" if result.exit_code is not None else "failed"
    if action_id:
        _update(state, action_id, status, mode, output, result.exit_code, secrets, command, plan.category, plan.where)
    else:
        action_id = _insert(state, plan, command, reason, status, mode, output, result.exit_code, "", secrets)
    clean = credmem.scrub(command, secrets)
    shown = cap(credmem.scrub(output, secrets), config.MAX_OUTPUT_STORE)
    yield _event("action", action=_card(action_id, plan, clean, reason, status, mode, shown, result.exit_code))
    code = "none" if result.exit_code is None else str(result.exit_code)
    _add_note(state, f"$ {clean}\nexit: {code}\n{shown[:config.INVEST_NOTE_CHARS]}", secrets)


def _handle_run(state: InvestState, live: Live, step: Step) -> Generator[bytes, None, str]:
    verdict = classify(step.command)
    plan = _plan(step, verdict)
    label = CATEGORY_LABEL.get(verdict.category, verdict.category)
    reason = f"{label}: {step.reason or verdict.reason}"[:300]
    why = refuse_reason(verdict, step.command, live.write_mode)
    secrets = _all_secrets(live)
    if not why and credmem.contains_secret(step.command, secrets):
        why = "the command contained a password"
    if why:
        yield from _blocked(state, live, plan, step.command, reason, why)
        return "continue"
    ask = _auth_stop(plan, live, step.command)
    if ask:
        yield from _finish_text(state, ask)
        return "stop"
    seen = yield from _rehearse(state, live, plan, step.command)
    clear = seen is None or seen["state"] == practice.CLEAR
    if clear and plan.category in live.auto and allowed(verdict, live.write_mode):
        yield from _execute(state, live, plan, step.command, reason, 0, "auto")
        return "continue"
    yield from _queue(state, live, plan, step.command, reason, seen)
    return "pause"


def _loop(state: InvestState) -> Iterator[bytes]:
    while state.step < config.INVEST_MAX_STEPS:
        check_cancel()
        state.step += 1
        text = ollama.wait_status(state.ollama_url, state.model, "Working…")
        yield _event("status", text=text, busy=True)
        live = _load_live(state)
        try:
            raw = ollama.complete(state.ollama_url, state.model, _messages(state, live), 700, STEP_SCHEMA)
        except RuntimeError as exc:
            LOG.warning("invest model call failed: %s", credmem.scrub(str(exc)[:200], _all_secrets(live)))
            yield from _finish_text(state, "The model could not answer. Check that Ollama is running.")
            return
        step = parse_step(credmem.scrub(raw, _all_secrets(live)))
        if step.error:
            state.bad_json += 1
            if state.bad_json >= 2:
                yield from _finish_text(
                    state, "The model did not return a command I could read. Try a shorter request.",
                )
                return
            _add_note(state, "error: reply was not a JSON action. Reply with one JSON object only.", _all_secrets(live))
            continue
        state.bad_json = 0
        if step.action == "report":
            yield from _finish_text(state, step.report or "Done.")
            return
        if step.action in ("need_password", "need_sudo"):
            if (yield from _need_secret(state, live, step)) != "continue":
                return
            continue
        outcome = yield from _handle_run(state, live, step)
        if outcome != "continue":
            return
    yield from _finish_text(state, _limit_text(state))


def _need_secret(state: InvestState, live: Live, step: Step) -> Generator[bytes, None, str]:
    """Ask for a missing secret, or tell the model it is already available."""
    have = live.sudo_password if step.action == "need_sudo" else (live.ssh_password or live.private_key)
    if have:
        which = "sudo password" if step.action == "need_sudo" else "SSH login"
        _add_note(state, f"{which} is already available. Propose the command. Do not ask again.", _all_secrets(live))
        return "continue"
    where = "this computer" if step.action == "need_sudo" else "that computer"
    text = SUDO_ASK.format(where=where) if step.action == "need_sudo" else SSH_ASK.format(where=where)
    if step.reason:
        text = f"{step.reason}\n\n{text}"
    yield from _finish_text(state, text)
    return "stop"


def _start_body(bits: dict[str, Any]) -> Iterator[bytes]:
    text, refused, warning = _open_goal(bits)
    after_id, stored, title = _store_user(bits, text)
    if stored != bits["raw"]:
        yield _event("redact_user", content=stored)
    if title:
        yield _event("title", title=title)
    if refused:
        clean = credmem.scrub(warning, [])
        yield from _tokens(clean)
        _save_reply(_dummy_state(bits), clean)
        yield _event("done")
        return
    state = InvestState(
        bits["db_path"], bits["ollama_url"], bits["vault"], bits["user_id"], bits["conv_id"], after_id,
        bits["model"], stored[:4000],
    )
    yield from _loop(state)


def start_invest(
    db_path: Path, ollama_url: str, vault: Vault, user_id: int, conv_id: int, model: str, content: str,
) -> Iterator[bytes]:
    """Stream one Investigate turn. Passwords in ``content`` are removed before they are stored."""
    bits = {
        "db_path": db_path, "ollama_url": ollama_url, "vault": vault, "user_id": user_id,
        "conv_id": conv_id, "model": model, "raw": content,
    }
    try:
        yield from _start_body(bits)
    except Cancelled:
        LOG.info("invest turn stopped")
        yield _event("notice", text="Stopped.")
        yield _event("done")
    except (OSError, sqlite3.Error, VaultError, RuntimeError, ValueError):
        LOG.warning("invest turn failed")
        yield _event("error", message="Investigate stopped because of an error.")


def continue_after(
    state: InvestState, action_id: int, run: bool, command: str, plan: Plan, before: dict[str, Any] | None = None,
    edited: bool = False, wish: str | None = None,
) -> Iterator[bytes]:
    """Continue after Approve, Run edited, or Deny. before: its practice run; wish: how the model is to change it."""
    try:
        if not run and wish is not None and before is not None:
            _add_note(state, practice.note(before, wish, tools=False), _all_secrets(_load_live(state)))
        yield from _after(state, action_id, run, command, plan, before, edited)
    except Cancelled:
        LOG.info("invest resume stopped")
        with connect(state.db_path) as conn:  # stopped in the second practice run: the command never ran
            conn.execute("UPDATE actions SET status = 'cancelled', context = '' WHERE id = ? AND status = 'pending' "
                         "AND mode = 'confirmed'", (action_id,))
        yield _event("notice", text="Stopped.")
        yield _event("done")
    except (OSError, sqlite3.Error, VaultError, RuntimeError, ValueError):
        LOG.warning("invest resume failed")
        yield _event("error", message="Investigate stopped because of an error.")


def _look_again(
    state: InvestState, live: Live, plan: Plan, command: str, before: dict[str, Any] | None, edited: bool,
) -> Generator[bytes, None, dict[str, Any] | None]:
    """Practise again right before the real run. The new list when the user has to look again."""
    if not edited and (before is None or before["state"] == practice.CANNOT):
        return None  # the user has said to run it as it is
    after = yield from _rehearse(state, live, plan, command)
    if after is None or (after["state"] == practice.CLEAR if edited else practice.same(before or after, after)):
        return None
    return after if edited else {**after, "since": practice.SINCE}


def _after(state: InvestState, action_id: int, run: bool, command: str, plan: Plan,
           before: dict[str, Any] | None, edited: bool) -> Iterator[bytes]:
    live = _load_live(state)
    secrets = _all_secrets(live)
    if not run:
        _update(state, action_id, "cancelled", "none", "", None, secrets, command, plan.category, plan.where)
        yield _event("action", action=_card(action_id, plan, credmem.scrub(command, secrets), "", "cancelled", "none"))
        if not any(practice.SENT_BACK in n for n in state.notes[-1:]):
            _add_note(state, f"The user denied this command: {command}. Do not retry it.", secrets)
        yield from _loop(state)
        return
    verdict = classify(command)
    plan = Plan(plan.target, plan.host, plan.user, plan.port, verdict.via_sudo, verdict.category, plan.where)
    why = refuse_reason(verdict, command, live.write_mode)
    if not why and credmem.contains_secret(command, secrets):
        why = "the command contained a password"
    if why:
        yield from _blocked(state, live, plan, command, "", why, action_id)
        yield from _loop(state)
        return
    reason = CATEGORY_LABEL.get(verdict.category, verdict.category)
    seen = yield from _look_again(state, live, plan, command, before, edited)
    if seen:
        yield from _queue(state, live, plan, command, reason, seen, action_id)
        return
    yield from _execute(state, live, plan, command, reason, action_id, "confirmed")
    yield from _loop(state)


def state_from(
    raw: str, db_path: Path, ollama_url: str, vault: Vault, user_id: int, conv_id: int, after_id: int, model: str,
) -> InvestState:
    try:
        data = json.loads(raw or "{}")
    except json.JSONDecodeError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    notes = [str(item)[: config.INVEST_NOTE_CHARS] for item in list(data.get("notes") or [])[: config.INVEST_MAX_NOTES]]
    try:
        step = int(data.get("step") or 0)
    except (TypeError, ValueError):
        step = 0
    return InvestState(
        db_path, ollama_url, vault, user_id, conv_id, after_id, str(data.get("model") or model)[:100],
        str(data.get("goal") or "")[:4000], step, notes,
    )


def plan_from(payload: str, where: str) -> Plan | None:
    try:
        data = json.loads(payload or "{}")
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict) or str(data.get("target") or "local") not in ("local", "ssh"):
        return None
    try:
        port = int(data.get("port") or 22)
    except (TypeError, ValueError):
        return None
    if port < 1 or port > 65535:
        return None
    return Plan(
        str(data.get("target") or "local"), str(data.get("host") or ""), str(data.get("user") or ""), port,
        bool(data.get("via_sudo")), str(data.get("category") or WRITE), where,
    )
