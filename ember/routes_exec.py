"""Phase 2 HTTP routes: targets, credentials, master switch, confirm/cancel, audit."""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ember import (
    calc,
    config,
    devchat,
    errands,
    fieldcare,
    followup,
    hostpick,
    lookback,
    machines,
    memory,
    netfacts,
    offers,
    ollama,
    practice,
    printer,
    projects,
    records,
    roles,
    skills,
    survival,
    targets,
    taskstate,
    tools,
    typed,
)
from ember.agent import (
    WANTED_OUTPUT,
    AgentCtx,
    begin_small_steps,
    resume,
    run_agent,
    tool_prompt,
    wants_output,
)
from ember.budget import fit, plan, scale
from ember.chat import (
    Turn,
    _chunk_ref,
    _event,
    _retrieve,
    about_machines,
    attach_and_strip,
    kb_query_for,
    on_the_bench,
    ready_status,
    run_turn,
    with_checked,
)
from ember.config import Settings
from ember.context import last_reply, pin_system, prepare
from ember.db import audit, connect
from ember.deps import Admin, User, _db, _own_conversation
from ember.gate import GATE
from ember.kb import KnowledgeBase
from ember.prompts import system_prompt
from ember.pump import begin_or_409, pump
from ember.runner import cap, redact, run_local, run_ssh
from ember.vault import Vault, VaultError

LOG = logging.getLogger("ember.exec")
ACTION_COLS = (
    "id, after_message_id, target_name, command, reason, risk, risk_reasons, status, mode, exit_code, output, "
    "kind, diff, created_at, duration_ms, truncated, payload"
)


class MasterIn(BaseModel):
    exec_enabled: bool


class CredentialIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    kind: str = Field(pattern="^(key|password)$")
    password: str | None = Field(default=None, max_length=config.MAX_PASSWORD)


class TargetIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    kind: str = Field(pattern="^(local|ssh|printer)$")
    host: str = Field(default="", max_length=253)
    port: int = Field(default=22, ge=1, le=65535)
    username: str = Field(default="", max_length=64)
    os: str = Field(default="linux", pattern="^(linux|windows)$")
    credential_id: int | None = None
    roles: str = Field(default="", max_length=200)


class ActiveIn(BaseModel):
    role: str = Field(pattern="^(radio|build|printer)$")
    target_id: int = Field(default=0, ge=0)


class TargetPatch(BaseModel):
    enabled: bool | None = None
    reset_fingerprint: bool = False


class DecideIn(BaseModel):
    run: bool | None = None
    decision: str = Field(default="", max_length=16)
    command: str = Field(default="", max_length=config.MAX_COMMAND_CHARS)
    wish: str = Field(default="", max_length=500)


def list_actions(conn: sqlite3.Connection, conv_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        f"SELECT {ACTION_COLS} FROM actions WHERE conversation_id = ? ORDER BY id LIMIT ?",  # noqa: S608 # nosec B608
        (conv_id, config.MAX_MESSAGES_PER_CONVERSATION),
    ).fetchall()
    out = []
    for r in rows:
        item = dict(r)
        item["target"] = item.pop("target_name")
        seen = practice.of(item.pop("payload"))
        if seen:
            item["practice"] = seen
        item["risk_reasons"] = [x for x in str(item["risk_reasons"]).split("; ") if x]
        item["truncated"] = bool(item.get("truncated"))
        item["preview_chars"] = config.OUTPUT_PREVIEW_CHARS
        out.append(item)
    return out


def _vault(request: Request) -> Vault:
    vault: Vault = request.app.state.vault
    return vault


def _fallback(turn: Turn, kb: KnowledgeBase | None, request: Request, why: str) -> Iterator[bytes]:
    settings = request.app.state.settings
    yield _event("notice", text=why)
    yield from run_turn(settings.db_path, settings.ollama_url, kb, turn)


def _tools_say(data_dir: Path, turn: Turn, skill: skills.Skill | None, tools_text: str) -> str:
    """What a chat with tools is told. The skill goes first: in a small window the end is what gets cut off."""
    said = skills.prompt(skill) + tools_text + projects.prompt_text(data_dir, turn.project) + "\n"
    if skill is None:
        said += followup.OPTIONAL_TOOLS_NOTE
    if netfacts.named_loosely(turn.question):  # "the 10 network" is not 192.168.10.0/24 until a computer says
        said += netfacts.ASK_FIRST
    if wants_output(turn.question):  # "the complete list" is the list, not "14 hosts and several others"
        said += f"\n{WANTED_OUTPUT}"
    return said


def _how_to(settings: Settings, turn: Turn, asked: str) -> tuple[skills.Skill | None, devchat.Carry]:
    """The sheet for this question, and what the chat already has going with a device."""
    if turn.lead:
        return None, devchat.Carry()
    with connect(settings.db_path) as conn:
        carry = devchat.carry(conn, settings, turn.conversation_id, turn.question)
    if carry is not None:
        return skills.named(devchat.SHEET), carry
    return skills.wanted(asked, settings.data_dir), devchat.Carry()


def _run_first(ctx: AgentCtx, carry: devchat.Carry) -> None:
    """A command that is already clear before the model starts: the one the user agreed to, or a fresh look."""
    errands.run_that(ctx)
    if carry.again and ctx.first_call is None:
        ctx.first_call = typed.call(carry.again, "The device itself has the answer, so Ember asks it.")


def start_exec_turn(
    request: Request, user_id: int, turn: Turn, kb: KnowledgeBase | None, target_id: int | None, after_id: int,
    host_pin: str = "auto", commands_on: bool = False,
) -> Iterator[bytes]:
    settings = request.app.state.settings
    with connect(_db(request)) as conn:
        allowed = tools.exec_allowed(conn, user_id)
        hosts = roles.chat_hosts(conn, turn.conversation_id)
        names = {r: _target_name(conn, tid) for r, tid in hosts.items() if tid}
        pin = host_pin or "auto"
        if target_id and pin == "auto":
            pin = str(target_id)
        picked_id, label, used = hostpick.pick(conn, pin, turn.question, target_id)
        spec = _spec_for(conn, _vault(request), picked_id)
        facts = memory.prompt_text(conn, user_id)
        pills = hostpick.pill_choices(conn)
        sheet, machine_names = machines.sheet(conn, picked_id), machines.names(conn)
        to_check = [] if turn.lead or turn.small_steps else machines.to_check(
            conn, turn.question, followup.earlier(conn, turn.conversation_id))
        asked = followup.in_full(turn.question, followup.earlier(conn, turn.conversation_id))
        if machines.is_about_one(conn, asked):  # "and the other one?" is still about the machine
            kb = None  # books about the mint plant only get in the way
    host = {"pin": used, "target_id": spec.id if spec else 0, "label": label, "choices": pills}
    if not allowed:
        return _fallback(turn, kb, request, "Command running is off (admin switch or your account). Answering only.")
    ctx = AgentCtx(settings.db_path, settings.ollama_url, _vault(request), user_id, turn.conversation_id,
                   after_id, turn.model, turn.think, spec.id if spec else 0, hosts=hosts, project=turn.project,
                   data_dir=str(settings.data_dir), host_pin=used, question=turn.question,
                   commands_on=commands_on, vision=turn.vision, machines=machine_names)
    if to_check:
        return errands.check_machines(ctx, host, to_check)
    ask = None if turn.lead or turn.small_steps else lookback.wanted(turn.question)
    if ask is not None and (ask.this_chat or not _names_machine(settings.db_path, turn.question)):
        ctx.offer_tools = False
        return _exec_stream(ctx, None, turn, "", host, facts, ask)
    try:
        caps = ollama.model_capabilities(settings.ollama_url, turn.model)
    except RuntimeError:
        caps = set()
    if "tools" not in caps:
        why = f"{turn.model} can't run commands (no tool support); try qwen3.5-9b-4k. Answering only."
        return _fallback(turn, kb, request, why)
    llama_forced = ollama.forced_json_template(settings.ollama_url, turn.model)
    skill, carry = _how_to(settings, turn, asked)
    use_tools = _use_tools(settings.db_path, turn, commands_on, llama_forced, skill is not None or bool(carry.note))
    ctx.offer_tools = use_tools
    prompt = ""
    if use_tools:
        prompt = carry.note + _tools_say(settings.data_dir, turn, skill, tool_prompt(spec, names, sheet))
        if skill is not None:
            kb = None  # the sheet says how; pages from other books only get in the way
        if not turn.small_steps:
            _run_first(ctx, carry)
        if ctx.first_call is not None:
            kb = None
    return _exec_stream(ctx, kb, turn, prompt, host, facts)


def _names_machine(db_path: Any, question: str) -> bool:
    with connect(db_path) as conn:
        return bool(machines.named(conn, question))


def _use_tools(db_path: Any, turn: Turn, commands_on: bool, llama_forced: bool, sheet: bool) -> bool:
    """No commands beside a checked card, or when Ember has already worked out the answer itself.

    sheet: this question has a skill of its own, or a device the chat is connected to. Those always need commands.
    """
    if turn.lead not in ("", fieldcare.UNCHECKED):
        return False
    if followup.asks_nothing(turn.question):  # a pasted window with nothing asked: read it, run nothing
        return False
    with connect(db_path) as conn:
        owned = records.owned_by_conversation(conn, turn.conversation_id)
        plain = not (commands_on or sheet or followup.about_computers(turn.question))
        if plain and calc.work(turn.question, "", owned):
            return False
        working = bool(turn.project) or _ran_lately(conn, turn.conversation_id)
        left = not turn.project and followup.off_machines(
            turn.question, followup.earlier(conn, turn.conversation_id), last_reply(conn, turn.conversation_id),
            followup.ran_commands(conn, turn.conversation_id),
            bool(survival.situation(conn, turn.conversation_id)))
    return sheet or followup.offer_tools(commands_on, turn.question, llama_forced, working, left)


def _ran_lately(conn: sqlite3.Connection, conv_id: int) -> bool:
    """Whether this chat ran or wrote something in its last two turns."""
    return conn.execute(
        "SELECT 1 FROM actions WHERE conversation_id = ? AND after_message_id >= COALESCE((SELECT id FROM messages "
        "WHERE conversation_id = ? AND role = 'user' ORDER BY id DESC LIMIT 1 OFFSET 2), 0) LIMIT 1",
        (conv_id, conv_id),
    ).fetchone() is not None


def _spec_for(conn: Any, vault: Vault, target_id: int) -> Any:
    if target_id <= 0:
        return hostpick.implicit_local()
    try:
        spec, secret = targets.resolve(conn, vault, target_id)
        del secret
        return spec
    except (ValueError, VaultError):
        return hostpick.implicit_local()


def _target_name(conn: sqlite3.Connection, target_id: int) -> str:
    row = conn.execute("SELECT name FROM targets WHERE id = ?", (target_id,)).fetchone()
    return str(row["name"]) if row else ""


def _exec_stream(
    ctx: AgentCtx, kb: KnowledgeBase | None, turn: Turn, prompt: str, host: dict[str, Any] | None = None,
    facts: str = "", ask: lookback.Ask | None = None,
) -> Iterator[bytes]:
    if host is not None:
        yield _event("host", **host)
    ctx.survival, ctx.lead, ctx.card_seen = turn.survival, turn.lead, turn.card_seen
    if turn.lead:  # before the library search: in an emergency, seconds count
        ctx.text = turn.lead
        yield _event("token", t=turn.lead)
    query = kb_query_for(ctx.db_path, turn) if kb is not None else None
    if kb is not None and query:
        yield _event("status", text=f"Searching {kb.label}…")
    hits, context, kb_error = _retrieve(kb, query, turn.lane)
    context = with_checked(ctx.db_path, turn, context)
    if ask is not None:
        yield _event("status", text="Reading my own records…")
        box, context = errands.look_back(ctx, ask)
        yield box
    if kb_error:
        yield _event("notice", text=kb_error)
    if kb is not None:
        yield _event("sources", sources=hits)
    ctx.sources = hits
    system = system_prompt(turn.survival, bool(prompt) or on_the_bench(ctx.db_path, turn),
                           about_machines(ctx.db_path, turn)) + prompt
    if turn.small_steps:
        yield from _small_steps(ctx, turn, system, facts)
    else:
        if turn.project:
            yield _event("status", text=f"Loading {turn.project} notes and code…")
        yield _event("status", text=ready_status(ctx.db_path, ctx.ollama_url, turn), busy=True)
        prep = prepare(ctx.db_path, Path(ctx.data_dir), ctx.ollama_url, ctx.model, ctx.conversation_id,
                       turn.project, turn.question, system, context)
        for text in prep.notices:
            yield _event("notice", text=text)
        if prep.summarized:
            yield _event("notice", text="Older messages were summarized to fit the model's memory.")
        yield _event("budget", usage=prep.usage, code=[_chunk_ref(c) for c in prep.chunks])
        ctx.messages = attach_and_strip(ctx.db_path, turn, prep.messages)
    yield _event("status", text="Working…")
    yield from run_agent(ctx)


def _small_steps(ctx: AgentCtx, turn: Turn, system: str, facts: str) -> Iterator[bytes]:
    """Set up a turn that works through a task in tiny steps."""
    with connect(ctx.db_path) as conn:
        state = taskstate.load(conn, ctx.conversation_id)
    anchor = followup.anchor_line(
        turn.question, str(state.get("open_question") or ""), str(state.get("goal") or ""),
    )
    system = pin_system(system, facts)
    window = ollama.resolve_num_ctx(ctx.ollama_url, ctx.model)
    room = plan(ctx.model, window).chars("system")
    ctx.base_system = fit(system, room)
    ctx.live = fit("\n\n".join(p for p in (taskstate.render(state), anchor) if p), room // 2)
    with connect(ctx.db_path) as conn:
        found, names = records.for_turn(conn, ctx.conversation_id, turn.question, "",
                                        scale(records.LOOKUP_CHARS, window))
        ctx.live = "\n\n".join(p for p in (offers.note(conn, ctx.conversation_id), ctx.live) if p)
    if names:
        ctx.live = "\n\n".join(p for p in (found, ctx.live) if p)
        yield _event("notice", text=f"Checked records: {', '.join(names[:8])}")
    yield from begin_small_steps(ctx, turn.question)
    ctx.messages = attach_and_strip(ctx.db_path, turn, ctx.messages)


def _claim_action(conn: sqlite3.Connection, action_id: int, user_id: int) -> sqlite3.Row:
    row = conn.execute(
        "SELECT a.id, a.conversation_id, a.target_id, a.context, a.status, a.kind FROM actions a "
        "JOIN conversations c ON c.id = a.conversation_id WHERE a.id = ? AND a.user_id = ? AND c.user_id = ?",
        (action_id, user_id, user_id),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="action not found")
    if str(row["kind"] or "") == "investigate":
        raise HTTPException(status_code=409, detail="this command uses the Investigate buttons")
    cur = conn.execute(
        "UPDATE actions SET mode = 'confirmed' WHERE id = ? AND status = 'pending' AND mode = 'none' AND context != ''",
        (action_id,),
    )
    if cur.rowcount != 1:
        raise HTTPException(status_code=409, detail="this command was already handled or has expired")
    claimed: sqlite3.Row = row
    return claimed


def _check_edit_command(conn: sqlite3.Connection, action_id: int, user_id: int, command: str) -> None:
    text = command.strip()
    if not text or "\x00" in text:
        raise HTTPException(status_code=400, detail="type the command to run")
    row = conn.execute(
        "SELECT kind FROM actions WHERE id = ? AND user_id = ?", (action_id, user_id),
    ).fetchone()
    if row is None or str(row["kind"] or "command") != "command":
        raise HTTPException(status_code=400, detail="only a shell command can be edited")


def _decide_run(body: DecideIn) -> tuple[bool, str]:
    decision = (body.decision or "").strip().lower()
    if decision:
        if decision not in ("approve", "deny", "edit", "fix"):
            raise HTTPException(status_code=400, detail="decision must be approve, edit, fix, or deny")
        if decision == "edit" and not body.command.strip():
            raise HTTPException(status_code=400, detail="type the command to run")
        return decision in ("approve", "edit"), body.command if decision == "edit" else ""
    if body.run is None:
        raise HTTPException(status_code=400, detail="run or decision is required")
    return bool(body.run), ""


USER_EXEC = APIRouter()


@USER_EXEC.get("/api/targets")
def user_targets(user: User, request: Request) -> dict[str, Any]:
    with connect(_db(request)) as conn:
        caps = tools.capabilities(conn, user["id"])
        items = targets.list_targets(conn, enabled_only=True) if caps["can_exec"] else []
        active = {r: roles.global_active(conn, r) for r in roles.ACTIVE_ROLES}
        pills = hostpick.pill_choices(conn) if caps["can_exec"] else [{"id": "auto", "label": "Auto"}]
    public = [{k: t[k] for k in ("id", "name", "kind", "os", "host", "roles")} for t in items]
    return {"targets": public, "active": active, "hosts": pills, **caps}


@USER_EXEC.get("/api/conversations/{conv_id}/hosts")
def chat_hosts(conv_id: int, user: User, request: Request) -> dict[str, Any]:
    with connect(_db(request)) as conn:
        _own_conversation(conn, conv_id, user["id"])
        return {"hosts": roles.chat_hosts(conn, conv_id)}


@USER_EXEC.put("/api/conversations/{conv_id}/hosts")
def set_chat_hosts(conv_id: int, body: ActiveIn, user: User, request: Request) -> dict[str, Any]:
    with connect(_db(request)) as conn:
        _own_conversation(conn, conv_id, user["id"])
        if not tools.user_can_exec(conn, user["id"]):
            raise HTTPException(status_code=403, detail="you can't run commands")
        try:
            roles.set_chat_host(conn, conv_id, body.role, body.target_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"hosts": roles.chat_hosts(conn, conv_id)}


@USER_EXEC.post("/api/actions/{action_id}/decide")
def decide(action_id: int, body: DecideIn, user: User, request: Request) -> StreamingResponse:
    settings = request.app.state.settings
    with connect(_db(request)) as conn:
        preview = conn.execute(
            "SELECT a.kind FROM actions a JOIN conversations c ON c.id = a.conversation_id "
            "WHERE a.id = ? AND a.user_id = ? AND c.user_id = ?",
            (action_id, user["id"], user["id"]),
        ).fetchone()
        if preview is not None and str(preview["kind"] or "") == "investigate":
            raise HTTPException(status_code=409, detail="this command uses the Investigate buttons")
        run, edited = _decide_run(body)
        if run and not tools.exec_allowed(conn, user["id"]):
            raise HTTPException(status_code=403, detail="command running is turned off")
        if edited:
            _check_edit_command(conn, action_id, user["id"], edited)
        row = _claim_action(conn, action_id, user["id"])
        _own_conversation(conn, int(row["conversation_id"]), user["id"])
        model = str(json.loads(row["context"]).get("model") or settings.default_model)
        think = bool(json.loads(row["context"]).get("think"))
        audit(conn, user["id"], "command_confirmed" if run else "command_cancelled", f"action={action_id}")
    ctx = AgentCtx(settings.db_path, settings.ollama_url, _vault(request), user["id"],
                   int(row["conversation_id"]), 0, model, think, int(row["target_id"] or 0))
    with connect(_db(request)) as conn:
        after = conn.execute("SELECT after_message_id FROM actions WHERE id = ?", (action_id,)).fetchone()
    ctx.after_message_id = int(after["after_message_id"])
    conv_id = ctx.conversation_id
    begin_or_409(conv_id)
    try:
        stream = resume(ctx, action_id, run, edited, body.wish if body.decision == "fix" else None)
    except Exception:
        GATE.release(conv_id)
        raise
    return StreamingResponse(
        pump(request, conv_id, stream), media_type="application/x-ndjson", headers={"Cache-Control": "no-store"}
    )


def register_user_exec_routes(app: FastAPI) -> None:
    app.include_router(USER_EXEC)


def register_admin_exec_routes(app: FastAPI) -> None:
    @app.get("/api/admin/exec")
    def admin_exec(admin: Admin, request: Request) -> dict[str, Any]:
        with connect(_db(request)) as conn:
            return {
                "exec_enabled": tools.master_on(conn),
                "targets": targets.list_targets(conn, enabled_only=False),
                "credentials": targets.list_credentials(conn),
                "active": {r: roles.global_active(conn, r) for r in roles.ACTIVE_ROLES},
                "candidates": {r: [c["id"] for c in roles.candidates(conn, r)] for r in roles.ACTIVE_ROLES},
                "presets": roles.PRESETS,
            }

    @app.put("/api/admin/active-host")
    def set_active_host(body: ActiveIn, admin: Admin, request: Request) -> dict[str, Any]:
        with connect(_db(request)) as conn:
            try:
                roles.set_global_active(conn, body.role, body.target_id)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            audit(conn, admin["id"], "active_host", f"{body.role}={body.target_id}")
            return {"active": {r: roles.global_active(conn, r) for r in roles.ACTIVE_ROLES}}

    @app.put("/api/admin/exec")
    def set_master(body: MasterIn, admin: Admin, request: Request) -> dict[str, bool]:
        with connect(_db(request)) as conn:
            tools.set_master(conn, body.exec_enabled)
            audit(conn, admin["id"], "exec_master", "on" if body.exec_enabled else "off")
        return {"exec_enabled": body.exec_enabled}

    @app.post("/api/admin/credentials")
    def add_credential(body: CredentialIn, admin: Admin, request: Request) -> dict[str, Any]:
        with connect(_db(request)) as conn:
            try:
                if body.kind == "key":
                    item = targets.add_key_credential(conn, _vault(request), body.name)
                else:
                    item = targets.add_password_credential(conn, _vault(request), body.name, body.password or "")
            except (ValueError, VaultError) as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            audit(conn, admin["id"], "credential_added", f"id={item['id']} kind={body.kind}")
        return item

    @app.delete("/api/admin/credentials/{cred_id}")
    def delete_credential(cred_id: int, admin: Admin, request: Request) -> dict[str, bool]:
        with connect(_db(request)) as conn:
            cur = conn.execute("DELETE FROM credentials WHERE id = ?", (cred_id,))
            if cur.rowcount != 1:
                raise HTTPException(status_code=404, detail="no such credential")
            audit(conn, admin["id"], "credential_deleted", f"id={cred_id}")
        return {"ok": True}

    register_target_routes(app)


TARGETS = APIRouter()


@TARGETS.post("/api/admin/targets")
def add_target(body: TargetIn, admin: Admin, request: Request) -> dict[str, Any]:
    with connect(_db(request)) as conn:
        try:
            target_id = targets.save_target(conn, targets.validate_target(body.model_dump()), None)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        audit(conn, admin["id"], "target_added", f"id={target_id}")
    return {"id": target_id}


@TARGETS.put("/api/admin/targets/{target_id}")
def edit_target(target_id: int, body: TargetIn, admin: Admin, request: Request) -> dict[str, bool]:
    with connect(_db(request)) as conn:
        try:
            targets.save_target(conn, targets.validate_target(body.model_dump()), target_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        audit(conn, admin["id"], "target_changed", f"id={target_id}")
    return {"ok": True}


@TARGETS.patch("/api/admin/targets/{target_id}")
def patch_target(target_id: int, body: TargetPatch, admin: Admin, request: Request) -> dict[str, bool]:
    with connect(_db(request)) as conn:
        if not conn.execute("SELECT 1 FROM targets WHERE id = ?", (target_id,)).fetchone():
            raise HTTPException(status_code=404, detail="no such target")
        if body.enabled is not None:
            conn.execute("UPDATE targets SET enabled = ? WHERE id = ?", (int(body.enabled), target_id))
        if body.reset_fingerprint:
            conn.execute("UPDATE targets SET host_fingerprint = '' WHERE id = ?", (target_id,))
        audit(conn, admin["id"], "target_changed", f"id={target_id}")
    return {"ok": True}


@TARGETS.delete("/api/admin/targets/{target_id}")
def delete_target(target_id: int, admin: Admin, request: Request) -> dict[str, bool]:
    with connect(_db(request)) as conn:
        if conn.execute("DELETE FROM targets WHERE id = ?", (target_id,)).rowcount != 1:
            raise HTTPException(status_code=404, detail="no such target")
        audit(conn, admin["id"], "target_deleted", f"id={target_id}")
    return {"ok": True}


@TARGETS.post("/api/admin/targets/{target_id}/test")
def test_target(target_id: int, admin: Admin, request: Request) -> dict[str, Any]:
    with connect(_db(request)) as conn:
        try:
            spec, secret = targets.resolve(conn, _vault(request), target_id, for_commands=False)
        except (ValueError, VaultError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    if spec.kind == "printer":
        del secret
        return _test_printer(spec.host)
    probe = "Write-Output ember-ok" if spec.os == "windows" else "echo ember-ok"
    if spec.kind == "local":
        result = run_local(probe, config.SSH_CONNECT_TIMEOUT_SEC)
    else:
        result = run_ssh(spec, secret, probe, config.SSH_CONNECT_TIMEOUT_SEC * 2)
    text = redact(cap(result.output + (f"\n{result.error}" if result.error else ""), 500),
                  [secret.value] if secret else [])
    del secret
    with connect(_db(request)) as conn:
        if result.new_fingerprint:
            targets.remember_fingerprint(conn, spec.id, result.new_fingerprint)
        audit(conn, admin["id"], "target_tested", f"id={target_id} exit={result.exit_code}")
        fp = conn.execute("SELECT host_fingerprint FROM targets WHERE id = ?", (target_id,)).fetchone()
    ok = result.exit_code == 0 and "ember-ok" in result.output
    return {"ok": ok, "output": text.strip(), "fingerprint": fp["host_fingerprint"] if fp else ""}


@TARGETS.get("/api/admin/audit")
def audit_log(admin: Admin, request: Request, limit: int = 200) -> dict[str, Any]:
    n = max(1, min(limit, 1000))
    with connect(_db(request)) as conn:
        actions = conn.execute(
            "SELECT a.id, a.created_at, a.finished_at, u.username, a.target_name, a.kind, a.command, a.risk, "
            "a.risk_reasons, a.status, a.mode, a.exit_code FROM actions a LEFT JOIN users u ON u.id = a.user_id "
            "ORDER BY a.id DESC LIMIT ?", (n,),
        ).fetchall()
        events = conn.execute(
            "SELECT e.at, u.username, e.event, e.detail FROM audit e LEFT JOIN users u ON u.id = e.user_id "
            "ORDER BY e.id DESC LIMIT ?", (n,),
        ).fetchall()
    return {"actions": [dict(r) for r in actions], "events": [dict(r) for r in events]}


def register_target_routes(app: FastAPI) -> None:
    app.include_router(TARGETS)


def _test_printer(host: str) -> dict[str, Any]:
    """Printer test = UDP discovery only (no login), shows model and firmware."""
    try:
        info = printer.discover(host, timeout=4.0)
    except (printer.PrinterError, OSError, ValueError) as exc:
        return {"ok": False, "output": f"no answer from printer: {str(exc)[:200]}", "fingerprint": ""}
    keys = ("machine_name", "machine_model", "firmware_version", "token_status", "lan_status")
    text = ", ".join(f"{k}={info.get(k)}" for k in keys if k in info)
    return {"ok": True, "output": text or "printer answered", "fingerprint": ""}


def register_exec_routes(app: FastAPI) -> None:
    register_user_exec_routes(app)
    register_admin_exec_routes(app)
