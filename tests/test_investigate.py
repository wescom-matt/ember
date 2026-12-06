"""Investigate: refuse-once passwords, redaction, read-only, and approval."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ember import credmem
from ember.invest_classify import INSPECT, NETWORK, PRIVILEGED, WRITE, allowed, classify, sudo_inner
from ember.invest_run import run_with_sudo, ssh_exec_line
from ember.runner import RunResult
from ember.vault import generate_ssh_key
from tests.conftest import ADMIN_PW, USER_PW, login

SECRET = "s3cr3t-value-zz"
SUDO_SECRET = "sudo-secret-qq"
RUN = '{"action":"run","command":"lsblk -f","target":"local","reason":"list disks"}'
REPORT = '{"action":"report","report":"One disk."}'


@pytest.fixture(autouse=True)
def _clear_held() -> Any:
    credmem.clear_all()
    yield
    credmem.clear_all()


def _events(text: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def _conv(client: TestClient, user: str = "matt", password: str = ADMIN_PW) -> int:
    login(client, user, password)
    body = client.post("/api/conversations", json={"kb": "none"}).json()
    return int(body["id"])


def _db_bytes(path: Path) -> bytes:
    blob = path.read_bytes()
    for suffix in ("-wal", "-shm"):
        extra = Path(str(path) + suffix)
        if extra.exists():
            blob += extra.read_bytes()
    return blob


class Script:
    def __init__(self, replies: list[str]) -> None:
        self.replies = list(replies)
        self.messages: list[list[dict[str, str]]] = []
        self.ran: list[str] = []

    def complete(self, url: str, model: str, messages: list[dict[str, str]], max_tokens: int,
                 schema: dict[str, Any] | None = None) -> str:
        self.messages.append(messages)
        if not self.replies:
            raise AssertionError("model called too often")
        return self.replies.pop(0)

    def perform(self, command: str, **kwargs: Any) -> RunResult:
        joined = " ".join(str(part) for part in kwargs.values())
        assert SECRET not in command and SECRET not in joined
        assert SUDO_SECRET not in command and SUDO_SECRET not in joined
        self.ran.append(command)
        output = str(kwargs.get("output_override") or "ok")
        return RunResult(0, output, "")


def _patch(monkeypatch: pytest.MonkeyPatch, script: Script) -> None:
    monkeypatch.setattr("ember.ollama.complete", script.complete)
    monkeypatch.setattr("ember.investigate.perform", script.perform)


def _post(client: TestClient, conv: int, content: str) -> list[dict[str, Any]]:
    response = client.post(
        f"/api/conversations/{conv}/messages",
        json={"content": content, "model": "llama3.2-4k", "kb": "none", "investigate": True},
    )
    assert response.status_code == 200, response.text
    return _events(response.text)


def test_classify_is_conservative() -> None:
    assert classify("lsblk -f").category == INSPECT
    assert classify("udisksctl status").category == INSPECT
    assert classify("nmap -sn 192.168.1.0/24").category == NETWORK
    assert classify("rm -rf /tmp/x").category == WRITE
    assert classify("udisksctl mount -b /dev/sdb1").category == WRITE
    assert classify("not-a-real-cmd --now").category == WRITE
    assert classify("sudo cat /etc/postgresql/14/main/postgresql.conf").category == PRIVILEGED
    assert classify("echo hi > /tmp/out").category == WRITE
    assert classify("echo $(id)").hard_block
    assert allowed(classify("lsblk"), False)
    assert allowed(classify("nmap -sT 192.168.1.1"), False)
    assert not allowed(classify("rm x"), False)
    assert not allowed(classify("mystery"), False)
    assert not allowed(classify("sudo id"), False)
    assert allowed(classify("rm x"), True)
    assert sudo_inner("sudo cat /etc/hostname") == ("cat /etc/hostname", "")
    assert sudo_inner("sudo ls | cat")[1]


def test_sudo_password_is_stdin_not_argv(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    def fake_run(args: list[str], **kwargs: Any) -> Any:
        seen["args"] = list(args)
        seen["input"] = kwargs.get("input")
        assert kwargs.get("shell") is not True
        out = kwargs.get("stdout")
        if hasattr(out, "write"):
            out.write(b"hostname\n")

        class Proc:
            returncode = 0

        return Proc()

    monkeypatch.setattr("ember.invest_run.subprocess.run", fake_run)
    result = run_with_sudo("cat /etc/hostname", SUDO_SECRET, 5)
    assert result.exit_code == 0
    assert SUDO_SECRET not in " ".join(seen["args"])
    assert seen["args"][:4] == ["/usr/bin/sudo", "-S", "-p", ""]
    assert seen["input"] == (SUDO_SECRET + "\n").encode()
    assert ssh_exec_line("cat /etc/hostname", True).count(SUDO_SECRET) == 0


def test_first_password_is_refused_and_not_stored(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, settings: Any, caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(0)
    script = Script([REPORT])
    _patch(monkeypatch, script)
    conv = _conv(client)
    events = _post(client, conv, f"Look at postgres. password is {SECRET}")
    assert any("refused it this time" in str(ev.get("t", "")) for ev in events)
    assert script.messages == []
    assert SECRET.encode() not in _db_bytes(settings.db_path)
    assert SECRET not in caplog.text
    detail = client.get(f"/api/conversations/{conv}").json()
    blob = json.dumps(detail)
    assert SECRET not in blob
    assert "password is [redacted]" in blob
    with sqlite3.connect(settings.db_path) as db:
        warned = db.execute("SELECT cred_warned FROM conversations WHERE id = ?", (conv,)).fetchone()[0]
    assert warned == 1


def test_second_offer_is_kept_in_memory_only(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, settings: Any,
) -> None:
    script = Script([REPORT])
    _patch(monkeypatch, script)
    conv = _conv(client)
    _post(client, conv, f"password is {SECRET}")
    events = _post(client, conv, f"sudo password is {SUDO_SECRET}")
    assert any("One disk." in str(ev.get("t", "")) for ev in events)
    user_id = _user_id(settings, "matt")
    ssh_password, sudo_password = credmem.snapshot(user_id, conv)
    assert ssh_password == ""  # the first offer was refused, not kept
    assert sudo_password == SUDO_SECRET
    assert SECRET.encode() not in _db_bytes(settings.db_path)
    assert SUDO_SECRET.encode() not in _db_bytes(settings.db_path)
    sent = json.dumps(script.messages)
    assert SECRET not in sent and SUDO_SECRET not in sent
    client.post("/api/logout")
    assert credmem.snapshot(user_id, conv) == ("", "")


def test_sudo_password_is_refused_once_then_accepted(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    script = Script([REPORT])
    _patch(monkeypatch, script)
    conv = _conv(client)
    first = _post(client, conv, f"sudo password is {SUDO_SECRET}")
    assert any("refused it this time" in str(ev.get("t", "")) for ev in first)
    assert credmem.snapshot(_user_id_from_client(client), conv)[1] == ""
    _post(client, conv, f"sudo password is {SUDO_SECRET}")
    assert credmem.snapshot(_user_id_from_client(client), conv)[1] == SUDO_SECRET


def test_private_key_in_chat_is_removed(client: TestClient, monkeypatch: pytest.MonkeyPatch, settings: Any) -> None:
    script = Script([REPORT])
    _patch(monkeypatch, script)
    conv = _conv(client)
    key = "aaaabbbbprivatekeymaterial"
    text = f"-----BEGIN OPENSSH PRIVATE KEY-----\n{key}\n-----END OPENSSH PRIVATE KEY-----"
    events = _post(client, conv, text)
    assert any("private key" in str(ev.get("t", "")).lower() for ev in events)
    assert script.messages == []
    assert key.encode() not in _db_bytes(settings.db_path)


def test_read_only_blocks_changes_and_unknown(
    client: TestClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    script = Script([
        '{"action":"run","command":"rm -rf /tmp/nope","target":"local","reason":"delete"}',
        '{"action":"run","command":"mysterybin --force","target":"local","reason":"unknown"}',
        REPORT,
    ])
    _patch(monkeypatch, script)
    conv = _conv(client)
    events = _post(client, conv, "Clean up and poke around")
    blocked = [ev["action"] for ev in events if ev.get("type") == "action" and ev["action"]["status"] == "blocked"]
    assert len(blocked) == 2
    assert script.ran == []
    assert any("One disk." in str(ev.get("t", "")) for ev in events)


def test_approval_edit_and_deny(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    script = Script([RUN, REPORT, REPORT])
    _patch(monkeypatch, script)
    conv = _conv(client)
    events = _post(client, conv, "What disks are attached?")
    confirm = next(ev["action"] for ev in events if ev.get("type") == "confirm")
    assert confirm["status"] == "pending"
    assert confirm["command"] == "lsblk -f"
    assert script.ran == []
    bad = client.post(
        f"/api/investigate/actions/{confirm['id']}",
        json={"decision": "edit", "command": "rm -rf /tmp/x"},
    )
    assert bad.status_code == 400
    assert script.ran == []
    still = client.get(f"/api/conversations/{conv}").json()
    assert still["actions"][0]["status"] == "pending"
    old = client.post(f"/api/actions/{confirm['id']}/decide", json={"run": True})
    assert old.status_code == 409
    edited = client.post(
        f"/api/investigate/actions/{confirm['id']}",
        json={"decision": "edit", "command": "df -h"},
    )
    assert edited.status_code == 200, edited.text
    assert script.ran == ["df -h"]
    kinds = [ev["type"] for ev in _events(edited.text)]
    assert "action" in kinds and "done" in kinds


def test_deny_does_not_run(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    script = Script([RUN, REPORT])
    _patch(monkeypatch, script)
    conv = _conv(client)
    events = _post(client, conv, "List disks")
    action_id = next(ev["action"]["id"] for ev in events if ev.get("type") == "confirm")
    denied = client.post(f"/api/investigate/actions/{action_id}", json={"decision": "deny"})
    assert denied.status_code == 200, denied.text
    assert script.ran == []
    detail = client.get(f"/api/conversations/{conv}").json()
    assert detail["actions"][0]["status"] == "cancelled"


def test_approve_runs_and_redacts_output(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, settings: Any,
) -> None:
    script = Script([REPORT, RUN, REPORT])

    def leaky(command: str, **kwargs: Any) -> RunResult:
        script.ran.append(command)
        return RunResult(0, f"disk {SECRET}", "")

    monkeypatch.setattr("ember.ollama.complete", script.complete)
    monkeypatch.setattr("ember.investigate.perform", leaky)
    conv = _conv(client)
    _post(client, conv, f"password is {SECRET}")
    _post(client, conv, f"password is {SECRET}")
    events = _post(client, conv, "List the disks")
    action_id = next(ev["action"]["id"] for ev in events if ev.get("type") == "confirm")
    approved = client.post(f"/api/investigate/actions/{action_id}", json={"decision": "approve"})
    assert approved.status_code == 200, approved.text
    assert SECRET not in approved.text
    assert script.ran == ["lsblk -f"]
    assert SECRET.encode() not in _db_bytes(settings.db_path)
    sent = json.dumps(script.messages)
    assert SECRET not in sent


def test_auto_approve_inspect_only(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    script = Script([RUN, REPORT])
    _patch(monkeypatch, script)
    conv = _conv(client)
    saved = client.put(
        f"/api/conversations/{conv}/investigate",
        json={"enabled": True, "write_mode": False, "auto": ["inspect"]},
    ).json()
    assert "bad idea" in saved["warning"]
    events = _post(client, conv, "List disks")
    assert not any(ev.get("type") == "confirm" for ev in events)
    assert script.ran == ["lsblk -f"]
    ran = next(ev["action"] for ev in events if ev.get("type") == "action")
    assert ran["mode"] == "auto" and ran["status"] == "ran"


def test_non_admin_can_investigate(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    script = Script([REPORT])
    _patch(monkeypatch, script)
    conv = _conv(client, "rain", USER_PW)
    events = _post(client, conv, "Look at this computer")
    assert any(ev.get("type") == "done" for ev in events)


def test_ssh_key_is_public_only(client: TestClient, settings: Any) -> None:
    login(client, "rain", USER_PW)
    made = client.post("/api/me/ssh-key", json={})
    assert made.status_code == 200, made.text
    public = made.json()["public_key"]
    assert public.startswith("ssh-ed25519 ")
    assert "PRIVATE" not in made.text
    shown = client.get("/api/me/ssh-key").json()
    assert shown["public_key"] == public
    assert "PRIVATE" not in json.dumps(shown)
    with sqlite3.connect(settings.db_path) as db:
        blob = db.execute("SELECT secret_enc FROM user_ssh_keys").fetchone()[0]
    assert "PRIVATE KEY" not in blob
    private, same_public = generate_ssh_key("ember-test")
    pasted = client.post("/api/me/ssh-key", json={"private_key": private})
    assert pasted.status_code == 200
    assert pasted.json()["public_key"].split()[1] == same_public.split()[1]
    assert private.encode() not in _db_bytes(settings.db_path)


def _user_id(settings: Any, name: str) -> int:
    with sqlite3.connect(settings.db_path) as db:
        return int(db.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0])


def _user_id_from_client(client: TestClient) -> int:
    me = client.get("/api/me").json()
    return int(me["id"])
