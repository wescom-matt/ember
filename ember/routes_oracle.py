"""Oracle mode over HTTP: draft, prompt, send, and how it is going. Every job belongs to the user who made it."""

from __future__ import annotations

import json
import logging
import sqlite3
from typing import Any

from fastapi import APIRouter, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from ember import config, fieldcare, lanes, ollama, oracle, oracle_run
from ember.chat import Turn
from ember.config import Settings
from ember.db import connect, now
from ember.deps import User, _check_model, _db
from ember.gate import GATE
from ember.oracle_run import RUNNER, Run
from ember.textcheck import clean_message, gist

LOG = logging.getLogger("ember.oracle")
ORACLE = APIRouter()
KEEP_JOBS = 20  # finished ones, for each user; their answers stay in the chats
OPEN = ("draft", "failed", "stopped")  # these can be changed and sent
BUSY = "The Oracle is already working on a question. Your prompt is kept: send it when that one is done."
LIBRARY = "nomad"


class QuestionIn(BaseModel):
    question: str = Field(min_length=1, max_length=oracle.MAX_QUESTION)
    go_on: bool = False  # "it is not happening now"


class RawIn(BaseModel):
    question: str = Field(min_length=1, max_length=oracle.MAX_PROMPT)
    think: bool = True


class AnswersIn(BaseModel):
    answers: list[str] = Field(default_factory=list, max_length=oracle.MAX_ASKED)
    go_on: bool = False


class PromptIn(BaseModel):
    prompt: str = Field(min_length=1, max_length=oracle.MAX_PROMPT)
    picks: list[int] = Field(default_factory=list, max_length=oracle.MAX_HITS)
    think: bool = True
    go_on: bool = False


def _clean(text: str, limit: int, allow_empty: bool = False) -> str:
    try:
        return clean_message(text, allow_empty=allow_empty, limit=limit)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _job(conn: sqlite3.Connection, user_id: int, job_id: int, any_state: bool = False) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM oracle_jobs WHERE id = ? AND user_id = ?", (job_id, user_id)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="that Oracle question is gone; start a new one")
    if not any_state and row["status"] not in OPEN:
        raise HTTPException(status_code=409, detail="that question has already been sent")
    job: sqlite3.Row = row
    return job


def _screened(settings: Settings, text: str, go_on: bool) -> dict[str, Any] | None:
    """What to show in place of the next step, when this must not wait for a slow model."""
    found = oracle.screen(settings.ollama_url, text) if text.strip() else ""
    if not found or found == oracle.URGENT and go_on:
        return None
    card = fieldcare.find(gist(text)) if found != oracle.DOSE else None
    shown = fieldcare.card_text(card.title, gist(text)) if card and lanes.card_urgent(card.title) else ""
    return {"stop": found, "card": shown, "text": text}


def _draft(row: sqlite3.Row, settings: Settings) -> dict[str, Any]:
    hits = json.loads(row["hits"])
    off = set(json.loads(row["off"]))
    out = {
        "id": row["id"], "status": row["status"], "note": row["note"], "question": row["question"],
        "asked": json.loads(row["answers"]), "prompt": row["prompt"], "think": bool(row["think"]),
        "raw": bool(row["raw"]),
        "hits": [{**hit, "on": oracle.key(hit) not in off} for hit in hits],
    }
    if row["prompt"] and not row["raw"]:
        picks = [hit["rank"] for hit in out["hits"] if hit["on"]]
        out["cost"] = _costs(settings, row["prompt"], hits, picks, row["question"])
    return out


def _costs(
    settings: Settings, prompt: str, hits: list[dict[str, Any]], picks: list[int], question: str
) -> dict[str, dict[str, Any]]:
    """Time and room, with long thinking and without it."""
    card = oracle.card(question)
    size = oracle.tokens(oracle.messages(prompt, oracle.picked(hits, picks), card))
    speed = oracle_run.rates(settings.db_path)
    out: dict[str, dict[str, Any]] = {}
    for name, think in (("think", True), ("quick", False)):
        low, high = oracle.minutes(size, think, speed)
        out[name] = {"low": low, "high": high, "used": size, "room": oracle.room(think)}
    return out


def _put_plan(
    request: Request, conn_row: sqlite3.Row, answers: list[dict[str, str]], prompt: str
) -> dict[str, Any]:
    """Ask the small model what to look up and what the answer needs, search, and write the prompt. prompt: "" the
    first time; after that the edited one, whose typed words all stay."""
    settings: Settings = request.app.state.settings
    pairs = [(a["ask"], a["answer"]) for a in answers]
    said = oracle.own_words(prompt) if prompt else oracle.own_words(oracle.build(conn_row["question"], pairs, []))
    plan = oracle.plan(settings.ollama_url, settings.default_model, said)
    if prompt and not plan.helped:  # nothing better came back, so nothing is thrown away
        return {"draft": _draft_now(settings, conn_row), "helped": False}
    hits = oracle.search(request.app.state.kbs.get(LIBRARY), conn_row["question"], plan.searches)
    built = (oracle.rebuild(prompt, conn_row["built"], plan.needs) if prompt
             else oracle.build(conn_row["question"], pairs, plan.needs))
    if len(built) > oracle.MAX_PROMPT:
        raise HTTPException(status_code=400, detail="the prompt is too long; shorten it first")
    with connect(settings.db_path) as conn:
        _job(conn, conn_row["user_id"], conn_row["id"])  # it may have been sent or dropped while the model was busy
        conn.execute("UPDATE oracle_jobs SET answers = ?, hits = ?, built = ?, prompt = ?, status = 'draft', note = '' "
                     "WHERE id = ?", (json.dumps(answers), json.dumps(hits), built, built, conn_row["id"]))
        row = _job(conn, conn_row["user_id"], conn_row["id"])
    return {"draft": _draft(row, settings), "helped": plan.helped}


def _draft_now(settings: Settings, row: sqlite3.Row) -> dict[str, Any]:
    with connect(settings.db_path) as conn:
        return _draft(_job(conn, row["user_id"], row["id"]), settings)


@ORACLE.get("/api/oracle")
def state(user: User, request: Request) -> dict[str, Any]:
    """Everything the page needs to know, in one small answer: it is asked for again and again during a run."""
    settings: Settings = request.app.state.settings
    run = RUNNER.current()
    mine = run if run is not None and run.user_id == user["id"] else None
    with connect(settings.db_path) as conn:
        done = conn.execute(
            "SELECT j.id, j.conversation_id, j.status, j.note FROM oracle_jobs j JOIN conversations c "
            "ON c.id = j.conversation_id AND c.deleted_at = 0 WHERE j.user_id = ? AND j.seen = 0 "
            "AND j.status IN ('done', 'stopped', 'failed') ORDER BY j.id DESC LIMIT 1", (user["id"],)
        ).fetchone()
        last = conn.execute("SELECT * FROM oracle_jobs WHERE user_id = ? AND status != 'working' ORDER BY id DESC "
                            "LIMIT 1", (user["id"],)).fetchone()
    return {
        "model": settings.oracle_model, "busy": RUNNER.busy(),
        "working": {k: v for k, v in oracle_run.view(mine).items() if k != "text"} if mine else None,
        "finished": dict(done) if done else None,
        "draft": _draft(last, settings) if last is not None and last["status"] in OPEN else None,
        "usual": oracle.minutes(oracle.WINDOW // 4, True, oracle_run.rates(settings.db_path)),
    }


@ORACLE.post("/api/oracle")
def start(body: QuestionIn, user: User, request: Request) -> dict[str, Any]:
    settings: Settings = request.app.state.settings
    question = _clean(body.question, oracle.MAX_QUESTION)
    stop = _screened(settings, question, body.go_on)
    if stop:
        return stop
    asked, helped = oracle.questions(settings.ollama_url, settings.default_model, question)
    answers = json.dumps([{"ask": ask, "answer": ""} for ask in asked])
    with connect(_db(request)) as conn:
        _tidy_up(conn, user["id"])
        cur = conn.execute("INSERT INTO oracle_jobs(user_id, status, question, answers, created_at) "
                           "VALUES (?, 'draft', ?, ?, ?)", (user["id"], question, answers, now()))
        row = _job(conn, user["id"], int(cur.lastrowid or 0))
    return {"draft": _draft(row, settings), "helped": helped}


def _tidy_up(conn: sqlite3.Connection, user_id: int) -> None:
    """One draft at a time, and only so many finished ones."""
    conn.execute("DELETE FROM oracle_jobs WHERE user_id = ? AND status = 'draft'", (user_id,))
    conn.execute("DELETE FROM oracle_jobs WHERE user_id = ? AND status != 'working' AND id NOT IN "
                 "(SELECT id FROM oracle_jobs WHERE user_id = ? ORDER BY id DESC LIMIT ?)",
                 (user_id, user_id, KEEP_JOBS))


@ORACLE.post("/api/oracle/{job_id}/answers")
def answer(job_id: int, body: AnswersIn, user: User, request: Request) -> dict[str, Any]:
    settings: Settings = request.app.state.settings
    given = [_clean(text, oracle.MAX_ANSWER, allow_empty=True) for text in body.answers]
    with connect(_db(request)) as conn:
        row = _job(conn, user["id"], job_id)
    stop = _screened(settings, "\n".join(given), body.go_on)
    if stop:
        return stop
    asked = [a["ask"] for a in json.loads(row["answers"])]
    given += [""] * (len(asked) - len(given))
    answers = [{"ask": ask, "answer": " ".join(text.split())} for ask, text in zip(asked, given, strict=False)]
    return _put_plan(request, row, answers, "")


@ORACLE.post("/api/oracle/{job_id}/rebuild")
def rebuild(job_id: int, body: PromptIn, user: User, request: Request) -> dict[str, Any]:
    row, prompt, stop = _checked(job_id, body, user, request)
    return stop or _put_plan(request, row, json.loads(row["answers"]), prompt)


@ORACLE.post("/api/oracle/{job_id}/cost")
def cost(job_id: int, body: PromptIn, user: User, request: Request) -> dict[str, Any]:
    """Keep what was changed, and say how long it will take now."""
    settings: Settings = request.app.state.settings
    prompt = _clean(body.prompt, oracle.MAX_PROMPT)
    with connect(_db(request)) as conn:
        row = _job(conn, user["id"], job_id)
        _keep(conn, row, prompt, body)
    return {"cost": _costs(settings, prompt, json.loads(row["hits"]), body.picks, row["question"])}


def _keep(conn: sqlite3.Connection, row: sqlite3.Row, prompt: str, body: PromptIn) -> None:
    off = {oracle.key(hit) for hit in json.loads(row["hits"]) if hit["rank"] not in body.picks}
    conn.execute("UPDATE oracle_jobs SET prompt = ?, off = ?, think = ? WHERE id = ?",
                 (prompt, json.dumps(sorted(off)), int(body.think), row["id"]))


def _checked(
    job_id: int, body: PromptIn, user: dict[str, Any], request: Request
) -> tuple[sqlite3.Row, str, dict[str, Any] | None]:
    """The job, its prompt as edited, and what to show instead when a typed line must not wait."""
    prompt = _clean(body.prompt, oracle.MAX_PROMPT)
    with connect(_db(request)) as conn:
        row = _job(conn, user["id"], job_id)
        if not row["built"]:
            raise HTTPException(status_code=409, detail="build the prompt first")
        _keep(conn, row, prompt, body)
    return row, prompt, _screened(request.app.state.settings, oracle.typed(prompt, row["built"]), body.go_on)


@ORACLE.delete("/api/oracle/{job_id}")
def drop(job_id: int, user: User, request: Request) -> dict[str, bool]:
    with connect(_db(request)) as conn:
        _job(conn, user["id"], job_id)
        conn.execute("DELETE FROM oracle_jobs WHERE id = ?", (job_id,))
    return {"ok": True}


@ORACLE.post("/api/oracle/{job_id}/seen")
def seen(job_id: int, user: User, request: Request) -> dict[str, bool]:
    with connect(_db(request)) as conn:
        _job(conn, user["id"], job_id, any_state=True)
        conn.execute("UPDATE oracle_jobs SET seen = 1 WHERE id = ? AND status != 'working'", (job_id,))
    return {"ok": True}


@ORACLE.post("/api/oracle/{job_id}/send")
def send(job_id: int, body: PromptIn, user: User, request: Request) -> dict[str, Any]:
    settings: Settings = request.app.state.settings
    row, prompt, stop = _checked(job_id, body, user, request)
    if stop:
        return stop
    model = _check_model(request, settings.oracle_model)
    hits = oracle.picked(json.loads(row["hits"]), body.picks)
    card = oracle.card(row["question"])
    sent = oracle.messages(prompt, hits, card)
    size = oracle.tokens(sent)
    if size > oracle.room(body.think):
        raise HTTPException(status_code=400, detail="that is more than the big model can read at once; untick some "
                                                    "pages or shorten the prompt")
    return _launch(settings, user["id"], row, model, body.think, sent, hits, prompt, card)


@ORACLE.post("/api/oracle/raw")
def send_raw(body: RawIn, user: User, request: Request) -> dict[str, Any]:
    """The way out when Ember keeps getting in the way: the typed words, alone, to the big model. Nothing is asked,
    looked up, added, checked or held back. Matt's choice: any rule here will one day misread somebody."""
    settings: Settings = request.app.state.settings
    words = _clean(body.question, oracle.MAX_PROMPT)
    model = _check_model(request, settings.oracle_model)
    if RUNNER.busy():
        raise HTTPException(status_code=409, detail=BUSY)
    with connect(_db(request)) as conn:
        _tidy_up(conn, user["id"])
        cur = conn.execute("INSERT INTO oracle_jobs(user_id, status, question, prompt, think, raw, created_at) "
                           "VALUES (?, 'draft', ?, ?, ?, 1, ?)", (user["id"], words, words, int(body.think), now()))
        row = _job(conn, user["id"], int(cur.lastrowid or 0))
    return _launch(settings, user["id"], row, model, body.think, [{"role": "user", "content": words}], [], words, "")


def _launch(
    settings: Settings, user_id: int, row: sqlite3.Row, model: str, think: bool, sent: list[dict[str, Any]],
    hits: list[dict[str, Any]], prompt: str, card: str,
) -> dict[str, Any]:
    if not RUNNER.claim():
        raise HTTPException(status_code=409, detail=BUSY)
    raw, size = bool(row["raw"]), oracle.tokens(sent)
    try:
        conv_id = _open_chat(settings, user_id, row, prompt, model)
        turn = Turn(conversation_id=conv_id, model=model, kb_id="none" if raw else LIBRARY, think=think,
                    survival=not raw, question=prompt if raw else gist(oracle.own_words(prompt)),
                    lead=f"{card}{fieldcare.UNCHECKED}" if card else "")
        low, high = oracle.minutes(size, think, oracle_run.rates(settings.db_path))
        GATE.begin(conv_id)
        run = Run(job_id=row["id"], user_id=user_id, conv_id=conv_id, db_path=settings.db_path,
                  ollama_url=settings.ollama_url, model=model, think=think and _thinks(settings, model), turn=turn,
                  messages=sent, hits=hits, low=low, high=high, raw=raw, reply=[turn.lead] if turn.lead else [])
        RUNNER.start(run)
    except Exception:
        RUNNER.let_go()
        with connect(settings.db_path) as conn:
            conn.execute("UPDATE oracle_jobs SET status = 'failed', note = ? WHERE id = ? AND status = 'working'",
                         (oracle_run.BROKE, row["id"]))
        raise
    LOG.info("oracle job %s started: about %s tokens, raw=%s", row["id"], size, raw)
    return {"working": {k: v for k, v in oracle_run.view(run).items() if k != "text"}}


def _thinks(settings: Settings, model: str) -> bool:
    try:
        return ollama.supports_thinking(settings.ollama_url, model)
    except RuntimeError as exc:
        LOG.warning("model capability check failed: %s", exc)
        return False


def _open_chat(settings: Settings, user_id: int, row: sqlite3.Row, prompt: str, model: str) -> int:
    """The answer gets its own chat. Its model is the quick one, so that a follow-up does not take ten minutes."""
    raw, at = int(row["raw"]), now()
    title = f"{'Oracle raw' if raw else 'Oracle'}: {' '.join(str(row['question']).split())}"[:60]
    with connect(settings.db_path) as conn:
        held = conn.execute("SELECT COUNT(*) FROM conversations WHERE user_id = ?", (user_id,)).fetchone()[0]
        if held >= config.MAX_CONVERSATIONS_PER_USER:
            raise HTTPException(status_code=400, detail="too many chats; delete some old ones first")
        cur = conn.execute("INSERT INTO conversations(user_id, title, model, kb, created_at, updated_at, survival, "
                           "sos_hidden, raw) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)",
                           (user_id, title, settings.default_model, LIBRARY, at, at, 1 - raw, raw))
        conv_id = int(cur.lastrowid or 0)
        conn.execute("INSERT INTO messages(conversation_id, role, content, model, created_at, raw) "
                     "VALUES (?, 'user', ?, ?, ?, ?)", (conv_id, prompt, model, at, raw))
        conn.execute("UPDATE oracle_jobs SET status = 'working', conversation_id = ?, prompt = ?, note = '', seen = 0 "
                     "WHERE id = ?", (conv_id, prompt, row["id"]))
    return conv_id


def progress(conv_id: int) -> dict[str, Any] | None:
    """For a chat that is being looked at while the Oracle writes in it."""
    run = RUNNER.current()
    return oracle_run.view(run) if run is not None and run.conv_id == conv_id else None


def register_oracle_routes(app: FastAPI) -> None:
    oracle_run.after_restart(app.state.settings.db_path)
    app.include_router(ORACLE)
