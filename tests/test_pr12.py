"""PR #12: Llama tool gating, task scratchpad, short follow-ups, actions, num_ctx."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ember import actnotes, agent, budget, context, followup, ollama, taskstate, toolparse
from ember.db import SCHEMA_VERSION, connect, init_db
from tests.conftest import ADMIN_PW, login
from tests.test_exec import Script, _events

pytest_plugins = ["tests.test_exec"]

LLAMA_TEMPLATE = (
    "Given the following functions, please respond with a JSON for a function call "
    'with its proper arguments that best answers the given prompt.\n'
    'Respond in the format {"name": function name, "parameters": dictionary of argument name '
    "and its value}.\nQuestion: {{ .Content }}"
)


@pytest.fixture(autouse=True)
def _clear_ollama_cache() -> Any:
    ollama.clear_meta_cache()
    yield
    ollama.clear_meta_cache()


def _conv(client: TestClient) -> int:
    return int(client.post("/api/conversations", json={"kb": "none"}).json()["id"])


def _plain(client: TestClient, conv: int, content: str, **extra: Any) -> list[dict[str, Any]]:
    body = {"content": content, "model": extra.pop("model", "qwen3.5-9b-4k"), "kb": extra.pop("kb", "none"), **extra}
    response = client.post(f"/api/conversations/{conv}/messages", json=body)
    assert response.status_code == 200, response.text
    return _events(response.text)


class ToolText:
    """Emit a raw JSON tool call as reply text, then a plain follow-up."""

    def __init__(self, blob: str, after: str = "Continuing the plan in plain text.") -> None:
        self.blob = blob
        self.after = after
        self.n = 0
        self.seen: list[Any] = []
        self.tools_offered: list[bool] = []

    def __call__(
        self, base: str, model: str, messages: list[dict[str, Any]], think: bool, tools: Any = None
    ) -> Iterator[tuple[str, Any]]:
        self.seen.append(json.loads(json.dumps(messages)))
        self.tools_offered.append(bool(tools))
        self.n += 1
        if self.n == 1:
            yield ("content", self.blob)
        else:
            yield ("content", self.after)


def test_short_followup_and_tool_gating() -> None:
    assert followup.is_short_followup("yes")
    assert followup.is_short_followup("OK.")
    assert followup.is_short_followup("1")
    assert followup.is_greeting("hello?")
    assert not followup.offer_tools(False, "hello?", True)
    assert not followup.offer_tools(False, "yes", True)
    assert followup.offer_tools(True, "hello?", True)
    assert followup.offer_tools(False, "check disk usage on the P1", True)
    assert not followup.offer_tools(False, "what is a resistor?", False)
    assert followup.kb_search_query("yes", "draft a 5-point plan", "hello") == "draft a 5-point plan"
    assert followup.kb_search_query("yes", "", "") is None
    line = followup.anchor_line("yes", "Gather more info or start implementing?", "provisional government")
    assert "previous question" in line and "provisional government" in line
    assert followup.is_degenerate_write("yes", "yes.txt", "yes")
    assert followup.is_degenerate_write("hello?", "~/hello.txt", "hello")
    assert not followup.is_degenerate_write("write notes", "~/notes.txt", "full plan")


def test_llama_plain_chat_does_not_attach_tools(
    exec_client: TestClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ollama, "forced_json_template", lambda *_a: True)
    script = Script(["Hello. How can I help?"])
    monkeypatch.setattr(agent, "stream_chat", script)
    events = _plain(exec_client, _conv(exec_client), "why is the sky blue?")
    assert script.tools_offered == [False]
    assert not any(e["type"] == "action" for e in events)
    system = script.seen[0][0]["content"]
    assert "Tools:" not in system


def test_commands_toggle_keeps_tools_on_llama(
    exec_client: TestClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ollama, "forced_json_template", lambda *_a: True)
    script = Script(["Hi."])
    monkeypatch.setattr(agent, "stream_chat", script)
    _plain(
        exec_client, _conv(exec_client), "why is the sky blue?", exec=True,
        target_id=exec_client.target_id,  # type: ignore[attr-defined]
    )
    assert script.tools_offered[0] is True


def test_degenerate_write_file_is_refused_and_retried(
    exec_client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    target = Path.home() / "yes.txt"
    target.unlink(missing_ok=True)
    blob = '{"name": "write_file", "parameters": {"path": "yes.txt", "content": "yes"}}'
    script = ToolText(blob, "Yes — I will continue the 5-point plan.")
    monkeypatch.setattr(agent, "stream_chat", script)
    conv = _conv(exec_client)
    events = _plain(exec_client, conv, "yes", exec=True, target_id=exec_client.target_id)  # type: ignore[attr-defined]
    assert not any(e["type"] in ("action", "confirm") for e in events)
    assert not target.exists()
    assert script.n >= 2
    detail = exec_client.get(f"/api/conversations/{conv}").json()
    saved = detail["messages"][-1]["content"]
    assert "write_file" not in saved
    assert "parameters" not in saved
    assert "5-point plan" in saved


def test_toolparse_parameters_alias_and_strip() -> None:
    recovered = toolparse.calls_from_text(
        '{"name": "write_file", "parameters": {"path": "~/proj/hello.txt", "content": "hello"}}'
    )
    assert recovered[0]["function"]["arguments"]["path"] == "~/proj/hello.txt"
    name, args, err = toolparse.parse_call(
        {"function": {"name": "run_command", "parameters": {"command": "df -h"}}}
    )
    assert err == "" and name == "run_command" and args["command"] == "df -h"
    still = toolparse.calls_from_text('{"name": "run_command", "arguments": {"command": "uname -a"}}')
    assert still[0]["function"]["arguments"]["command"] == "uname -a"
    cleaned, dropped = toolparse.strip_tool_blobs(
        'Sure.\n{"name": "write_file", "parameters": {"path": "yes.txt", "content": "yes"}}\n'
    )
    assert dropped and "write_file" not in cleaned and "Sure." in cleaned
    assert toolparse.saved_reply('{"name": "write_file", "parameters": {"path": "x", "content": "y"}}') == (
        toolparse.DROPPED_NOTICE
    )


def test_schema_8_scratchpad_is_idempotent(tmp_path: Path) -> None:
    db = tmp_path / "ember.db"
    init_db(db)
    init_db(db)
    with connect(db) as conn:
        version = conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
        assert version["value"] == str(SCHEMA_VERSION)
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert "task_state" in tables
        conn.execute(
            "INSERT INTO users(username, pw_hash, is_admin, created_at) VALUES ('m', 'x', 1, 1)"
        )
        conn.execute(
            "INSERT INTO conversations(id, user_id, title, model, kb, created_at, updated_at) "
            "VALUES (1, 1, 't', 'm', 'none', 0, 0)"
        )
        taskstate.update_after_turn(
            conn, 1, "Draft a provisional government plan for the valley",
            "Here is a 5-point plan.\n1. Secure water\n2. Open radio net\nGather more info or start implementing?",
        )
        state = taskstate.load(conn, 1)
        assert "provisional government" in state["goal"]
        assert state["open_question"].endswith("?")
        assert len(state["plan"]) >= 2
        rendered = taskstate.render(state)
        assert rendered.startswith("Task scratchpad:")
        assert len(rendered) <= taskstate.MAX_RENDER
        taskstate.update_after_turn(conn, 1, "yes", "Starting with water.")
        again = taskstate.load(conn, 1)
        assert again["goal"] == state["goal"]
        assert again["decisions"]


def test_scratchpad_pinned_in_plain_and_unified_turns(
    exec_client: TestClient, monkeypatch: pytest.MonkeyPatch, settings: Any,
) -> None:
    script = Script(["Plan ready. Gather more info or start implementing?"])
    monkeypatch.setattr(agent, "stream_chat", script)
    conv = _conv(exec_client)
    _plain(exec_client, conv, "Draft a provisional government plan for the valley")
    with connect(settings.db_path) as conn:
        state = taskstate.load(conn, conv)
        assert "provisional government" in state["goal"]
    script2 = Script(["Continuing."])
    monkeypatch.setattr(agent, "stream_chat", script2)
    _plain(exec_client, conv, "yes")
    newest = [m for m in script2.seen[0] if m["role"] == "user"][-1]["content"]
    assert "Task scratchpad:" in newest
    assert "provisional government" in newest
    assert "previous question" in newest


def test_plain_run_turn_pins_scratchpad(
    client: TestClient, fake_ollama: dict[str, Any], settings: Any,
) -> None:
    login(client, "matt", ADMIN_PW)
    client.put("/api/admin/exec", json={"exec_enabled": False})
    conv = _conv(client)
    first = client.post(
        f"/api/conversations/{conv}/messages",
        json={"content": "Draft a provisional government plan for the valley", "model": "qwen3.5-9b-4k", "kb": "none"},
    )
    assert first.status_code == 200
    second = client.post(
        f"/api/conversations/{conv}/messages",
        json={"content": "yes", "model": "qwen3.5-9b-4k", "kb": "none"},
    )
    assert second.status_code == 200
    newest = fake_ollama["messages"][-1]["content"]
    assert "Task scratchpad:" in newest
    assert "previous question" in newest


def test_short_followup_rewrites_kb_search(
    exec_client: TestClient, monkeypatch: pytest.MonkeyPatch, kb: Any,
) -> None:
    script = Script(["Need more detail on the radio net?"])
    monkeypatch.setattr(agent, "stream_chat", script)
    conv = _conv(exec_client)
    _plain(exec_client, conv, "Draft a provisional government plan for the valley", kb="nomad")
    kb.queries.clear()
    script2 = Script(["Continuing with the radio net."])
    monkeypatch.setattr(agent, "stream_chat", script2)
    _plain(exec_client, conv, "yes", kb="nomad")
    assert kb.queries
    assert kb.queries[-1] != "yes"
    assert "provisional government" in kb.queries[-1]


def test_actions_feed_next_turn_and_scrub_secrets(
    exec_client: TestClient, monkeypatch: pytest.MonkeyPatch, settings: Any,
) -> None:
    script = Script([{"command": "echo ember-hello", "reason": "test"}, "It printed ember-hello."])
    monkeypatch.setattr(agent, "stream_chat", script)
    conv = _conv(exec_client)
    _plain(exec_client, conv, "say hello", exec=True, target_id=exec_client.target_id)  # type: ignore[attr-defined]
    secret = "hunter2-action-secret"
    from ember import credmem
    credmem.remember(1, conv, "", secret)
    with connect(settings.db_path) as conn:
        user_msg = conn.execute(
            "SELECT id FROM messages WHERE conversation_id = ? AND role = 'user' ORDER BY id LIMIT 1",
            (conv,),
        ).fetchone()
        conn.execute(
            "UPDATE actions SET output = ? WHERE conversation_id = ?",
            (f"token {secret} leaked", conv),
        )
        notes = actnotes.notes_by_message(conn, conv, 0, 1)
        blob = "\n".join(notes.values())
        assert "echo ember-hello" in blob
        assert secret not in blob
        assert len(blob) <= actnotes.MAX_NOTES_CHARS
        assert int(user_msg["id"]) in notes
    script2 = Script(["Already ran that."])
    monkeypatch.setattr(agent, "stream_chat", script2)
    _plain(exec_client, conv, "what did you just run?", exec=True, target_id=exec_client.target_id)  # type: ignore[attr-defined]
    hist = json.dumps(script2.seen[0])
    assert "echo ember-hello" in hist
    assert "[ember]" in hist


def test_num_ctx_resolution_and_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    ollama.clear_meta_cache()
    monkeypatch.setattr(ollama, "declared_context", lambda *_a: 16384)
    monkeypatch.setattr(ollama, "running_context", lambda *_a: None)
    assert ollama.resolve_num_ctx("http://127.0.0.1:11434", "custom") == 16384

    monkeypatch.setattr(ollama, "declared_context", lambda *_a: None)
    assert ollama.resolve_num_ctx("http://127.0.0.1:11434", "qwen3.5-9b-4k") == 4096
    assert ollama.resolve_num_ctx("http://127.0.0.1:11434", "qwen3.5-9b-8k") == 8192

    monkeypatch.setattr(ollama, "running_context", lambda *_a: 8192)
    assert ollama.resolve_num_ctx("http://127.0.0.1:11434", "llama3.1:8b") == 8192
    monkeypatch.setattr(ollama, "running_context", lambda *_a: 32768)
    assert ollama.resolve_num_ctx("http://127.0.0.1:11434", "llama3.1:8b") == 8192
    monkeypatch.setattr(ollama, "running_context", lambda *_a: None)
    assert ollama.resolve_num_ctx("http://127.0.0.1:11434", "llama3.1:8b") == 8192
    assert budget.plan("llama3.1:8b", 8192).ctx == 8192
    assert budget.plan("llama3.1:8b", 8192).tokens["refs"] > budget.plan("qwen3.5-9b-4k").tokens["refs"]


def test_stream_chat_sends_num_ctx(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: dict[str, Any] = {}

    def fake(_url: str, payload: dict[str, Any], *_a: object) -> list[dict[str, object]]:
        sent.update(payload)
        return [{"done": True}]

    monkeypatch.setattr(ollama, "stream_ndjson", fake)
    monkeypatch.setattr(ollama, "resolve_num_ctx", lambda *_a: 8192)
    list(ollama.stream_chat("http://127.0.0.1:11434", "llama3.1:8b", [{"role": "user", "content": "hi"}], False))
    assert sent["options"]["num_ctx"] == 8192
    assert sent["think"] is False


def test_forced_template_from_show_and_name_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    ollama.clear_meta_cache()
    monkeypatch.setattr(ollama, "show_model", lambda *_a: {"template": LLAMA_TEMPLATE})
    assert ollama.forced_json_template("http://127.0.0.1:11434", "custom")
    monkeypatch.setattr(ollama, "show_model", lambda *_a: {})
    assert ollama.forced_json_template("http://127.0.0.1:11434", "llama3.1:8b")
    assert not ollama.forced_json_template("http://127.0.0.1:11434", "qwen3.5-9b-4k")


def test_summarization_keeps_task_and_latest_turns(settings: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    init_db(settings.db_path)
    with connect(settings.db_path) as conn:
        conn.execute(
            "INSERT INTO users(username, pw_hash, is_admin, created_at) VALUES ('uu', 'x', 1, 1)"
        )
        conn.execute(
            "INSERT INTO conversations(id, user_id, title, model, kb, created_at, updated_at) "
            "VALUES (1, 1, 't', 'm', 'none', 0, 0)"
        )
        for i in range(10):
            conn.execute(
                "INSERT INTO messages(conversation_id, role, content, created_at) VALUES (1, ?, ?, 0)",
                ("user" if i % 2 == 0 else "assistant", f"message {i} " + ("go on " if i == 8 else "") + "x" * 600),
            )
        taskstate.update_after_turn(conn, 1, "Keep the valley radio net running overnight", "Working on it.")
    seen: dict[str, str] = {}

    def fake_complete(_url: str, _model: str, messages: list[dict[str, str]], _n: int) -> str:
        seen["system"] = messages[0]["content"]
        seen["user"] = messages[1]["content"]
        return "Goal: valley radio net. Open question: none."

    monkeypatch.setattr(ollama, "complete", fake_complete)
    summary, past, did = context.history(settings.db_path, "", "m", 1, 3000)
    assert did and len(past) == context.KEEP_LAST
    assert past[-1]["content"].startswith("message 9")
    assert "active task goal" in seen["system"]
    assert "valley radio net" in seen["user"]
    assert "message 9" not in seen["user"]
    assert summary.startswith("Goal:")


def test_prepare_counts_scratchpad_and_memory(settings: Any) -> None:
    init_db(settings.db_path)
    with connect(settings.db_path) as conn:
        conn.execute(
            "INSERT INTO users(username, pw_hash, is_admin, created_at) VALUES ('uu', 'x', 1, 1)"
        )
        conn.execute(
            "INSERT INTO conversations(id, user_id, title, model, kb, created_at, updated_at) "
            "VALUES (1, 1, 't', 'qwen3.5-9b-4k', 'none', 0, 0)"
        )
        conn.execute("INSERT INTO messages(conversation_id, role, content, created_at) VALUES (1, 'user', 'q', 0)")
        conn.execute(
            "INSERT INTO user_memory(user_id, title, body, created_at, updated_at) "
            "VALUES (1, 'P1 role', 'ThinkPad workshop box', 1, 1)"
        )
        taskstate.update_after_turn(conn, 1, "Draft a provisional government plan for the valley", "Ready?")
    prep = context.prepare(
        settings.db_path, settings.data_dir, "", "qwen3.5-9b-4k", 1, "", "yes", "SYSTEM", None,
    )
    system, newest = prep.messages[0]["content"], prep.messages[-1]["content"]
    assert "Task scratchpad:" in newest
    assert "ThinkPad workshop box" in system
    assert "previous question" in newest
    assert prep.usage["system"] > 0
    assert prep.usage["ctx"] == 4096


def test_offline_num_ctx_does_not_fail_turn(monkeypatch: pytest.MonkeyPatch) -> None:
    ollama.clear_meta_cache()

    def boom(*_a: object, **_k: object) -> dict[str, Any]:
        raise RuntimeError("offline")

    monkeypatch.setattr(ollama, "call_json", boom)
    assert ollama.resolve_num_ctx("http://127.0.0.1:11434", "llama3.1:8b") == 8192
    assert ollama.declared_context("http://127.0.0.1:11434", "llama3.1:8b") is None
