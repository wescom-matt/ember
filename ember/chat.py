"""Chat turn: retrieve from the knowledge base, stream from Ollama, save the reply."""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ember import (
    bands,
    calc,
    childdoses,
    config,
    fieldcare,
    figures,
    followup,
    images,
    justanswer,
    lanes,
    machines,
    offers,
    ollama,
    repeats,
    safety,
    smalltalk,
    survival,
    taskstate,
    toolparse,
)
from ember.context import add_reference, pin_system, prepare, will_shorten, without_reference
from ember.db import connect, now
from ember.gate import Cancelled, check_cancel
from ember.kb import DEFAULT_TOP_K, KnowledgeBase, NomadKB, format_context
from ember.memory import for_conversation
from ember.ollama import stream_chat
from ember.prompts import system_prompt

LOG = logging.getLogger("ember.chat")


@dataclass(frozen=True)
class Turn:
    conversation_id: int
    model: str
    kb_id: str
    think: bool
    question: str
    project: str = ""
    small_steps: bool = False
    survival: bool = False
    data_dir: Path | None = None
    vision: bool = False
    lead: str = ""  # what Ember says itself before the model starts (a field card)
    card_seen: str = ""  # shown earlier in this chat
    support: bool = False  # a talk about suicide: no library, no commands, no second try at a refusal
    lane: str = ""  # the home screen lane the user picked
    guess: str = ""  # or else the one the question looks like


def history(conn: sqlite3.Connection, conversation_id: int) -> list[dict[str, Any]]:
    """Most recent turns that fit the character budget, oldest first."""
    rows = conn.execute(
        "SELECT id, role, content FROM messages WHERE conversation_id = ? ORDER BY id DESC LIMIT ?",
        (conversation_id, config.HISTORY_MAX_TURNS * 2),
    ).fetchall()
    picked: list[dict[str, Any]] = []
    used = 0
    for row in rows:
        size = len(row["content"])
        if picked and used + size > config.HISTORY_CHAR_BUDGET:
            break
        content = row["content"][-config.HISTORY_CHAR_BUDGET :]
        picked.append({"role": row["role"], "content": content, "id": int(row["id"])})
        used += len(content)
    picked.reverse()
    return picked


def build_messages(
    past: list[dict[str, Any]], context: str | None, survival: bool = False
) -> list[dict[str, Any]]:
    messages = [{"role": "system", "content": system_prompt(survival)}, *past]
    if context is not None:
        add_reference(messages, [context])
    return messages


def _event(kind: str, **fields: Any) -> bytes:
    return (json.dumps({"type": kind, **fields}, ensure_ascii=False) + "\n").encode("utf-8")


def on_the_bench(db_path: Any, turn: Turn) -> bool:
    """Whether the rules for code and machines belong in this turn. When unsure, they stay."""
    if turn.project or turn.kb_id not in ("nomad", "none"):
        return True
    with connect(db_path) as conn:
        earlier = followup.earlier(conn, turn.conversation_id)
        planning = survival.in_the_words(turn.question) or bool(survival.situation(conn, turn.conversation_id))
    return followup.may_need_bench(turn.question, not earlier, planning)


def about_machines(db_path: Any, turn: Turn) -> bool:
    """Whether getting onto a computer could be part of this answer. It is not, in advice on guarding a house."""
    if turn.project:
        return True
    with connect(db_path) as conn:
        asked = followup.in_full(turn.question, followup.earlier(conn, turn.conversation_id))
        return followup.about_computers(asked) or bool(machines.named(conn, asked))


def kb_query_for(db_path: Any, turn: Turn) -> str | None:
    if followup.is_remark(turn.question) and not followup.is_short_followup(turn.question):
        return None
    if followup.is_made_up(turn.question) and not turn.lane:
        return None
    if smalltalk.opens_only(turn.question) and not (turn.lane or lanes.guess(turn.question)):
        return None  # "howdy Zeke"
    if not followup.is_short_followup(turn.question) and not followup.is_greeting(turn.question):
        with connect(db_path) as conn:
            earlier = followup.earlier(conn, turn.conversation_id)
        about_health = "health" in (turn.guess, lanes.guess(turn.question))  # those pages are always worth the wait
        if not turn.lane and not about_health and followup.about_own_text(turn.question, earlier):
            return None
        return followup.search_text(turn.question, earlier) or None
    with connect(db_path) as conn:
        state = taskstate.load(conn, turn.conversation_id)
        prior = ""
        row = conn.execute(
            "SELECT content FROM messages WHERE conversation_id = ? AND role = 'user' "
            "ORDER BY id DESC LIMIT 1 OFFSET 1",
            (turn.conversation_id,),
        ).fetchone()
        if row:
            prior = str(row["content"])
    return followup.kb_search_query(turn.question, str(state.get("goal") or ""), prior)


def _retrieve(
    kb: KnowledgeBase | None, question: str | None, lane: str = "", guess: str = ""
) -> tuple[list[dict[str, Any]], str | None, str]:
    """Return (hits, context, error). Errors degrade to a model-only answer."""
    if kb is None or not question:
        return [], None, ""
    try:
        if (lane or guess) and isinstance(kb, NomadKB):  # the other libraries are already about one thing
            hits = kb.search(question, DEFAULT_TOP_K, lane, guess)
        else:
            hits = kb.search(question, DEFAULT_TOP_K)
    except (RuntimeError, ValueError) as exc:
        LOG.warning("knowledge base search failed: %s", exc)
        return [], None, "Knowledge base search failed; answering without it."
    return hits, format_context(hits), ""


SHORTENING = "Shortening the older part of this chat first…"


def ready_status(db_path: Any, ollama_url: str, turn: Turn) -> str:
    """What Ember is doing before the model starts on the answer. Shortening a long chat can take minutes."""
    if turn.data_dir and will_shorten(db_path, ollama_url, turn.model, turn.conversation_id, turn.project,
                                      turn.question):
        return SHORTENING
    return "Getting the chat ready…"


def run_turn(db_path: Any, ollama_url: str, kb: KnowledgeBase | None, turn: Turn) -> Iterator[bytes]:
    """Generator for a streaming response. Always saves a reply or a stopped/error stub."""
    reply: list[str] = []
    thinking: list[str] = []
    hits: list[dict[str, Any]] = []
    messages: list[dict[str, Any]] = []
    stopped = False
    try:
        if turn.lead:  # before the library search: in an emergency, seconds count
            reply.append(turn.lead)
            yield _event("token", t=turn.lead)
        yield _event("status", text=ready_status(db_path, ollama_url, turn), busy=True)
        hits, messages, prep_events = _prepare_turn(db_path, ollama_url, kb, turn)
        yield from prep_events
        yield from _stream_reply(ollama_url, turn, messages, reply, thinking)
        yield from _ask_once_more(ollama_url, turn, messages, reply, thinking)
        yield from _safety_check(db_path, turn, reply, hits, messages)
        yield _event("done")
    except Cancelled:
        stopped = True
        LOG.info("chat turn stopped for conversation %s", turn.conversation_id)
        yield from _safety_check(db_path, turn, reply, hits, messages)  # a half-finished answer can be acted on too
        yield _event("notice", text="Stopped.")
        yield _event("done")
    except RuntimeError as exc:
        LOG.warning("chat stream failed: %s", exc)
        yield _event("error", message="The model stopped with an error. Check that Ollama is running.")
    finally:
        _save_reply(db_path, turn, "".join(reply), "".join(thinking), hits, stopped)
        LOG.info("chat turn saved for conversation %s stopped=%s", turn.conversation_id, stopped)


def _ask_once_more(
    ollama_url: str, turn: Turn, messages: list[dict[str, Any]], reply: list[str], thinking: list[str]
) -> Iterator[bytes]:
    """A refusal is put again. When the second try answers, the refusal itself goes."""
    if not survival.ask_again(turn.survival, turn.question, "".join(reply)):
        return
    messages = without_reference(messages)  # the passages are what it hid behind
    messages = survival.put_again(messages, turn.survival, turn.question, "".join(reply))
    reply.append(f"\n\n{survival.AGAIN_HEAD}\n\n")
    yield _event("token", t=reply[-1])
    at = len("".join(reply))
    yield from _stream_reply(ollama_url, turn, messages, reply, thinking)
    answer = "".join(reply)[at:]
    if answer.strip() and not fieldcare.refused(answer, long_ones=True):
        reply[:] = [survival.instead_of_the_refusal(turn.lead, answer)]
        yield _event("rewrite", text=reply[0])


def _safety_check(
    db_path: Any, turn: Turn, reply: list[str], hits: list[dict[str, Any]], messages: list[dict[str, Any]]
) -> Iterator[bytes]:
    """Add a warning to the reply itself, so it is saved and read with it."""
    if turn.support:
        return
    told = survival.without_law_talk(justanswer.trim("".join(reply)), turn.question, turn.survival)
    trimmed, wrong = bands.put_right(safety.without_all_clear(told),
                                     bands.known(turn.question, messages))
    if trimmed != "".join(reply):
        reply[:] = [trimmed]
        yield _event("rewrite", text=trimmed)
    with connect(db_path) as conn:
        asked = followup.in_full(turn.question, followup.earlier(conn, turn.conversation_id))
    wide = turn.survival and not survival.against_people(asked)
    text = fieldcare.instead_of_refusal(asked, survival.last_try("".join(reply)), hits, wide)
    own = "".join(reply).removeprefix(turn.lead)  # a card that lists bleach and ammonia is not advice to mix them
    text += fieldcare.against_the_card(turn.lead, turn.card_seen, "".join(reply))
    text += childdoses.after_model(asked, own)
    text += wrong + safety.check(asked, own) + safety.made_up_sources("".join(reply), hits)
    text += calc.left_out("".join(reply), messages) + figures.note("".join(reply), messages)
    with connect(db_path) as conn:
        text += offers.false_claim(conn, turn.conversation_id, "".join(reply))
    if text:
        reply.append(text)
        yield _event("token", t=text)


def with_checked(db_path: Any, turn: Turn, context: str | None) -> str | None:
    """The passages for this turn, with the checked cards and radio facts that belong to its question."""
    with connect(db_path) as conn:
        asked = followup.in_full(turn.question, followup.earlier(conn, turn.conversation_id))
        said = survival.situation(conn, turn.conversation_id) if turn.survival else ""
    guided = fieldcare.guidance(turn.question, turn.lead, context, turn.card_seen)
    return survival.beside(guided, survival.whole_plan(turn.question, said), survival.whole_plan(asked, said),
                           turn.survival, bool(turn.lead or turn.card_seen))


def _prepare_turn(
    db_path: Any, ollama_url: str, kb: KnowledgeBase | None, turn: Turn
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[bytes]]:
    check_cancel()
    events: list[bytes] = []
    query = kb_query_for(db_path, turn) if kb is not None else None
    if kb is not None and query:
        events.append(_event("status", text=f"Searching {kb.label}…"))
    hits, context, kb_error = _retrieve(kb, query, turn.lane, turn.guess)
    context = (fieldcare.support_context() if turn.support
               else with_checked(db_path, turn, context))
    if kb_error:
        events.append(_event("notice", text=kb_error))
    if kb is not None:
        events.append(_event("sources", sources=hits))
    if not hits and kb is not None and query and not kb_error:
        events.append(_event("notice", text="No strong knowledge-base match; answering without sources."))
    if turn.data_dir is None:
        with connect(db_path) as conn:
            messages = build_messages(history(conn, turn.conversation_id), context, turn.survival)
            _pin_plain(conn, turn, messages)
            _attach_turn_images(conn, turn, messages)
        return hits, images.strip_ids(messages), events
    if turn.project:
        events.append(_event("status", text=f"Loading {turn.project} notes and code…"))
    prep = prepare(db_path, turn.data_dir, ollama_url, turn.model, turn.conversation_id, turn.project,
                   turn.question,
                   system_prompt(turn.survival, on_the_bench(db_path, turn),
                                 about_machines(db_path, turn)), context)
    for text in prep.notices:
        events.append(_event("notice", text=text))
    if prep.summarized:
        events.append(_event("notice", text="Older messages were summarized to fit the model's memory."))
    events.append(_event("budget", usage=prep.usage, code=[_chunk_ref(c) for c in prep.chunks]))
    return hits, attach_and_strip(db_path, turn, prep.messages), events


def attach_and_strip(db_path: Any, turn: Turn, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    with connect(db_path) as conn:
        _attach_turn_images(conn, turn, messages)
    return images.strip_ids(messages)


def _attach_turn_images(conn: Any, turn: Turn, messages: list[dict[str, Any]]) -> None:
    if turn.data_dir is None or not turn.vision:
        return
    images.attach_to_history(conn, turn.data_dir, messages, True)
    images.attach_latest_user(conn, turn.data_dir, turn.conversation_id, messages, True)


def _pin_plain(conn: Any, turn: Turn, messages: list[dict[str, Any]]) -> None:
    if not messages:
        return
    state = taskstate.load(conn, turn.conversation_id)
    prior = ""
    row = conn.execute(
        "SELECT content FROM messages WHERE conversation_id = ? AND role = 'assistant' ORDER BY id DESC LIMIT 1",
        (turn.conversation_id,),
    ).fetchone()
    if row:
        prior = str(row["content"])
    anchor = followup.anchor_line(turn.question, str(state.get("open_question") or prior), str(state.get("goal") or ""))
    fresh = followup.turned_page(turn.question, followup.earlier(conn, turn.conversation_id), prior,
                                 followup.ran_commands(conn, turn.conversation_id))
    messages[0]["content"] = pin_system(messages[0]["content"], for_conversation(conn, turn.conversation_id))
    add_reference(messages, [taskstate.for_question(state, turn.question, turn.project, fresh), anchor])


def _stream_reply(
    ollama_url: str, turn: Turn, messages: list[dict[str, Any]], reply: list[str], thinking: list[str]
) -> Iterator[bytes]:
    sizes = [0, 0]
    began, watches = len("".join(reply)), (repeats.Watch(), repeats.Watch())
    text = ollama.wait_status(ollama_url, turn.model, "Thinking…" if turn.think else "Writing…")
    yield _event("status", text=text, busy=True, eta=ollama.wait_seconds(ollama_url, turn.model, messages))
    stream = stream_chat(ollama_url, turn.model, messages, turn.think)
    try:
        for kind, piece in stream:
            check_cancel()
            idx = 0 if kind == "content" else 1
            if sizes[idx] + len(piece) > config.MAX_REPLY_CHARS:
                yield _event("notice", text="Reply hit the length limit and was cut off.")
                break
            sizes[idx] += len(piece)
            (reply if idx == 0 else thinking).append(piece)
            yield _event("token" if idx == 0 else "think", t=piece)
            keep = watches[idx].add(piece)
            if keep >= 0:
                yield from _end_loop(turn, reply, began + keep if idx == 0 else -1)
                break
    finally:
        closer = getattr(stream, "close", None)
        if closer is not None:
            closer()


def _end_loop(turn: Turn, reply: list[str], keep: int) -> Iterator[bytes]:
    """The model goes round in circles: drop the repeats and say so. keep < 0: it was still thinking."""
    LOG.warning("the model repeated itself in conversation %s", turn.conversation_id)
    if keep >= 0:
        reply[:] = ["".join(reply)[:keep].rstrip()]
        yield _event("rewrite", text=reply[0])
    reply.append(f"{chr(10) * 2 if ''.join(reply).strip() else ''}{repeats.STOPPED}")
    yield _event("token", t=reply[-1])


def _chunk_ref(c: dict[str, Any]) -> dict[str, Any]:
    return {"path": c["path"], "start": c["start"], "end": c["end"], "score": c["score"]}


def _save_reply(
    db_path: Any, turn: Turn, text: str, thinking: str, hits: list[dict[str, Any]], stopped: bool = False
) -> None:
    if not text.strip() and not thinking.strip():
        text = "_(stopped)_" if stopped else "_(no reply)_"
    elif stopped and text.strip():
        text = text.rstrip() + "\n\n_(stopped)_"
    text = toolparse.saved_reply(text) if text.strip() not in ("_(stopped)_", "_(no reply)_") else text
    with connect(db_path) as conn:
        t = now()
        conn.execute(
            "INSERT INTO messages(conversation_id, role, content, thinking, sources, model, created_at) "
            "VALUES (?, 'assistant', ?, ?, ?, ?, ?)",
            (turn.conversation_id, text, thinking, json.dumps(hits, ensure_ascii=False), turn.model, t),
        )
        conn.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (t, turn.conversation_id))
        taskstate.update_after_turn(conn, turn.conversation_id, turn.question, text)
