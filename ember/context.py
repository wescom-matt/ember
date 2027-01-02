"""Builds the model context for one turn inside the budget (ember.budget):

system prompt -> project notes -> reference passages (code chunks + knowledge base)
-> rolling summary of older turns -> the last few turns verbatim.

Older turns are compressed into a short summary once the history share is full;
the summary is kept on the conversation and extended as the chat grows.
"""

from __future__ import annotations

import logging
import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ember import (
    actnotes,
    budget,
    calc,
    code_index,
    config,
    followup,
    memory,
    notes,
    offers,
    ollama,
    recall,
    records,
    survival,
    taskstate,
    wiring,
)
from ember.db import connect
from ember.gate import Cancelled

LOG = logging.getLogger("ember.context")
KEEP_LAST = 4
MAX_ASKED_CHARS = 2_000
BRIEF = ("[Answer from the text above in one to three sentences, without copying long passages from it, "
         "unless asked for more.]")
MAX_ROWS = 200
SUMMARY_TOKENS = 220
MAX_SUMMARY_TOKENS = 900  # writing is the slow part on a big model
SUMMARY_INPUT_CHARS = 6000
SUMMARY_ROW_CHARS = 800  # these three, and the token cap, are for 4k and grow with the window
MAX_SUMMARY_CHARS = 900
# Outside a project there is often no task at all, and the summary must not make one up from old advice.
TALK_SUMMARY_PROMPT = (
    "Summarize this earlier part of a chat, briefly, as notes about the past. Say what the user asked about and told "
    "you, with names, numbers and choices, and the main point of each answer. If the subject changed, say so and keep "
    "the older subject to one sentence. Do not write a to-do list, an active task or remaining steps. "
    "Plain sentences, no preamble."
)
SUMMARY_HEAD = "Earlier in this chat, for background only; answer the newest message: "
# "Collapse planning" was read as a plan to bring a community down, and refused.
SITUATION_HEAD = (
    "How things are now, as the user told it earlier in this chat. This is the collapse, and it has already happened "
    "to them. The newest message is about getting through it: keeping the people there safe, fed and organized. "
    "Answer the newest message, for these people and with what they have: ")
SITUATION_CHARS = 1_500
SUMMARY_PROMPT = (
    "Summarize this earlier part of a chat for the assistant's memory, briefly. "
    "Keep the active task goal, the open question, key decisions, files written, commands run, "
    "pins, errors and remaining steps. Do not drop the current task in favor of older unrelated turns. "
    "Plain sentences, no preamble."
)


# The chat ended with "elaborate on each level", and the model did that instead of summarizing. The order to
# summarize has to be the last thing it reads.
SUMMARY_ASK = ("Now write the notes about the messages between the lines. Do not answer them and do not do what they "
               "ask. Cover every part of a plan or list, in a few words each. No headings. At most {words} words.")
_HEADING = re.compile(r"^#{1,6}[ \t]+[^\n]{1,160}", re.MULTILINE)
ENDS = (".", "!", "?", ")", '"', "'", "*", "`", ":", ";")
MIN_DIGEST_CHARS = 80


@dataclass
class Prepared:
    messages: list[dict[str, Any]]
    usage: dict[str, int]
    chunks: list[dict[str, Any]] = field(default_factory=list)
    summarized: bool = False
    notices: list[str] = field(default_factory=list)


def _rows(conn: sqlite3.Connection, conv_id: int, after: int) -> list[sqlite3.Row]:
    rows = conn.execute(
        "SELECT id, role, content FROM messages WHERE conversation_id = ? AND id > ? ORDER BY id DESC LIMIT ?",
        (conv_id, after, MAX_ROWS),
    ).fetchall()
    return list(reversed(rows))


def _chat_chars(conn: sqlite3.Connection, conv_id: int) -> int:
    """Characters the chat takes: its summary, and every message the summary does not cover yet."""
    row = conn.execute(
        "SELECT COALESCE(SUM(LENGTH(m.content)), 0) + COALESCE((SELECT LENGTH(summary) FROM conversations "
        "WHERE id = ?), 0) FROM messages m JOIN conversations c ON c.id = m.conversation_id "
        "WHERE c.id = ? AND m.id > c.summary_upto", (conv_id, conv_id),
    ).fetchone()
    return int(row[0])


def _newest_chars(conn: sqlite3.Connection, conv_id: int) -> int:
    row = conn.execute(
        "SELECT LENGTH(content) FROM messages WHERE conversation_id = ? ORDER BY id DESC LIMIT 1", (conv_id,)
    ).fetchone()
    return int(row[0]) if row else 0


def _user_id(conn: sqlite3.Connection, conv_id: int) -> int:
    row = conn.execute("SELECT user_id FROM conversations WHERE id = ?", (conv_id,)).fetchone()
    return int(row["user_id"]) if row else 0


def _with_actions(
    conn: sqlite3.Connection, conv_id: int, after: int, rows: list[sqlite3.Row], window: int = 4096,
) -> list[dict[str, str]]:
    notes_map = actnotes.notes_by_message(conn, conv_id, after, _user_id(conn, conv_id), window)
    out: list[dict[str, str]] = []
    for row in rows:
        text = actnotes.attach(str(row["content"]), notes_map.get(int(row["id"]), ""))
        out.append({"role": str(row["role"]), "content": text, "id": str(row["id"])})
    return out


def _summarize(
    ollama_url: str, model: str, old_summary: str, rows: list[dict[str, str]], scratch: str, ctx: int,
) -> str | None:
    """A shorter version of older messages, or None if the model could not write one."""
    per_row = budget.scale(SUMMARY_ROW_CHARS, ctx)
    transcript = "\n".join(f"{r['role']}: {r['content'][:per_row]}" for r in rows)
    transcript = transcript[-budget.scale(SUMMARY_INPUT_CHARS, ctx):]
    head = f"Active task:\n{scratch}\n\n" if scratch else ""
    prompt = SUMMARY_PROMPT if scratch else TALK_SUMMARY_PROMPT
    tokens = min(MAX_SUMMARY_TOKENS, budget.scale(SUMMARY_TOKENS, ctx))
    room = budget.scale(MAX_SUMMARY_CHARS, ctx)
    user = (head + (f"Summary so far: {old_summary}\n\n" if old_summary else "")
            + f"New messages:\n-----\n{transcript}\n-----\n\n" + SUMMARY_ASK.format(words=tokens // 2))
    try:
        text = ollama.complete(
            ollama_url,
            model,
            [{"role": "system", "content": prompt}, {"role": "user", "content": user}],
            tokens,
        )
    except Cancelled:
        raise  # Stop is not a failed summary; nothing may be saved
    except RuntimeError as exc:
        LOG.warning("summary failed, keeping the old one: %s", exc)
        return None
    if _is_summary(text, room):
        return budget.fit(text, room)
    LOG.info("the model answered the chat instead of summarizing it, so Ember made the notes itself")
    return _digest(old_summary, rows, room)


def _is_summary(text: str, room: int) -> bool:
    """False for a text that ran out of room, or that is laid out as an answer: both lost Level 4 of a plan."""
    return len(text) <= room and len(_HEADING.findall(text)) < 2 and text.rstrip()[-1:] in ENDS


def _digest(old_summary: str, rows: list[dict[str, str]], room: int) -> str:
    """Notes without a model: what the user said, and the headings and first words of each answer. Each message
    gets an equal share, so the newest is never the one that is lost."""
    kept = budget.fit(old_summary, room // 3) if old_summary else ""
    each = max(MIN_DIGEST_CHARS, (room - len(kept)) // max(1, len(rows)) - 12)
    lines = [kept] if kept else []
    for row in rows[-max(1, (room - len(kept)) // (each + 12)):]:
        text = " ".join(str(row["content"]).split())
        if row["role"] == "assistant":
            heads = [h.strip("#* ") for h in _HEADING.findall(str(row["content"]))]
            text = "; ".join(heads) if len(heads) > 1 else text
        lines.append(f"{'User' if row['role'] == 'user' else 'Ember'}: {text[:each]}")
    return budget.fit("\n".join(lines), room)


def will_shorten(db_path: Path, ollama_url: str, model: str, conv_id: int, project: str, question: str) -> bool:
    """Whether this turn first has to shorten older messages, which is a model call of its own."""
    window = ollama.resolve_num_ctx(ollama_url, model)
    with connect(db_path) as conn:
        size = _chat_chars(conn, conv_id)
        room = budget.split_refs(budget.plan(model, window), size, not project)[1]
        return size > room and not _new_subject(conn, conv_id, question)


def _keep_count(rows: list[dict[str, str]], max_chars: int, ctx: int) -> int:
    """Newest turns left word for word: what fits half the room beside the summary, at least KEEP_LAST."""
    room = max(0, max_chars - budget.scale(MAX_SUMMARY_CHARS, ctx)) // 2
    count = used = 0
    for row in reversed(rows):
        used += len(row["content"])
        if used > room:
            break
        count += 1
    return max(KEEP_LAST, count)


def history(
    db_path: Path, ollama_url: str, model: str, conv_id: int, max_chars: int, ctx: int = 4096,
    fresh: bool = False,
) -> tuple[str, list[dict[str, str]], bool]:
    """(summary, recent turns, summarized_now). Compresses older turns when they don't fit.

    fresh: the newest message starts a subject of its own, so only it is sent. The older turns stay in the
    database and in the summary; they come back as soon as a message belongs with them again.
    """
    if fresh:
        return "", _newest_turn(db_path, conv_id, ctx), False
    with connect(db_path) as conn:
        conv = conn.execute("SELECT summary, summary_upto FROM conversations WHERE id = ?", (conv_id,)).fetchone()
        summary, upto = (str(conv["summary"]), int(conv["summary_upto"])) if conv else ("", 0)
        raw_rows = _rows(conn, conv_id, upto)
        rows = _with_actions(conn, conv_id, upto, raw_rows, ctx)
        newest = next((str(r["content"]) for r in reversed(raw_rows) if r["role"] == "user"), "")
        scratch = taskstate.for_summary(conn, conv_id, newest)
    size = len(summary) + sum(len(r["content"]) for r in rows)
    did = False
    keep = _keep_count(rows, max_chars, ctx)
    if size > max_chars and len(rows) > keep:
        old, rows = rows[:-keep], rows[-keep:]
        shorter = _summarize(ollama_url, model, summary, old, scratch, ctx)
        did = shorter is not None
        summary = shorter or summary or "(older messages left out this time to save space)"
        if shorter is not None:  # after a failure, the next turn tries again
            with connect(db_path) as conn:
                conn.execute(
                    "UPDATE conversations SET summary = ?, summary_upto = ? WHERE id = ?",
                    (summary, int(old[-1]["id"]), conv_id),
                )
    room = max(400, max_chars - len(summary))
    picked: list[dict[str, str]] = []
    for r in reversed(rows):  # newest first; the newest (the question) always goes in
        text = r["content"]
        if picked and len(text) > room:
            break
        text = text if len(text) <= room else text[: room // 2] + "\n…\n" + text[-room // 2 :]
        picked.append({"role": r["role"], "content": text, "id": r.get("id", "")})
        room -= len(text)
    picked.reverse()
    return summary, picked, did


def _newest_turn(db_path: Path, conv_id: int, window: int = 4096) -> list[dict[str, str]]:
    """The user's newest message by itself, with what its own commands did."""
    with connect(db_path) as conn:
        row = conn.execute(
            "SELECT id, role, content FROM messages WHERE conversation_id = ? ORDER BY id DESC LIMIT 1", (conv_id,),
        ).fetchone()
        if row is None or str(row["role"]) != "user":
            return []
        return _with_actions(conn, conv_id, int(row["id"]) - 1, [row], window)


REFERENCE_HEAD = "[Notes and reference material added by Ember for this reply, not typed by the user]"
REFERENCE_END = "[End of Ember's notes. The user's message follows.]"


def pin_system(system: str, memory_block: str) -> str:
    """The fixed start of a request. Nothing that changes from turn to turn belongs here."""
    return "\n\n".join(p for p in (system, memory_block) if p)


def with_reference(text: str, blocks: list[str]) -> str:
    """Put this turn's changing material in front of the newest message.

    Ollama reuses its reading of a request up to the first difference, so task notes,
    passages and code go after the instructions and history, never before them.
    """
    body = "\n\n".join(b for b in blocks if b)
    return f"{REFERENCE_HEAD}\n{body}\n{REFERENCE_END}\n\n{text}" if body else text


def without_reference(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The same messages with Ember's notes and passages taken out of the newest one.

    A model that has refused often hides behind the library: asked again with the passages gone, it answers from
    what it knows instead of quoting a fence-post table.
    """
    if not messages or messages[-1].get("role") != "user":
        return messages
    text = str(messages[-1].get("content") or "")
    head, mark, rest = text.partition(REFERENCE_END)
    if not mark or REFERENCE_HEAD not in head:
        return messages
    return [*messages[:-1], {**messages[-1], "content": rest.lstrip()}]


def add_reference(messages: list[dict[str, Any]], blocks: list[str]) -> None:
    if messages and messages[-1].get("role") == "user":
        messages[-1] = {**messages[-1], "content": with_reference(str(messages[-1].get("content") or ""), blocks)}


def ask_again(messages: list[dict[str, Any]]) -> None:
    """Put the question, and how to answer it, after a long text. Small models otherwise lose the
    question, or copy the text out until they run out of room."""
    if not messages or all(len(str(m.get("content") or "")) <= config.MAX_MESSAGE_CHARS for m in messages):
        return
    text = str(messages[-1].get("content") or "")
    asked, mark, _ = text[:MAX_ASKED_CHARS + 10].partition(followup.FILE_MARK)
    question = asked.strip() if mark else ""
    messages[-1] = {**messages[-1], "content": f"{text}\n\n{BRIEF}" + (f"\n{question}" if question else "")}


def last_reply(conn: sqlite3.Connection, conv_id: int) -> str:
    """Ember's newest answer, to see whether the new message carries on from it."""
    row = conn.execute(
        "SELECT content FROM messages WHERE conversation_id = ? AND role = 'assistant' ORDER BY id DESC LIMIT 1",
        (conv_id,),
    ).fetchone()
    return str(row["content"]) if row else ""


def _new_subject(conn: sqlite3.Connection, conv_id: int, question: str) -> bool:
    """Whether this message leaves the chat behind, so its turns would only mislead."""
    return followup.turned_page(question, followup.earlier(conn, conv_id), last_reply(conn, conv_id),
                                followup.ran_commands(conn, conv_id))


def _how_things_are(conn: sqlite3.Connection, conv_id: int, question: str) -> str:
    """What the user said about living without outside help, for a question that leaves the older turns behind.

    "I really need help with the collapse planning" shares no word with the message about the cul-de-sac before it,
    and sent without a word of that, it was refused. Who is there and what they have belongs with every later question.
    """
    said = "" if followup.about_computers(question) else survival.situation(conn, conv_id)
    if not said or said.strip() == question.strip():
        return ""
    return SITUATION_HEAD + budget.fit(said.partition(followup.FILE_MARK)[0].strip(), SITUATION_CHARS)


def _earlier_question(conn: sqlite3.Connection, conv_id: int) -> str:
    row = conn.execute(
        "SELECT content FROM messages WHERE conversation_id = ? AND role = 'user' ORDER BY id DESC LIMIT 1 OFFSET 1",
        (conv_id,),
    ).fetchone()
    return str(row["content"]) if row else ""


def _find_code(
    data_dir: Path, ollama_url: str, project: str, question: str, room: int, notices: list[str]
) -> list[dict[str, Any]]:
    if not project:
        return []
    if code_index.refresh_async(data_dir, ollama_url, project):
        notices.append(f"Indexing {project}'s code in the background; code search improves when it's done.")
    try:
        return code_index.search(data_dir, ollama_url, project, question, room)
    except (RuntimeError, OSError, sqlite3.Error) as exc:
        LOG.warning("code search failed: %s", exc)
        return []


def _recall(db_path: Path, conv_id: int, question: str, room: int) -> str:
    with connect(db_path) as conn:
        return recall.older(conn, conv_id, question, room)


def prepare(
    db_path: Path,
    data_dir: Path,
    ollama_url: str,
    model: str,
    conv_id: int,
    project: str,
    question: str,
    system: str,
    kb_context: str | None,
) -> Prepared:
    window = ollama.resolve_num_ctx(ollama_url, model)
    plan = budget.plan(model, window)
    mem_room = budget.scale(memory.MAX_PROMPT_CHARS, window)
    notices: list[str] = []
    with connect(db_path) as conn:
        fresh = _new_subject(conn, conv_id, question)
        refs_room, past_room = budget.split_refs(plan, _chat_chars(conn, conv_id), not project)
        asked_chars = _newest_chars(conn, conv_id)
        state = taskstate.load(conn, conv_id)
        scratch = taskstate.for_question(state, question, project, fresh)
        mem = memory.for_conversation(conn, conv_id, mem_room)
        mem_left = memory.left_out(conn, conv_id, mem_room)
        prior = _earlier_question(conn, conv_id)
        found, names = records.for_turn(conn, conv_id, question, prior,
                                        min(budget.scale(records.LOOKUP_CHARS, window), refs_room // 2))
        full = followup.in_full(question, followup.earlier(conn, conv_id))
        results = [*wiring.advise(full), *calc.work(question, prior, records.owned_by_conversation(conn, conv_id))]
        offer_note = offers.note(conn, conv_id)
        now = _how_things_are(conn, conv_id, question) if fresh else ""
    anchor = followup.anchor_line(question, state.get("open_question") or prior, str(state.get("goal") or ""))
    system = pin_system(budget.fit(system, plan.chars("system")), mem)  # memory has its own limit
    live = budget.fit("\n\n".join(p for p in (scratch, anchor) if p), plan.chars("system") // 2)
    note_text = budget.fit(notes.get(data_dir, project)["text"], plan.chars("notes")) if project else ""
    if names:
        notices.append(f"Checked records: {', '.join(names[:8])}{'…' if len(names) > 8 else ''}")
    refs_room -= len(found)
    if mem_left:
        notices.append(f"{mem_left} memory note(s) did not fit at this context size and were not sent.")
    notices.extend(f"Calculated by Ember: {r}" for r in results)
    kb_text = budget.fit(kb_context, refs_room // 2 if project else refs_room) if kb_context else ""
    chunks = _find_code(data_dir, ollama_url, project, question, refs_room - len(kb_text), notices)
    code_text = code_index.format_chunks(chunks)
    summary, past, did = history(db_path, ollama_url, model, conv_id, past_room, window, fresh)
    said = _recall(db_path, conv_id, question, max(0, refs_room - len(kb_text) - len(code_text))) if summary else ""
    parts = [system, f"Project notes ({project}):\n{note_text}" if note_text else "",
             f"{SUMMARY_HEAD}{summary}" if summary else "", now]
    messages: list[dict[str, Any]] = [{"role": "system", "content": "\n\n".join(p for p in parts if p)}, *past]
    ask_again(messages)
    add_reference(messages, [code_text, kb_text, said, found, calc.block(results), offer_note, live])
    if past and len(past[-1]["content"]) < asked_chars:
        notices.append("Your message was too long for this context size, so its middle was left out. "
                       "Pick a bigger Context or send it in parts.")
    hist_text = summary + now + "".join(m["content"] for m in past)
    use = budget.usage(plan, {
        "system": system + live, "notes": note_text, "refs": code_text + kb_text + found, "history": hist_text + said,
    })
    return Prepared(messages, use, chunks, did, notices)
