"""PR #11: unified host routing, approvals, sudo, memory, and 9B tool recovery."""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ember import agent, credmem, hostpick, memory, ollama, toolparse
from ember.db import SCHEMA_VERSION, connect, init_db
from ember.exec_cmd import run_on_target
from ember.runner import RunResult, Secret, TargetSpec
from tests.conftest import ADMIN_PW, login
from tests.test_exec import Script, _events

pytest_plugins = ["tests.test_exec"]

SUDO_SECRET = "sudo-secret-pr11"
SSH_SECRET = "ssh-secret-pr11"


@pytest.fixture(autouse=True)
def _clear_held() -> Any:
    credmem.clear_all()
    yield
    credmem.clear_all()


def _conv(client: TestClient) -> int:
    return int(client.post("/api/conversations", json={"kb": "none"}).json()["id"])


def _plain(client: TestClient, conv: int, content: str, **extra: Any) -> list[dict[str, Any]]:
    body = {"content": content, "model": "qwen3.5-9b-4k", "kb": "none", **extra}
    response = client.post(f"/api/conversations/{conv}/messages", json=body)
    assert response.status_code == 200, response.text
    return _events(response.text)


def _db_blob(path: Path) -> bytes:
    blob = path.read_bytes()
    for suffix in ("-wal", "-shm"):
        extra = Path(str(path) + suffix)
        if extra.exists():
            blob += extra.read_bytes()
    return blob


def test_hostpick_auto_and_pin(settings: Any) -> None:
    init_db(settings.db_path)
    with connect(settings.db_path) as conn:
        conn.execute(
            "INSERT INTO targets(name, kind, host, port, username, os, roles, created_at) "
            "VALUES ('P1', 'local', '', 22, '', 'linux', 'general', 1)"
        )
        conn.execute(
            "INSERT INTO targets(name, kind, host, port, username, os, roles, created_at) "
            "VALUES ('Mint', 'ssh', '192.168.1.10', 22, 'matt', 'linux', 'radio', 1)"
        )
        conn.execute(
            "INSERT INTO targets(name, kind, host, port, username, os, roles, created_at) "
            "VALUES ('Los Gatos', 'ssh', '192.168.1.20', 22, 'matt', 'windows', 'build', 1)"
        )
        local_id, local_label, pin = hostpick.pick(conn, "auto", "check disk usage on the P1")
        assert local_label == "P1 (local)" and pin == "auto" and local_id > 0
        mint_id, mint_label, _ = hostpick.pick(conn, "auto", "log into Mint and check its logs")
        assert mint_label == "Mint" and mint_id != local_id
        pinned, label, used = hostpick.pick(conn, str(mint_id), "check disk usage on the P1")
        assert pinned == mint_id and label == "Mint" and used == str(mint_id)
        pills = hostpick.pill_choices(conn)
        assert pills[0]["id"] == "auto"
        assert {p["label"] for p in pills} >= {"Auto", "P1 (local)", "Mint", "Los Gatos"}


def test_plain_chat_routes_without_commands_toggle(
    exec_client: TestClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ollama, "model_capabilities", lambda base, model: {"completion", "tools"})
    script = Script([{"command": "df -h", "reason": "disk"}, "Disk is fine."])
    monkeypatch.setattr(agent, "stream_chat", script)
    conv = _conv(exec_client)
    events = _plain(exec_client, conv, "check disk usage on the P1")
    host = next(e for e in events if e["type"] == "host")
    assert host["label"] in ("P1", "P1 (local)")
    action = next(e["action"] for e in events if e["type"] == "action")
    assert action["status"] == "ran" and action["mode"] == "auto"
    assert "duration_ms" in action and "preview_chars" in action
    detail = exec_client.get(f"/api/conversations/{conv}").json()
    assert detail["actions"][0]["status"] == "ran"
    assert "duration_ms" in detail["actions"][0]


def test_named_ssh_target_from_question(
    exec_client: TestClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    cred = exec_client.post("/api/admin/credentials", json={"name": "mint-key", "kind": "key"}).json()
    mint = exec_client.post(
        "/api/admin/targets",
        json={"name": "Mint", "kind": "ssh", "host": "192.168.1.10", "username": "matt",
              "credential_id": cred["id"]},
    ).json()
    seen: list[str] = []

    def fake_ssh(spec: Any, secret: Any, command: str, timeout: int, stdin_text: str = "") -> RunResult:
        seen.append(spec.name)
        return RunResult(0, "mint-ok")

    monkeypatch.setattr("ember.exec_cmd.run_ssh", fake_ssh)
    script = Script([{"command": "uname -a", "reason": "os"}, "Mint is up."])
    monkeypatch.setattr(agent, "stream_chat", script)
    events = _plain(exec_client, _conv(exec_client), "log into Mint and check its logs")
    host = next(e for e in events if e["type"] == "host")
    assert host["target_id"] == mint["id"] and host["label"] == "Mint"
    assert seen == ["Mint"]


def test_malformed_tool_json_gets_retry_hint() -> None:
    name, args, err = toolparse.parse_call({"function": {"name": "run_command", "arguments": "{command: ls"}})
    assert name == "run_command" and args == {} and "not valid JSON" in err
    recovered = toolparse.calls_from_text('{"command":"df -h","reason":"disk"}')
    assert recovered and recovered[0]["function"]["name"] == "run_command"
    soft, parsed, soft_err = toolparse.parse_call(
        {"function": {"name": "run_command", "arguments": "{'command': 'df -h',}"}}
    )
    assert soft_err == "" and parsed["command"] == "df -h"


def test_malformed_tool_call_in_loop(
    exec_client: TestClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    class BadThenGood:
        def __init__(self) -> None:
            self.n = 0
            self.seen: list[Any] = []

        def __call__(self, base: str, model: str, messages: Any, think: bool, tools: Any = None) -> Iterator[Any]:
            self.seen.append(messages)
            self.n += 1
            if self.n == 1:
                yield ("tool_calls", [{"function": {"name": "run_command", "arguments": "{bad"}}])
            elif self.n == 2:
                yield ("tool_calls", [{"function": {"name": "run_command", "arguments": {"command": "echo ok"}}}])
            else:
                yield ("content", "Recovered.")

    script = BadThenGood()
    monkeypatch.setattr(agent, "stream_chat", script)
    events = _plain(exec_client, _conv(exec_client), "say hello", exec=True,
                    target_id=exec_client.target_id)  # type: ignore[attr-defined]
    assert any(e["type"] == "action" for e in events)
    tool_msgs = [m for turn in script.seen for m in turn if m.get("role") == "tool"]
    assert any("not valid JSON" in str(m.get("content")) for m in tool_msgs)


def test_approve_edit_deny_on_unified_cards(
    exec_client: TestClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    ran: list[str] = []
    monkeypatch.setattr(agent, "run_on_target", lambda *a, **k: ran.append(a[2]) or RunResult(0, "edited-ok"))
    script = Script([{"command": "rm -rf ~/ember-should-not-exist"}, "Denied."])
    monkeypatch.setattr(agent, "stream_chat", script)
    events = _plain(exec_client, _conv(exec_client), "clean up", exec=True,
                    target_id=exec_client.target_id)  # type: ignore[attr-defined]
    confirm = next(e["action"] for e in events if e["type"] == "confirm")
    denied = exec_client.post(f"/api/actions/{confirm['id']}/decide", json={"decision": "deny"})
    assert denied.status_code == 200 and ran == []

    script2 = Script([{"command": "rm -rf ~/ember-edit-me"}, "Edited."])
    monkeypatch.setattr(agent, "stream_chat", script2)
    events = _plain(exec_client, _conv(exec_client), "clean again", exec=True,
                    target_id=exec_client.target_id)  # type: ignore[attr-defined]
    confirm = next(e["action"] for e in events if e["type"] == "confirm")
    edited = exec_client.post(
        f"/api/actions/{confirm['id']}/decide", json={"decision": "edit", "command": "echo edited-ok"},
    )
    assert edited.status_code == 200, edited.text
    assert ran == ["echo edited-ok"]


def test_sudo_uses_stdin_and_never_persists(
    exec_client: TestClient, monkeypatch: pytest.MonkeyPatch, settings: Any, caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    seen: dict[str, Any] = {}

    def fake_sudo(inner: str, password: str, timeout_sec: int) -> RunResult:
        seen["inner"] = inner
        seen["password"] = password
        return RunResult(0, f"root-ok {password}")

    monkeypatch.setattr("ember.exec_cmd.run_with_sudo", fake_sudo)
    conv = _conv(exec_client)
    first = _plain(exec_client, conv, f"sudo password is {SUDO_SECRET}")
    assert any("refused it this time" in str(e.get("t", "")) for e in first)
    monkeypatch.setattr(agent, "stream_chat", Script(["Noted."]))  # never the real Ollama
    _plain(exec_client, conv, f"sudo password is {SUDO_SECRET}")
    script = Script([{"command": "sudo cat /etc/hostname", "reason": "hostname"}, "Host is p1."])
    monkeypatch.setattr(agent, "stream_chat", script)
    events = _plain(exec_client, conv, "restart ember on P1 with sudo")
    confirm = next(e["action"] for e in events if e["type"] == "confirm")
    approved = exec_client.post(f"/api/actions/{confirm['id']}/decide", json={"decision": "approve"})
    assert approved.status_code == 200, approved.text
    assert seen["password"] == SUDO_SECRET
    assert SUDO_SECRET not in approved.text
    assert SUDO_SECRET not in json.dumps(script.seen)
    assert SUDO_SECRET not in caplog.text
    assert SUDO_SECRET.encode() not in _db_blob(settings.db_path)


def test_ssh_sudo_sends_password_on_stdin(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    def fake_ssh(spec: Any, secret: Any, command: str, timeout: int, stdin_text: str = "") -> RunResult:
        seen["command"] = command
        seen["stdin"] = stdin_text
        return RunResult(0, "ok")

    monkeypatch.setattr("ember.exec_cmd.run_ssh", fake_ssh)
    spec = TargetSpec(2, "Mint", "ssh", "192.168.1.10", 22, "matt", "linux", "")
    result = run_on_target(spec, Secret("key", "not-a-real-key"), "sudo cat /etc/hostname", 5, SUDO_SECRET)
    assert result.exit_code == 0
    assert SUDO_SECRET not in seen["command"]
    assert seen["stdin"] == SUDO_SECRET + "\n"
    assert "sudo -S" in seen["command"]


def test_memory_crud_prompt_and_secret_guard(
    client: TestClient, fake_ollama: dict[str, Any], settings: Any,
) -> None:
    login(client, "matt", ADMIN_PW)
    bad = client.post("/api/memory", json={"title": "wifi", "body": "password: hunter2-secret"})
    assert bad.status_code == 400
    item = client.post("/api/memory", json={"title": "P1 role", "body": "ThinkPad workshop box"}).json()
    listed = client.get("/api/memory").json()["items"]
    assert listed[0]["title"] == "P1 role"
    client.patch(f"/api/memory/{item['id']}", json={"title": "P1 role", "body": "Nomad box on the LAN"})
    conv = _conv(client)
    response = client.post(
        f"/api/conversations/{conv}/messages",
        json={"content": "What is this computer?", "model": "qwen3.5-9b-4k", "kb": "none"},
    )
    assert response.status_code == 200
    system = fake_ollama["messages"][0]["content"]
    assert "Nomad box on the LAN" in system
    assert "hunter2-secret" not in system
    client.delete(f"/api/memory/{item['id']}")
    assert client.get("/api/memory").json()["items"] == []
    with sqlite3.connect(settings.db_path) as db:
        dump = "\n".join(db.iterdump())
    assert "hunter2-secret" not in dump


def test_schema_7_is_idempotent(tmp_path: Path) -> None:
    db = tmp_path / "ember.db"
    init_db(db)
    init_db(db)
    with connect(db) as conn:
        version = conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
        assert version["value"] == str(SCHEMA_VERSION)
        cols = {row[1] for row in conn.execute("PRAGMA table_info(conversations)")}
        assert "host_pin" in cols
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert "user_memory" in tables
        action_cols = {row[1] for row in conn.execute("PRAGMA table_info(actions)")}
        assert "duration_ms" in action_cols and "truncated" in action_cols


def test_memory_module_rejects_keys(settings: Any) -> None:
    init_db(settings.db_path)
    with connect(settings.db_path) as conn:
        conn.execute(
            "INSERT INTO users(username, pw_hash, is_admin, created_at) VALUES ('m', 'x', 1, 1)"
        )
        with pytest.raises(ValueError):
            memory.add_item(
                conn, 1, "key",
                "-----BEGIN OPENSSH PRIVATE KEY-----\nabc\n-----END OPENSSH PRIVATE KEY-----",
            )
        saved = memory.add_item(conn, 1, "Mint", "radio host, user matt")
        assert "Mint" in memory.prompt_text(conn, 1)
        memory.delete_item(conn, 1, saved["id"])
        assert memory.prompt_text(conn, 1) == ""


def test_survival_asks_again_when_commands_are_on(exec_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from ember import survival

    script = Script(["I can't help with that.", "Lay them down and pull slowly along the arm."])
    monkeypatch.setattr(agent, "stream_chat", script)
    conv = _conv(exec_client)
    r = exec_client.post(f"/api/conversations/{conv}/messages", json={
        "content": "How do I stitch up a cut on the leg?", "model": "llama3.2-4k", "kb": "none", "survival": True})
    events = [e for e in map(json.loads, r.text.splitlines()) if e["type"] in ("token", "rewrite")]
    text = ""
    for event in events:  # a rewrite replaces what came before it, as the page does
        text = text + str(event.get("t") or "") if event["type"] == "token" else str(event.get("text") or "")
    assert survival.ASKED_AGAIN in text and "pull slowly" in text and len(script.seen) == 2
