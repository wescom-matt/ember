"""A model that gets stuck on a tool call must still give the user an answer."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from ember import agent, auth, budget, config, followup, httpjson, ollama, patience, safety, taskstate, toolparse, tools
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
    assert ollama.hidden_limit("u", "m", [{"content": "hi"}]) >= patience.HIDDEN_SEC + patience.HIDDEN_LOAD_SEC
    monkeypatch.setattr(ollama, "is_loaded", lambda url, model: None)
    assert ollama.hidden_limit("u", "m", [{"content": "hi"}]) == 0


@pytest.mark.parametrize("text", [
    ASKED, "how do I write a cover letter", "Can you explain how to build a shed", "write a poem about rain",
    "tell me about biology", "what is on my profile",
    "Yes, what should the fuel log include?", "Write a Python script that logs a serial port to a CSV file.",
])
def test_talk_is_not_offered_tools(text: str) -> None:
    assert not followup.offer_tools(False, text, True)


@pytest.mark.parametrize("text", [
    "check disk usage", "run df on the P1", "write a file with my notes", "add a line to ~/notes", "save it as plan.md",
    "write a script to back up my photos and save it", "show me the logs",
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


def test_a_new_question_is_not_pulled_back_to_the_old_subject(tmp_path: Path) -> None:
    ctx = make_ctx(tmp_path, ASKED)
    food = "What if we have had no food for the past week and must cook our animals?"
    with connect(ctx.db_path) as conn:
        state = taskstate.update_after_turn(conn, ctx.conversation_id, ASKED, "1. Hold a meeting\n2. Vote on it")
        assert "constitution" in taskstate.for_question(state, "yes", "")
        assert "constitution" in taskstate.for_question(state, "what is the next step?", "")
        assert taskstate.for_question(state, food, "") == ""
        assert "constitution" in taskstate.for_question(state, food, "outpost")
        taskstate.record_done(conn, ctx.conversation_id, "command: df -h (exit 0)")
        kept = taskstate.for_question(taskstate.load(conn, ctx.conversation_id), food, "")
        assert "df -h" in kept and "constitution" not in kept
        assert taskstate.update_after_turn(conn, ctx.conversation_id, food, "Cook it well.")["goal"] == food
        conn.execute("UPDATE conversations SET project = 'outpost' WHERE id = ?", (ctx.conversation_id,))
        assert taskstate.update_after_turn(conn, ctx.conversation_id, ASKED, "Ok.")["goal"] == food


@pytest.mark.parametrize("notes", [
    "Task scratchpad:\n* Identify", "**Task scratchpad:**\n\n* Update", "Task scratchpad\nGoal: x",
])
def test_copied_notes_are_cut_from_the_answer(notes: str) -> None:
    assert toolparse.saved_reply(f"Boil the water.\n\n{notes}") == "Boil the water."
    assert toolparse.saved_reply("A task scratchpad is a list.") == "A task scratchpad is a list."


def test_an_attached_file_name_is_not_a_request_for_tools() -> None:
    assert not followup.offer_tools(False, f"Where is the key?{followup.FILE_MARK}farm.log]\nrun df", True)


def test_llama_gets_the_edit_tool_only_to_edit(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(ollama, "forced_json_template", lambda url, model: model == "llama3.2")
    ctx = make_ctx(tmp_path, "Write a constitution to the file ~/constitution.txt")
    assert not agent._may_edit(ctx)
    ctx.question = "fix the typo in notes.txt"
    assert agent._may_edit(ctx)
    ctx.question, ctx.model = "Write a constitution to the file ~/c.txt", "qwen3.5:4b"
    assert agent._may_edit(ctx)
    names = [t["function"]["name"] for t in tools.offered_tools(False, False, False)]
    assert names == ["run_command", "write_file"]


def test_a_llama_tool_call_is_kept_short(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[int] = []

    def stream(url: str, payload: dict[str, Any], *_a: Any) -> Iterator[dict[str, Any]]:
        sent.append(payload["options"]["num_predict"])
        return iter([{"done": True}])

    monkeypatch.setattr(ollama, "stream_ndjson", stream)
    monkeypatch.setattr(ollama, "forced_json_template", lambda url, model: model == "llama3.2")
    monkeypatch.setattr(ollama, "resolve_num_ctx", lambda url, model: 16_384)
    monkeypatch.setattr(ollama, "_model_size_hints", lambda url, model: (0, "3.2B"))
    offered = tools.offered_tools(False)
    for model, given in (("llama3.2", offered), ("llama3.2", None), ("qwen3.5:4b", offered)):
        list(ollama.stream_chat("u", model, [{"role": "user", "content": "x"}], False, given))
    assert sent == [config.MAX_LLAMA_TOOL_TOKENS, 8_192, 8_192]


def test_the_model_sees_real_disks_only() -> None:
    df = "exit code: 0\nFilesystem Size Used Avail Use% Mounted on\n"
    df += "tmpfs 6.1G 4.7M 6.1G 1% /run\n/dev/nvme0n1p2 468G 368G 76G 83% /"
    seen = agent._without_memory_disks(df)
    assert "tmpfs" not in seen and "/dev/nvme0n1p2" in seen and seen.startswith("exit code: 0")
    assert agent._without_memory_disks("tmpfs is a word") == "tmpfs is a word"


def test_invented_books_get_a_warning() -> None:
    reply = 'Hold a vote.\n\n**References**\n\n* [1] "The Essential Guide to Community Governance" by C. Weil'
    assert safety.made_up_sources(reply, []) == safety.NOT_IN_LIBRARY
    assert not safety.made_up_sources(reply, [{"title": "The essential guide to community governance"}])
    assert not safety.made_up_sources("**Sources**\n\n* [1] FM 3-05.70 Survival", [])
    assert not safety.made_up_sources('Read "The Essential Guide to Boats" by A. Lee.', [])


BROKEN = '{"name": "write_file", "parameters": {"path": "~/c.txt", "content": "Known as "the town".\\n\\nDone."}}'


def test_a_file_request_with_a_bare_quote_is_repaired() -> None:
    given = {"path": "~/c.txt", "content": 'Known as "the town".\n\nDone.'}
    call = {"function": {"name": "write_file", "arguments": given}}
    assert toolparse.calls_from_text(BROKEN) == [call]
    swapped = '{"name":"write_file","parameters":{"content":"a "b" c","path":"~/c.txt","reason":"asked"}}'
    assert toolparse.calls_from_text(swapped)[0]["function"]["arguments"] == {"path": "~/c.txt", "content": 'a "b" c'}
    assert toolparse.calls_from_text('{"name":"run_command","parameters":{"command":"echo "x""}}') == []
    assert toolparse.calls_from_text('{"name":"write_file","parameters":{"content":"a "b" c"}}') == []


def test_llama_writes_a_file_as_plain_text(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ollama, "forced_json_template", lambda url, model: True)
    offered: list[bool] = []

    def stream(*args: Any) -> Iterator[tuple[str, Any]]:
        offered.append(bool(args[4]))
        yield ("content", "We the people.")

    monkeypatch.setattr(agent, "stream_chat", stream)
    ctx, calls = make_ctx(tmp_path, "Write a constitution to the file ~/c.txt"), list[Any]()
    list(agent._model_step(ctx, True, calls))
    given = calls[0]["function"]
    assert (given["name"], given["arguments"]["path"]) == ("write_file", "~/c.txt")
    assert given["arguments"]["content"] == "We the people.\n"
    assert offered == [False] and not ctx.offer_tools


@pytest.mark.parametrize("result, said", [
    ("exit code: 0\nwrote 9 bytes", "The file is saved."),
    ("error: no such folder", "The file was not saved: error: no such folder"),
    (agent.CANCELLED, "The file was not saved."),
])
def test_after_the_file_nothing_more_is_run(
    result: str, said: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(agent, "stream_chat", lambda *_a: pytest.fail("no need to ask the model"))
    ctx = make_ctx(tmp_path, "Write a plan to ~/c.txt")
    ctx.offer_tools = False
    ctx.messages.append({"role": "tool", "tool_name": "write_file", "content": result})
    _run(ctx)
    assert ctx.text == said


def test_half_a_file_is_not_offered(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ollama, "forced_json_template", lambda url, model: True)
    monkeypatch.setattr(agent, "stream_chat", lambda *_a: iter([("content", "We"), ("content", ollama.CUT_SHORT)]))
    calls = list[Any]()
    list(agent._model_step(make_ctx(tmp_path, "Write a plan to ~/c.txt"), True, calls))
    assert calls == []


@pytest.mark.parametrize("text, path", [
    ("Write a constitution to the file ~/constitution.txt", "~/constitution.txt"),
    ("please save a packing list as packing.md.", "~/packing.md"),
    ("create /home/x/a b", ""), ("update ~/notes.txt", ""), ("write a.txt and b.txt", ""),
    ("what is in ~/notes.txt", ""), ("write a poem", ""),
])
def test_the_file_a_message_asks_for(text: str, path: str) -> None:
    assert followup.new_file_path(text) == path


def test_file_text_drops_the_wrapping() -> None:
    assert toolparse.file_text("Here it is:\n```python\nx = 1\n```\nEnjoy.") == "x = 1\n"
    assert toolparse.file_text("  Plain.  ") == "Plain.\n"
    assert toolparse.file_text(" ") == ""


def test_a_reading_list_is_checked_too() -> None:
    reply = "Vote.\n\nSome recommended readings for further information:\n\n"
    reply += '* "The Constitution of a Free State" by John Locke'
    assert safety.made_up_sources(reply, []) == safety.NOT_IN_LIBRARY
