"""Investigate HTTP: chat toggles, the SSH key, and Approve / Run edited / Deny."""

from __future__ import annotations

import json
import logging
import sqlite3
from io import StringIO

import paramiko
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ember import config, credmem
from ember.db import audit, connect
from ember.deps import User, _db, _own_conversation
from ember.gate import GATE
from ember.invest_classify import CATEGORY_LABEL, PRIVILEGED, WRITE, classify
from ember.invest_db import clear_fp, load_flags, save_key, set_flags
from ember.investigate import Plan, continue_after, plan_from, refuse_reason, state_from
from ember.pump import begin_or_409, pump
from ember.vault import Vault, VaultError, generate_ssh_key

LOG = logging.getLogger("ember.investigate")
AUTO_WARNING = (
    "Auto-approve is on. Ember will run those commands in this chat without asking. "
    "That is a bad idea on a computer you care about."
)


class FlagsIn(BaseModel):
    enabled: bool = False
    write_mode: bool = False
    auto: list[str] = Field(default_factory=list, max_length=4)


class KeyIn(BaseModel):
    private_key: str = Field(default="", max_length=16_000)


class ForgetIn(BaseModel):
    host: str = Field(min_length=1, max_length=253)
    port: int = Field(default=22, ge=1, le=65535)


class DecideIn(BaseModel):
    decision: str = Field(pattern="^(approve|deny|edit)$")
    command: str = Field(default="", max_length=config.MAX_COMMAND_CHARS)


def _comment(username: str) -> str:
    safe = "".join(ch for ch in username if ch.isalnum() or ch in "-_.")[:40] or "ember"
    return f"ember-{safe}"


def _public_from_private(private_key: str, comment: str) -> str:
    """Load a pasted key. The error text never includes the key."""
    last = "that is not a usable private key (it must be OpenSSH format, with no passphrase)"
    for loader in (paramiko.Ed25519Key, paramiko.RSAKey, paramiko.ECDSAKey):
        try:
            key = loader.from_private_key(StringIO(private_key))
        except (paramiko.SSHException, ValueError, OSError):
            continue
        return f"{key.get_name()} {key.get_base64()} {comment}"
    raise ValueError(last)


def _check_edit(user_id: int, conv_id: int, plan: Plan, command: str, write_mode: bool) -> tuple[str, Plan]:
    text = command.strip()
    if not text or "\x00" in text:
        raise HTTPException(status_code=400, detail="type the command to run")
    verdict = classify(text)
    why = refuse_reason(verdict, text, write_mode)
    ssh_password, sudo_password = credmem.snapshot(user_id, conv_id)
    if credmem.contains_secret(text, credmem.secret_values(ssh_password, sudo_password)):
        why = why or "that command contains a password; take it out"
    if why:
        raise HTTPException(status_code=400, detail=why)
    updated = Plan(plan.target, plan.host, plan.user, plan.port, verdict.via_sudo, verdict.category, plan.where)
    return text, updated


def _save_edit(conn: sqlite3.Connection, action_id: int, command: str, plan: Plan) -> None:
    reason = f"{CATEGORY_LABEL.get(plan.category, plan.category)}: edited"
    risk = "risky" if plan.category in (WRITE, PRIVILEGED) else "safe"
    payload = json.dumps({
        "target": plan.target, "host": plan.host, "user": plan.user, "port": plan.port,
        "via_sudo": plan.via_sudo, "category": plan.category,
    })
    conn.execute(
        "UPDATE actions SET command = ?, reason = ?, risk = ?, risk_reasons = ?, payload = ? WHERE id = ?",
        (command[: config.MAX_COMMAND_CHARS], reason[:300], risk, CATEGORY_LABEL.get(plan.category, ""), payload,
         action_id),
    )


def register_invest_routes(app: FastAPI) -> None:
    """Chat toggles, the per-user SSH key, and the approve / edit / deny buttons."""

    @app.put("/api/conversations/{conv_id}/investigate")
    def set_invest(conv_id: int, body: FlagsIn, user: User, request: Request) -> dict[str, object]:
        with connect(_db(request)) as conn:
            _own_conversation(conn, conv_id, user["id"])
            stored = set_flags(conn, conv_id, body.enabled, body.write_mode, [str(item)[:32] for item in body.auto])
        warning = AUTO_WARNING if stored else ""
        return {"ok": True, "enabled": body.enabled, "write_mode": body.write_mode, "auto": stored, "warning": warning}

    @app.get("/api/me/ssh-key")
    def get_ssh_key(user: User, request: Request) -> dict[str, object]:
        with connect(_db(request)) as conn:
            row = conn.execute(
                "SELECT public_key FROM user_ssh_keys WHERE user_id = ?", (user["id"],),
            ).fetchone()
        if row is None:
            return {"has_key": False, "public_key": ""}
        return {"has_key": True, "public_key": str(row["public_key"])}

    @app.post("/api/me/ssh-key")
    def set_ssh_key(body: KeyIn, user: User, request: Request) -> dict[str, object]:
        vault: Vault = request.app.state.vault
        comment = _comment(str(user["username"]))
        private = body.private_key.strip()
        try:
            if private:
                if len(private) < 40:
                    raise ValueError("that is not a usable private key")
                public = _public_from_private(private, comment)
            else:
                private, public = generate_ssh_key(comment)
            with connect(_db(request)) as conn:
                save_key(conn, vault, user["id"], public, private)
                audit(conn, user["id"], "ssh_key_set", "pasted" if body.private_key.strip() else "generated")
        except (ValueError, VaultError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)[:200]) from exc
        return {"has_key": True, "public_key": public}

    @app.post("/api/me/ssh-known/forget")
    def forget_host(body: ForgetIn, user: User, request: Request) -> dict[str, bool]:
        host = body.host.strip()
        if ".." in host or any(ch.isspace() for ch in host):
            raise HTTPException(status_code=400, detail="that host name is not allowed")
        with connect(_db(request)) as conn:
            removed = clear_fp(conn, user["id"], host, body.port)
            audit(conn, user["id"], "ssh_known_forget", f"{host}:{body.port}")
        return {"ok": True, "removed": removed}

    @app.post("/api/investigate/actions/{action_id}")
    async def decide(action_id: int, body: DecideIn, user: User, request: Request) -> StreamingResponse:
        settings = request.app.state.settings
        vault: Vault = request.app.state.vault
        with connect(_db(request)) as conn:
            row = _own_action(conn, action_id, user["id"])
            loaded = plan_from(str(row["payload"] or ""), str(row["target_name"]))
            if loaded is None or not row["context"]:
                raise HTTPException(status_code=409, detail="this command has expired")
            command = str(row["command"])
            plan = loaded
            if body.decision == "edit":
                flags = load_flags(conn, int(row["conversation_id"]))
                command, plan = _check_edit(
                    user["id"], int(row["conversation_id"]), plan, body.command, flags.write_mode,
                )
            claimed = conn.execute(
                "UPDATE actions SET mode = 'confirmed' WHERE id = ? AND status = 'pending' AND mode = 'none'",
                (action_id,),
            )
            if claimed.rowcount != 1:
                raise HTTPException(status_code=409, detail="this command was already handled or has expired")
            if body.decision == "edit":
                _save_edit(conn, action_id, command, plan)
            conv_id = int(row["conversation_id"])
            state = state_from(
                str(row["context"]), settings.db_path, settings.ollama_url, vault, user["id"],
                conv_id, int(row["after_message_id"]), settings.default_model,
            )
        begin_or_409(conv_id)
        try:
            stream = continue_after(state, action_id, body.decision != "deny", command, plan)
        except Exception:
            GATE.release(conv_id)
            raise
        return StreamingResponse(
            pump(request, conv_id, stream), media_type="application/x-ndjson", headers={"Cache-Control": "no-store"}
        )


def _own_action(conn: sqlite3.Connection, action_id: int, user_id: int) -> sqlite3.Row:
    row = conn.execute(
        "SELECT a.id, a.conversation_id, a.after_message_id, a.command, a.payload, a.context, a.kind, "
        "a.target_name, a.status FROM actions a JOIN conversations c ON c.id = a.conversation_id "
        "WHERE a.id = ? AND a.user_id = ? AND c.user_id = ?",
        (action_id, user_id, user_id),
    ).fetchone()
    if row is None or str(row["kind"] or "") != "investigate":
        raise HTTPException(status_code=404, detail="action not found")
    if row["status"] != "pending":
        raise HTTPException(status_code=409, detail="this command was already handled or has expired")
    found: sqlite3.Row = row
    return found
