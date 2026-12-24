"""A model that gets stuck on a tool call must still give the user an answer."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from ember import agent, auth, budget, followup, httpjson, ollama, patience
from ember.agent import AgentCtx
from ember.db import connect, init_db, now
from ember.httpjson import SilentError
from ember.vault import Vault

ASKED = "How to write a constitution for a local off grid comunity"
HALF_CALL = '{"name":"edit_file","parameters":{"path":"~/constitution.txt","patch":"' + "\\n" * 50


class Script:
    """First call gets stuck; the second answers. Keeps what each was sent."""

    def __init__(self, stuck: str) -> None:
        self.stuck = stuck
        self.offered: list[bool] = []
        self.limits: list[int] = []
        self.last: list[str] = []

    def __call__(
        self, url: str, model: str, messages: list[dict[str, Any]], think: bool, tools: Any = None, silent: int = 0
    ) -> Iterator[tuple[str, Any]]:
        self.offered.append(bool(tools))
        self.limits.append(silent)
        self.last.append(str(messages[-1]["content"]))
        if len(self.offered) > 1:
            yield ("content", "Start with a preamble.")
        elif self.stuck == "silent":
            raise SilentError("request timed out")
        else:
            yield ("content", HALF_CALL)
            yield ("content", ollama.CUT_SHORT)


@pytest.fixture(autouse=True)
def _no_ollama(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ollama, "wait_status", lambda *_a: "Working…")
    monkeypatch.setattr(ollama, "hidden_limit", lambda *_a: 0)


def make_ctx(tmp_path: Path, question: str) -> AgentCtx:
    db = tmp_path / "ember.db"
    init_db(db)
    with connect(db) as conn:
        user = conn.execute("SELECT id FROM users").fetchone()
        uid = int(user["id"]) if user else auth.create_user(conn, "rain", "user-pass-12345", is_admin=False)
        conv = conn.execute(
            "INSERT INTO conversations (user_id, title, model, kb, created_at, updated_at) "
            "VALUES (?, 't', 'm', '', ?, ?)",
            (uid, now(), now()),
        ).lastrowid
    return AgentCtx(db, "u", Vault(tmp_path / "k"), uid, int(conv or 0), 0, "llama3.2", False, 0,
                    messages=[{"role": "user", "content": question}], question=question)


def _run(ctx: AgentCtx) -> tuple[list[dict[str, Any]], str]:
    events = [json.loads(line) for line in agent.run_agent(ctx)]
    return events, "".join(e["t"] for e in events if e["type"] == "token")


@pytest.mark.parametrize("stuck", ["silent", "cut"])
def test_a_stuck_tool_call_is_asked_again_in_plain_words(
    stuck: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = Script(stuck)
    monkeypatch.setattr(agent, "stream_chat", script)
    ctx = make_ctx(tmp_path, ASKED)
    events, shown = _run(ctx)
    assert script.offered == [True, False]
    assert script.last[1] == followup.PLAIN_RETRY
    assert shown == "Start with a preamble." == ctx.text.strip()
    assert [e["text"] for e in events if e["type"] == "notice"] == [agent.STUCK]
    assert not [e for e in events if e["type"] == "error"]


def test_silence_without_tools_is_still_an_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(agent, "stream_chat", Script("silent"))
    ctx = make_ctx(tmp_path, ASKED)
    ctx.offer_tools = False
    events, _ = _run(ctx)
    assert [e["message"] for e in events if e["type"] == "error"] == ["Stopped: request timed out"]


def test_an_answer_that_starts_with_a_brace_is_shown(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(agent, "stream_chat", lambda *_a: iter([("content", "{1, 2}"), ("content", " is a set.")]))
    assert _run(make_ctx(tmp_path, ASKED))[1] == "{1, 2} is a set."


def test_the_short_wait_is_only_for_optional_tools(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ollama, "hidden_limit", lambda *_a: 90)
    limits = []
    for question, commands in ((ASKED, False), (ASKED, True), ("edit notes.txt and add a title", False)):
        script = Script("silent")
        monkeypatch.setattr(agent, "stream_chat", script)
        ctx = make_ctx(tmp_path, question)
        ctx.commands_on = commands
        _run(ctx)
        limits.append(script.limits[0])
    assert limits == [90, 0, 0]


def test_hidden_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.undo()
    assert patience.hidden_limit(3.2, 16_384, 2_600) == 60 + 3 * 2_600 // 125
    monkeypatch.setattr(ollama, "is_loaded", lambda url, model: False)
    assert ollama.hidden_limit("u", "m", [{"content": "hi"}]) == 0  # loading takes its own time


@pytest.mark.parametrize("text", [
    ASKED, "how do I write a cover letter", "Can you explain how to build a shed", "write a poem about rain",
    "tell me about biology", "what is on my profile",
])
def test_talk_is_not_offered_tools(text: str) -> None:
    assert not followup.offer_tools(False, text, True)


@pytest.mark.parametrize("text", [
    "check disk usage", "run df on the P1", "write a file with my notes", "add a line to ~/notes", "save it as plan.md",
    "write a script to back up my photos", "show me the logs",
])
def test_work_is_offered_tools(text: str) -> None:
    assert followup.offer_tools(False, text, True)


def test_no_reply_can_run_for_ever() -> None:
    assert [budget.reply_tokens(w) for w in (4_096, 16_384, 131_072)] == [4_096, 8_192, 16_384]


def test_a_time_out_is_a_silent_error(monkeypatch: pytest.MonkeyPatch) -> None:
    class Quiet:
        def readline(self, _n: int) -> bytes:
            raise TimeoutError

    with pytest.raises(SilentError):
        list(httpjson._read_ndjson(Quiet(), 5, 5, 10))
