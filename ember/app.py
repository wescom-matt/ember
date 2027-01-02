"""Ember web app (FastAPI)."""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import urllib.parse
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import AfterValidator, BaseModel, Field

from ember import (
    __version__,
    accounts,
    alarm,
    auth,
    budget,
    cando,
    childdoses,
    config,
    credmem,
    doses,
    fieldcare,
    followup,
    images,
    lanes,
    meaning,
    offers,
    ollama,
    projects,
    smalltalk,
    survival,
    taskstate,
    tools,
    trash,
    warmup,
)
from ember.chat import Turn, run_turn
from ember.config import Settings
from ember.db import audit, connect, init_db, now
from ember.deps import COOKIE, Admin, User, _check_kb, _check_model, _db, _own_conversation, set_session_cookie
from ember.emergency import register_emergency_routes
from ember.gate import GATE, model_loading
from ember.invest_db import load_flags, set_warned
from ember.investigate import start_invest
from ember.kb import KnowledgeBase, build_registry, describe
from ember.pump import begin_or_409, pump
from ember.raw import run_raw
from ember.routes_account import register_account_routes
from ember.routes_chats import register_chat_extras
from ember.routes_code import register_code_routes
from ember.routes_devices import register_device_routes
from ember.routes_exec import list_actions, register_exec_routes, start_exec_turn
from ember.routes_invest import register_invest_routes
from ember.routes_memory import register_memory_routes
from ember.routes_records import register_record_routes
from ember.routes_upkeep import register_upkeep_routes
from ember.textcheck import clean_message, gist
from ember.vault import Vault

LOG = logging.getLogger("ember")
STATIC_DIR = Path(__file__).resolve().parent / "static"
CSRF_HEADER = "x-ember"
CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
)


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=config.MAX_USERNAME)
    password: str = Field(min_length=1, max_length=config.MAX_PASSWORD)


class PasswordIn(BaseModel):
    current: str = Field(min_length=1, max_length=config.MAX_PASSWORD)
    new: str = Field(min_length=config.MIN_PASSWORD, max_length=config.MAX_PASSWORD)


def _ctx_choice(value: int | None) -> int | None:
    if value is not None and value != 0 and value not in budget.CTX_CHOICES:
        raise ValueError("unknown context size")
    return value


ContextSize = Annotated[int | None, AfterValidator(_ctx_choice)]


class LoadIn(BaseModel):
    ctx: ContextSize = None
    model: str = Field(min_length=1, max_length=100)


class ConversationIn(BaseModel):
    ctx: ContextSize = None
    model: str = Field(default="", max_length=100)
    kb: str = Field(default="none", max_length=32)


class ConversationPatch(BaseModel):
    ctx: ContextSize = None
    title: str | None = Field(default=None, min_length=1, max_length=config.MAX_TITLE)
    model: str | None = Field(default=None, max_length=100)
    kb: str | None = Field(default=None, max_length=32)
    exec_on: bool | None = None
    target_id: int | None = None
    host_pin: str | None = Field(default=None, max_length=40)
    lane: str | None = Field(default=None, max_length=20)
    sos_hidden: bool | None = None


class ChatImageIn(BaseModel):
    mime: str = Field(default="", max_length=40)
    data: str = Field(min_length=8, max_length=images.MAX_B64_CHARS)


class MessageIn(BaseModel):
    ctx: ContextSize = None
    content: str = Field(default="", max_length=config.MAX_LONG_MESSAGE_CHARS)
    model: str = Field(min_length=1, max_length=100)
    kb: str = Field(default="none", max_length=32)
    think: bool = False
    exec: bool = False
    target_id: int | None = None
    project: str = Field(default="", max_length=80)
    small_steps: bool = False
    investigate: bool = False
    survival: bool = False
    host_pin: str = Field(default="auto", max_length=40)
    lane: str = Field(default="", max_length=20)  # a home screen lane, or "" for everything
    raw: bool = False  # straight to the model: see raw.py
    images: list[ChatImageIn] = Field(default_factory=list, max_length=images.MAX_IMAGES)
    replace_from: int | None = Field(default=None, gt=0)  # try again or edit: this message and later ones go


class UserIn(BaseModel):
    username: str = Field(min_length=2, max_length=config.MAX_USERNAME)
    password: str = Field(min_length=config.MIN_PASSWORD, max_length=config.MAX_PASSWORD)
    is_admin: bool = False


class UserPatch(BaseModel):
    is_admin: bool | None = None
    is_active: bool | None = None
    can_exec: bool | None = None
    password: str | None = Field(default=None, min_length=config.MIN_PASSWORD, max_length=config.MAX_PASSWORD)


HOME_HEADER = "X-Ember-Home"  # whether the emergency button stays, sent ahead of the reply


def _like(term: str) -> str:
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def register_auth_routes(app: FastAPI) -> None:
    @app.post("/api/login")
    def login(body: LoginIn, request: Request, response: Response) -> dict[str, Any]:
        settings: Settings = request.app.state.settings
        fail = ""
        issued = ""
        username = ""
        is_admin = False
        with connect(_db(request)) as conn:
            try:
                row = auth.authenticate(conn, body.username, body.password)
            except auth.AuthError as exc:
                fail = str(exc)
            else:
                issued = auth.new_session(conn, int(row["id"]))
                audit(conn, int(row["id"]), "login_ok")
                username = str(row["username"])
                is_admin = bool(row["is_admin"])
        if fail:
            raise HTTPException(status_code=401, detail=fail)
        set_session_cookie(response, issued, settings.secure_cookies)
        return {"username": username, "is_admin": is_admin}

    @app.post("/api/logout")
    def logout(request: Request, response: Response) -> dict[str, bool]:
        with connect(_db(request)) as conn:
            row = auth.session_user(conn, request.cookies.get(COOKIE))
            auth.end_session(conn, request.cookies.get(COOKIE))
        if row is not None:
            credmem.drop_user(int(row["id"]))
        response.delete_cookie(COOKIE, path="/")
        return {"ok": True}

    @app.get("/api/me")
    def me(user: User, request: Request) -> dict[str, Any]:
        with connect(_db(request)) as conn:
            extra = accounts.public_me(conn, user["id"])
        return {**user, **extra}

    @app.post("/api/me/password")
    def change_password(body: PasswordIn, user: User, request: Request) -> dict[str, bool]:
        with connect(_db(request)) as conn:
            row = conn.execute("SELECT pw_hash FROM users WHERE id = ?", (user["id"],)).fetchone()
            if row is None or not auth.verify_password(row["pw_hash"], body.current):
                raise HTTPException(status_code=400, detail="current password is wrong")
            try:
                auth.set_password(conn, user["id"], body.new)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            audit(conn, user["id"], "password_changed")
        return {"ok": True}


CHAT = APIRouter()


@CHAT.get("/api/models")
def models(user: User, request: Request) -> dict[str, Any]:
    settings: Settings = request.app.state.settings
    try:
        items = ollama.list_models(settings.ollama_url)
    except RuntimeError as exc:
        LOG.warning("ollama model list failed: %s", exc)
        raise HTTPException(status_code=503, detail="Ollama is not responding") from exc
    names = {m["name"] for m in items}
    default = ollama.normalize_model(settings.default_model, names) or (items[0]["name"] if items else "")
    return {"models": ollama.enrich_models(settings.ollama_url, items), "default": default}


@CHAT.post("/api/models/load")
def load_model(body: LoadIn, user: User, request: Request) -> dict[str, Any]:
    """Bring a model into memory when it is picked."""
    return warmup.load(request.app.state.settings.ollama_url, _check_model(request, body.model), body.ctx or 0)


@CHAT.get("/api/status")
def status(user: User, request: Request) -> dict[str, Any]:
    if model_loading():  # Ollama gives no list until the load is done; that is not "offline"
        return {"ollama": True, "loaded": []}
    loaded = ollama.loaded_models(request.app.state.settings.ollama_url)
    return {"ollama": loaded is not None, "loaded": loaded or []}


@CHAT.get("/api/kbs")
def kbs(user: User, request: Request) -> dict[str, Any]:
    port = urllib.parse.urlsplit(request.app.state.settings.kiwix_url).port or 0  # where the page opens a source
    return {"kbs": describe(request.app.state.kbs), "default": "nomad", "library_port": port}


@CHAT.get("/api/library/file/{name}")
def library_file(name: str, user: User, request: Request) -> FileResponse:
    """One of the PDFs in the library, for a source to open."""
    folder: Path = request.app.state.settings.uploads_dir
    try:
        known = name.lower().endswith(".pdf") and name in os.listdir(folder)
    except OSError:
        known = False
    path = folder / name
    if not known or path.is_symlink() or not path.is_file():
        raise HTTPException(status_code=404, detail="that file is not in the library")
    return FileResponse(path, media_type="application/pdf", content_disposition_type="inline")


@CHAT.get("/api/conversations")
def list_conversations(user: User, request: Request, q: str = "") -> dict[str, Any]:
    term = " ".join(q.split())[: config.MAX_SEARCH_CHARS]
    sql = "SELECT id, title, model, kb, updated_at FROM conversations c WHERE user_id = ? AND deleted_at = 0"
    args: list[Any] = [user["id"]]
    if term:
        sql += (
            " AND (title LIKE ? ESCAPE '\\' OR EXISTS (SELECT 1 FROM messages m"
            " WHERE m.conversation_id = c.id AND m.content LIKE ? ESCAPE '\\'))"
        )
        args += [_like(term), _like(term)]
    sql += " ORDER BY updated_at DESC LIMIT ?"
    args.append(config.MAX_CONVERSATIONS_LIST)
    with connect(_db(request)) as conn:
        rows = conn.execute(sql, args).fetchall()
    return {"conversations": [dict(r) for r in rows]}


@CHAT.post("/api/conversations")
def new_conversation(body: ConversationIn, user: User, request: Request) -> dict[str, Any]:
    _check_kb(request, body.kb)
    model = body.model or request.app.state.settings.default_model
    t = now()
    with connect(_db(request), write=True) as conn:
        held = conn.execute("SELECT COUNT(*) FROM conversations WHERE user_id = ?", (user["id"],)).fetchone()[0]
        if held >= config.MAX_CONVERSATIONS_PER_USER:
            raise HTTPException(status_code=400, detail="too many chats; delete some old ones first")
        cur = conn.execute(
            "INSERT INTO conversations(user_id, title, model, kb, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (user["id"], "New chat", model, body.kb, t, t),
        )
        conv_id = int(cur.lastrowid or 0)
        conn.execute("UPDATE conversations SET ctx = ? WHERE id = ?", (body.ctx or 0, conv_id))
    return {"id": conv_id, "title": "New chat", "model": model, "kb": body.kb, "updated_at": t}


@CHAT.get("/api/conversations/{conv_id}")
def get_conversation(conv_id: int, user: User, request: Request) -> dict[str, Any]:
    with connect(_db(request)) as conn:
        conv = _own_conversation(conn, conv_id, user["id"])
        rows = conn.execute(
            "SELECT id, role, content, thinking, sources, model, created_at, raw, lane, guess FROM messages "
            "WHERE conversation_id = ? ORDER BY id LIMIT ?",
            (conv_id, config.MAX_MESSAGES_PER_CONVERSATION),
        ).fetchall()
        pics = images.list_for_messages(conn, [int(r["id"]) for r in rows])
        actions = list_actions(conn, conv_id)
        waiting = offers.listing(conn, user["id"], conv_id)
    messages = []
    for r in rows:
        item = dict(r)
        item["sources"] = json.loads(r["sources"] or "[]")
        item["images"] = pics.get(int(r["id"]), [])
        messages.append(item)
    conv_out = dict(conv)
    conv_out["busy"] = GATE.is_busy(conv_id)
    return {"conversation": conv_out, "messages": messages, "actions": actions, "offers": waiting}


@CHAT.patch("/api/conversations/{conv_id}")
def patch_conversation(conv_id: int, body: ConversationPatch, user: User, request: Request) -> dict[str, Any]:
    if body.kb is not None:
        _check_kb(request, body.kb)
    with connect(_db(request)) as conn:
        conv = _own_conversation(conn, conv_id, user["id"])
        title = body.title.strip() if body.title else conv["title"]
        exec_on = conv["exec_on"] if body.exec_on is None else int(body.exec_on)
        target_id = conv["target_id"] if body.target_id is None else body.target_id
        host_pin = conv["host_pin"] if body.host_pin is None else (body.host_pin.strip() or "auto")[:40]
        conn.execute(
            "UPDATE conversations SET title = ?, model = ?, kb = ?, exec_on = ?, target_id = ?, host_pin = ? "
            "WHERE id = ?",
            (title or conv["title"], body.model or conv["model"], body.kb or conv["kb"],
             exec_on, target_id, host_pin, conv_id),
        )
        if body.ctx is not None:
            conn.execute("UPDATE conversations SET ctx = ? WHERE id = ?", (body.ctx, conv_id))
        if body.lane is not None:
            conn.execute("UPDATE conversations SET lane = ? WHERE id = ?", (lanes.clean(body.lane), conv_id))
        if body.sos_hidden is not None:
            conn.execute("UPDATE conversations SET sos_hidden = ? WHERE id = ?", (int(body.sos_hidden), conv_id))
    return {"ok": True}


@CHAT.delete("/api/conversations/{conv_id}")
def delete_conversation(conv_id: int, user: User, request: Request) -> dict[str, bool]:
    with connect(_db(request)) as conn:
        _own_conversation(conn, conv_id, user["id"])
        trash.put(conn, conv_id)
    GATE.stop(conv_id)
    credmem.drop_chat(conv_id)
    return {"ok": True}


@CHAT.post("/api/conversations/{conv_id}/stop")
def stop_conversation(conv_id: int, user: User, request: Request) -> dict[str, bool]:
    with connect(_db(request)) as conn:
        _own_conversation(conn, conv_id, user["id"])
    stopped = GATE.stop(conv_id)
    return {"ok": True, "stopped": stopped}


@CHAT.get("/api/conversations/{conv_id}/images/{image_id}")
def get_chat_image(conv_id: int, image_id: int, user: User, request: Request) -> FileResponse:
    settings: Settings = request.app.state.settings
    with connect(_db(request)) as conn:
        _own_conversation(conn, conv_id, user["id"])
        found = images.file_for_image(conn, settings.data_dir, conv_id, user["id"], image_id)
    if found is None:
        raise HTTPException(status_code=404, detail="image not found")
    path, mime = found
    return FileResponse(path, media_type=mime, headers={"Cache-Control": "private, max-age=3600"})


@CHAT.post("/api/conversations/{conv_id}/messages")
def send_message(conv_id: int, body: MessageIn, user: User, request: Request) -> StreamingResponse:
    try:
        uploads = _uploads(request, user["id"], conv_id, body)
        records = images.decode_uploads(uploads)
        limit = _message_limit(request, user["id"], conv_id, body)
        content = clean_message(body.content, allow_empty=bool(records), limit=limit)
    except (ValueError, images.ImageError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not content and not records:
        raise HTTPException(status_code=400, detail="type a message first")
    if not content:
        content = "[image]"
    kb = _check_kb(request, body.kb)
    model = _check_model(request, body.model)
    settings: Settings = request.app.state.settings
    vision = _sees(settings.ollama_url, model)
    if records and not vision:
        raise HTTPException(status_code=400, detail=images.VISION_HINT)
    think = body.think and _thinks(settings.ollama_url, model)
    if body.project and not any(p["name"] == body.project for p in projects.load(settings.data_dir)):
        raise HTTPException(status_code=400, detail="unknown project")
    if body.investigate and body.exec:
        raise HTTPException(status_code=400, detail="turn off Commands, or turn off Investigate")
    begin_or_409(conv_id)
    try:
        if body.ctx is not None:
            with connect(_db(request), write=True) as conn:
                _own_conversation(conn, conv_id, user["id"])
                conn.execute("UPDATE conversations SET ctx = ? WHERE id = ?", (body.ctx, conv_id))
        if body.replace_from is not None:
            _rewind(request, user["id"], conv_id, body.replace_from)
        if not body.raw and not smalltalk.kind(content):
            meaning.listen(settings.ollama_url, gist(content))
        if body.raw:
            stream = _raw_turn(request, user["id"], conv_id, body, content, model, think, records, vision)
        else:
            stream = _start_turn(request, user, conv_id, body, content, kb, model, think, records, vision)
        home = _note_home(request, user["id"], conv_id, body, content)
    except Exception:
        GATE.release(conv_id)
        raise
    return StreamingResponse(
        pump(request, conv_id, stream), media_type="application/x-ndjson",
        headers={"Cache-Control": "no-store", HOME_HEADER: home},
    )


def _note_home(request: Request, user_id: int, conv_id: int, body: MessageIn, content: str) -> str:
    """Remember the lane, and whether the emergency button shows. An urgent message brings it up, and then it stays
    until someone taps its X: "he stopped moving" is easy to miss, and so is the message after it."""
    said, lane = gist(content), lanes.clean(body.lane)
    urgent = not body.raw and lanes.urgent(said)
    with connect(_db(request), write=True) as conn:
        urgent = urgent or not body.raw and not _own_conversation(conn, conv_id, user_id)["sos_hidden"]
        conn.execute("UPDATE conversations SET lane = ?, sos_hidden = ? WHERE id = ?", (lane, int(not urgent), conv_id))
    return json.dumps({"sos": urgent, "lane": lane, "guess": _guess(body, content)})


def _guess(body: MessageIn, content: str) -> str:
    """The lane a question looks like, when none was picked."""
    if body.raw or lanes.clean(body.lane) or smalltalk.kind(content):
        return ""
    return lanes.guess(gist(content))


def _message_limit(request: Request, user_id: int, conv_id: int, body: MessageIn) -> int:
    """Longest message this turn can take. A long one needs a context that holds it."""
    size = len(body.content)
    if size <= config.MAX_MESSAGE_CHARS:
        return config.MAX_MESSAGE_CHARS
    if body.investigate or body.small_steps:
        raise ValueError("turn off Investigate and Small steps for a text this long")
    with connect(_db(request)) as conn:
        saved = int(_own_conversation(conn, conv_id, user_id)["ctx"])
    chosen = saved if body.ctx is None else body.ctx
    window = ollama.window_for(request.app.state.settings.ollama_url, body.model, chosen)
    limit = budget.message_chars(window)
    if size > limit:
        raise ValueError(f"That is about {budget.estimate(body.content):,} tokens, too much for a {window // 1024}K "
                         "context. Pick a bigger Context, or send less.")
    return limit


def _uploads(request: Request, user_id: int, conv_id: int, body: MessageIn) -> list[dict[str, str]]:
    """Pictures sent with this message or, when it replaces one, the pictures that one had."""
    if body.replace_from is None:
        return [img.model_dump() for img in body.images]
    with connect(_db(request)) as conn:
        _replaceable(conn, user_id, conv_id, body.replace_from)
        return images.uploads_of(conn, request.app.state.settings.data_dir, body.replace_from)


def _replaceable(conn: sqlite3.Connection, user_id: int, conv_id: int, message_id: int) -> None:
    _own_conversation(conn, conv_id, user_id)
    if not trash.user_message(conn, conv_id, message_id):
        raise HTTPException(status_code=404, detail="that message is no longer in this chat")


def _rewind(request: Request, user_id: int, conv_id: int, message_id: int) -> None:
    with connect(_db(request)) as conn:
        _replaceable(conn, user_id, conv_id, message_id)
        trash.rewind(conn, request.app.state.settings.data_dir, conv_id, message_id)


def register_chat_routes(app: FastAPI) -> None:
    app.include_router(CHAT)


def _start_turn(
    request: Request,
    user: dict[str, Any],
    conv_id: int,
    body: MessageIn,
    content: str,
    kb: Any,
    model: str,
    think: bool,
    records: list[dict[str, Any]] | None = None,
    vision: bool = False,
) -> Any:
    settings: Settings = request.app.state.settings
    pics = records or []
    chatter = "" if pics else (smalltalk.answer(content, model) or cando.answer(gist(content)))
    if body.investigate and not (chatter or alarm.crisis(gist(content)) or _dose_text(request, conv_id, gist(content))):
        return _invest_turn(request, user["id"], conv_id, body, content, model)
    answer = None
    with connect(_db(request)) as conn:
        _own_conversation(conn, conv_id, user["id"])
        if not pics:
            answer = offers.answered(conn, user["id"], conv_id, content)
        unified = tools.exec_allowed(conn, user["id"])
    if answer is not None:
        _store_user_turn(request, user["id"], conv_id, body, content, model)
        return _settle_offers(settings.db_path, user["id"], conv_id, *answer)
    stored, refused, warning = content, False, ""
    if body.exec or unified:
        stored, refused, warning = _scan_secrets(request, user["id"], conv_id, content)
    user_msg_id = _store_user_turn(request, user["id"], conv_id, body, stored, model, pics)
    with connect(_db(request)) as conn:
        support = fieldcare.support(conn, conv_id, gist(stored))
        card = fieldcare.support_lead(conn, conv_id, gist(stored)) if support else ""
        fresh = bool(card) and not fieldcare.told(conn, conv_id)
    if support:
        return _support_turn(settings, turn_of(conv_id, body, stored, model, card), fresh)
    amounts = "" if refused else _dose_text(request, conv_id, gist(stored))
    if amounts:
        return _card_alone(settings.db_path, turn_of(conv_id, body, stored, model, "", support=False), amounts)
    with connect(_db(request)) as conn:
        card = fieldcare.lead(conn, conv_id, gist(stored))
        if chatter and not card:
            return _small_talk(settings, conv_id, model, chatter)
        seen = fieldcare.seen(conn, conv_id, gist(stored))
        hard = survival.in_the_words(gist(stored)) or bool(survival.situation(conn, conv_id))
    turn = Turn(conversation_id=conv_id, model=model, kb_id=body.kb, think=think, question=gist(stored),
                lead=card or (fieldcare.UNCHECKED if seen else ""), card_seen=seen,
                project=body.project, small_steps=body.small_steps, lane=lanes.clean(body.lane),
                survival=body.survival or hard,
                guess=_guess(body, stored), data_dir=settings.data_dir, vision=vision)
    if refused:
        return _refuse_secret(settings.db_path, turn, stored, content, warning)
    events = _offer_events(settings.db_path, user["id"], conv_id, user_msg_id, stored, auto=not body.project)
    if card and ollama.too_small_to_advise(settings.ollama_url, model):
        return offers.ahead(events, _card_alone(settings.db_path, turn))
    if body.exec or unified:
        return offers.ahead(events, start_exec_turn(
            request, user["id"], turn, kb, body.target_id, user_msg_id, body.host_pin, body.exec,
        ))
    return offers.ahead(events, run_turn(settings.db_path, settings.ollama_url, kb, turn))


def _invest_turn(request: Request, user_id: int, conv_id: int, body: MessageIn, content: str, model: str) -> Any:
    settings: Settings = request.app.state.settings
    _require_room(request, conv_id, user_id)
    _save_survival(request, conv_id, user_id, body.survival)
    return start_invest(
        settings.db_path, settings.ollama_url, request.app.state.vault, user_id, conv_id, model, content,
    )


def _small_talk(settings: Settings, conv_id: int, model: str, text: str) -> Any:
    """One line from Ember itself. The library, the model and the chat's notes are left alone."""
    if ollama.loaded_models(settings.ollama_url) is None:
        text = smalltalk.NO_OLLAMA
    with connect(settings.db_path) as conn:
        conn.execute(
            "INSERT INTO messages(conversation_id, role, content, thinking, sources, model, created_at) "
            "VALUES (?, 'assistant', ?, '', '[]', ?, ?)", (conv_id, text, model, now()),
        )
    yield _event_line("token", t=text)
    yield _event_line("small_talk")  # the page loads the model now, so that it really is ready
    yield _event_line("done")


def _raw_turn(
    request: Request, user_id: int, conv_id: int, body: MessageIn, content: str, model: str, think: bool,
    records: list[dict[str, Any]], vision: bool,
) -> Any:
    """Straight to the model. Investigate, Commands, Survival and the rest are off while Raw is on."""
    settings: Settings = request.app.state.settings
    _store_user_turn(request, user_id, conv_id, body, content, model, records)
    return run_raw(settings.db_path, settings.ollama_url, Turn(
        conversation_id=conv_id, model=model, kb_id="none", think=think, question=content,
        data_dir=settings.data_dir, vision=vision))


def turn_of(conv_id: int, body: MessageIn, stored: str, model: str, card: str, support: bool = True) -> Turn:
    """A turn in a talk about suicide, or about doses: only what was said, and what Ember says first."""
    return Turn(conversation_id=conv_id, model=model, kb_id="none" if support else body.kb, think=False,
                question=gist(stored), lead=card, support=support, lane=lanes.clean(body.lane))


def _dose_text(request: Request, conv_id: int, question: str) -> str:
    """Checked words only, whatever the model, for how much is too much or how much to give a child. "" for neither."""
    with connect(_db(request)) as conn:
        before = fieldcare.last_reply(conn, conv_id)
    if doses.asked(question) or doses.goes_on(question, before):
        alone = doses.alone(question)
        if alone is not None:
            return alone[0] + fieldcare.card_text(alone[1], question)
        return doses.answer(question, fieldcare.card_text(alarm.OVERDOSE, question))
    if childdoses.asked(question) or childdoses.goes_on(question, before):
        return childdoses.show(question, before)
    return ""


def _support_turn(settings: Settings, turn: Turn, fresh: bool) -> Any:
    """The first answer is the checked one alone. After that the model may talk, unless it is too small to trust."""
    if fresh or ollama.too_small_to_advise(settings.ollama_url, turn.model):
        return _card_alone(settings.db_path, turn, turn.lead or fieldcare.STAY)
    return run_turn(settings.db_path, settings.ollama_url, None, turn)


def _card_alone(db_path: Any, turn: Turn, text: str = "") -> Any:
    """The checked card without the model, which would only muddle it."""
    text = text or f"{turn.lead.removesuffix(fieldcare.UNCHECKED)}{fieldcare.CARD_ONLY}"
    with connect(db_path) as conn:
        conn.execute(
            "INSERT INTO messages(conversation_id, role, content, thinking, sources, model, created_at) "
            "VALUES (?, 'assistant', ?, '', '[]', ?, ?)", (turn.conversation_id, text, turn.model, now()),
        )
        taskstate.update_after_turn(conn, turn.conversation_id, turn.question, text)
    yield _event_line("token", t=text)
    yield _event_line("done")


def _offer_events(db_path: Any, user_id: int, conv_id: int, message_id: int, text: str, auto: bool) -> list[bytes]:
    """Boxes offering to save what was just said. Trouble here must never cost the user their answer."""
    try:
        with connect(db_path) as conn:
            made, notice = offers.make(conn, user_id, conv_id, message_id, text, auto)
    except Exception:
        LOG.exception("could not work out record offers")
        return []
    events = [_event_line("record_offer", offer=offer) for offer in made]
    return [*events, _event_line("notice", text=notice)] if notice else events


def _settle_offers(db_path: Any, user_id: int, conv_id: int, decision: str, offer_ids: list[int]) -> Any:
    """A typed yes or no to an offer. The model is not needed."""
    def stream() -> Any:
        with connect(db_path) as conn:
            text, views = offers.settle(conn, user_id, decision, offer_ids)
            conn.execute(
                "INSERT INTO messages(conversation_id, role, content, thinking, sources, model, created_at) "
                "VALUES (?, 'assistant', ?, '', '[]', '', ?)", (conv_id, text, now()),
            )
        for view in views:
            yield _event_line("record_offer", offer=view)
        yield _event_line("token", t=text)
        yield _event_line("done")

    return stream()


def _store_user_turn(
    request: Request, user_id: int, conv_id: int, body: MessageIn, content: str, model: str,
    records: list[dict[str, Any]] | None = None,
) -> int:
    settings: Settings = request.app.state.settings
    with connect(_db(request), write=True) as conn:
        conv = _own_conversation(conn, conv_id, user_id)
        count = conn.execute("SELECT COUNT(*) FROM messages WHERE conversation_id = ?", (conv_id,)).fetchone()[0]
        if count >= config.MAX_MESSAGES_PER_CONVERSATION - 1:
            raise HTTPException(status_code=400, detail="this chat is full; start a new one")
        held = conn.execute(
            "SELECT SUM(LENGTH(content)) FROM messages WHERE conversation_id = ?", (conv_id,)
        ).fetchone()[0]
        if (held or 0) + len(content) > config.MAX_CONVERSATION_CHARS:
            raise HTTPException(status_code=400, detail="this chat holds too much text; start a new one")
        t = now()
        cur = conn.execute(
            "INSERT INTO messages(conversation_id, role, content, model, created_at, raw, lane, guess) "
            "VALUES (?, 'user', ?, ?, ?, ?, ?, ?)",
            (conv_id, content, model, t, int(body.raw), lanes.clean(body.lane), _guess(body, content)),
        )
        user_msg_id = int(cur.lastrowid or 0)
        if records:
            images.save_for_message(conn, settings.data_dir, user_msg_id, records)
        conn.execute(
            "UPDATE actions SET status = 'expired', context = '' WHERE conversation_id = ? AND status = 'pending'",
            (conv_id,),
        )
        title = conv["title"]
        if title == "New chat":
            typed = content.partition(followup.FILE_MARK)[0]  # not the name of an attached file
            title = " ".join(typed.split())[:60] or "New chat"
        conn.execute(
            "UPDATE conversations SET title = ?, model = ?, kb = ?, exec_on = ?, target_id = ?, updated_at = ?, "
            "project = ?, small_steps = ?, survival = ?, host_pin = ?, raw = ? WHERE id = ?",
            (title, model, body.kb, int(body.exec), body.target_id, t, body.project, int(body.small_steps),
             int(body.survival), (body.host_pin or "auto")[:40], int(body.raw), conv_id),
        )
    return user_msg_id


def _save_survival(request: Request, conv_id: int, user_id: int, survival: bool) -> None:
    with connect(_db(request), write=True) as conn:
        _own_conversation(conn, conv_id, user_id)
        conn.execute("UPDATE conversations SET survival = ? WHERE id = ?", (int(survival), conv_id))


def _require_room(request: Request, conv_id: int, user_id: int) -> None:
    with connect(_db(request)) as conn:
        _own_conversation(conn, conv_id, user_id)
        count = conn.execute("SELECT COUNT(*) FROM messages WHERE conversation_id = ?", (conv_id,)).fetchone()
        if count is not None and int(count[0]) >= config.MAX_MESSAGES_PER_CONVERSATION - 1:
            raise HTTPException(status_code=400, detail="this chat is full; start a new one")


def _scan_secrets(request: Request, user_id: int, conv_id: int, content: str) -> tuple[str, bool, str]:
    scanned = credmem.scan(content)
    held_ssh, held_sudo = credmem.snapshot(user_id, conv_id)
    text = credmem.scrub(scanned.redacted, credmem.secret_values(held_ssh, held_sudo))
    with connect(_db(request)) as conn:
        flags = load_flags(conn, conv_id)
        if scanned.private_key:
            if scanned.found:
                set_warned(conn, conv_id)
            audit(conn, user_id, "invest_cred_refused", "private key pasted in chat")
            return text, True, credmem.KEY_WARNING
        if scanned.found and not flags.warned:
            set_warned(conn, conv_id)
            audit(conn, user_id, "invest_cred_refused", "password offered and refused")
            return text, True, credmem.CRED_WARNING
        if scanned.found:
            credmem.remember(user_id, conv_id, scanned.ssh_password, scanned.sudo_password)
            kind = "sudo" if scanned.sudo_password and not scanned.ssh_password else "ssh"
            if scanned.ssh_password and scanned.sudo_password:
                kind = "ssh,sudo"
            audit(conn, user_id, "invest_cred_accepted", kind)
    return text, False, ""


def _refuse_secret(db_path: Any, turn: Turn, stored: str, raw: str, warning: str) -> Any:
    def stream() -> Any:
        if stored != raw:
            yield _event_line("redact_user", content=stored)
        text = warning.strip() or "Done."
        yield _event_line("token", t=text)
        with connect(db_path) as conn:
            stamp = now()
            conn.execute(
                "INSERT INTO messages(conversation_id, role, content, thinking, sources, model, created_at) "
                "VALUES (?, 'assistant', ?, '', '[]', ?, ?)",
                (turn.conversation_id, text, turn.model, stamp),
            )
            conn.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (stamp, turn.conversation_id))
        yield _event_line("done")

    return stream()


def _event_line(kind: str, **fields: Any) -> bytes:
    return (json.dumps({"type": kind, **fields}, ensure_ascii=False) + "\n").encode("utf-8")


def _thinks(ollama_url: str, model: str) -> bool:
    try:
        return ollama.supports_thinking(ollama_url, model)
    except RuntimeError as exc:
        LOG.warning("model capability check failed: %s", exc)
        return False


def _sees(ollama_url: str, model: str) -> bool:
    try:
        return ollama.supports_vision(ollama_url, model)
    except RuntimeError as exc:
        LOG.warning("vision capability check failed: %s", exc)
        return False


def register_admin_routes(app: FastAPI) -> None:
    @app.get("/api/admin/users")
    def list_users(admin: Admin, request: Request) -> dict[str, Any]:
        with connect(_db(request)) as conn:
            rows = conn.execute(
                "SELECT id, username, is_admin, is_active, can_exec, created_at FROM users ORDER BY username LIMIT ?",
                (config.MAX_USERS,),
            ).fetchall()
        return {"users": [dict(r) for r in rows]}

    @app.post("/api/admin/users")
    def add_user(body: UserIn, admin: Admin, request: Request) -> dict[str, Any]:
        with connect(_db(request)) as conn:
            try:
                user_id = auth.create_user(conn, body.username, body.password, body.is_admin)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            audit(conn, admin["id"], "user_created", f"id={user_id} admin={int(body.is_admin)}")
        return {"id": user_id}

    @app.patch("/api/admin/users/{user_id}")
    def edit_user(user_id: int, body: UserPatch, admin: Admin, request: Request) -> dict[str, bool]:
        with connect(_db(request)) as conn:
            row = conn.execute("SELECT id, is_admin, is_active FROM users WHERE id = ?", (user_id,)).fetchone()
            if row is None:
                raise HTTPException(status_code=404, detail="no such user")
            _guard_last_admin(conn, row, body)
            _apply_user_patch(conn, user_id, body)
            audit(conn, admin["id"], "user_changed", f"id={user_id} fields={_patch_fields(body)}")
        return {"ok": True}


def _patch_fields(body: UserPatch) -> str:
    return ",".join(k for k, v in body.model_dump().items() if v is not None)


def _guard_last_admin(conn: sqlite3.Connection, row: sqlite3.Row, body: UserPatch) -> None:
    losing = (body.is_admin is False) or (body.is_active is False)
    if row["is_admin"] and row["is_active"] and losing and auth.active_admin_count(conn) <= 1:
        raise HTTPException(status_code=400, detail="keep at least one active admin")


def _apply_user_patch(conn: sqlite3.Connection, user_id: int, body: UserPatch) -> None:
    if body.is_admin is not None:
        conn.execute("UPDATE users SET is_admin = ? WHERE id = ?", (int(body.is_admin), user_id))
    if body.is_active is not None:
        conn.execute("UPDATE users SET is_active = ? WHERE id = ?", (int(body.is_active), user_id))
        if not body.is_active:
            auth.end_all_sessions(conn, user_id)
    if body.can_exec is not None:
        conn.execute("UPDATE users SET can_exec = ? WHERE id = ?", (int(body.can_exec), user_id))
    if body.password is not None:
        try:
            auth.set_password(conn, user_id, body.password)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


def _client_ip(request: Request) -> str:
    if request.client is None or not request.client.host:
        return "unknown"
    return request.client.host[:64]


def _log_http(request: Request, status: int) -> None:
    """Log method, path, status, and client IP. Never bodies, cookies, or tokens."""
    path = request.url.path[:200]
    if not path.startswith("/api/") and path != "/":
        return
    if path == "/api/status" and status == 200:
        return  # polled by every open page; don't flood the log
    LOG.info("http method=%s path=%s status=%s ip=%s", request.method, path, status, _client_ip(request))


def create_app(settings: Settings, kbs: dict[str, KnowledgeBase] | None = None) -> FastAPI:
    init_db(settings.db_path)
    app = FastAPI(title="Ember", version=__version__, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = settings
    if kbs is None:
        kbs = build_registry(settings.ollama_url, settings.qdrant_url, settings.data_dir, settings.kiwix_url)
    app.state.kbs = kbs
    app.state.vault = Vault(settings.secret_key_file)

    @app.middleware("http")
    async def guard(request: Request, call_next: Any) -> Response:
        is_write = request.url.path.startswith("/api/") and request.method not in ("GET", "HEAD")
        if is_write and request.headers.get(CSRF_HEADER) != "1":
            denied = JSONResponse({"detail": "missing request header"}, status_code=403)
            _log_http(request, 403)
            return denied
        response: Response = await call_next(request)
        response.headers["Content-Security-Policy"] = CSP
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        if request.url.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        _log_http(request, response.status_code)
        return response

    @app.get("/api/version")
    def version() -> dict[str, str]:
        return {"version": __version__}

    @app.get("/api/capabilities")
    def capabilities(user: User, request: Request) -> dict[str, bool]:
        with connect(_db(request)) as conn:
            return tools.capabilities(conn, user["id"])

    register_auth_routes(app)
    register_account_routes(app)
    register_chat_routes(app)
    register_chat_extras(app)
    register_upkeep_routes(app)
    register_admin_routes(app)
    register_exec_routes(app)
    register_invest_routes(app)
    register_memory_routes(app)
    register_record_routes(app)
    register_device_routes(app)
    register_code_routes(app)
    register_emergency_routes(app)
    app.mount("/static", StaticFiles(directory=STATIC_DIR, html=False), name="static")

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})

    return app
