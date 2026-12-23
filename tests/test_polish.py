"""Version 0.15: backups, invite codes, try again and edit, trash, export, sessions, health, themes."""

from __future__ import annotations

import base64
import io
import json
import re
import sqlite3
import tarfile
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ember import auth, backups, cli, images, invites, trash
from ember.config import Settings
from ember.db import connect, get_setting, init_db, set_setting
from tests.conftest import ADMIN_PW, USER_PW, login

STATIC = Path(__file__).resolve().parent.parent / "ember" / "static"
PNG = base64.b64encode((STATIC / "icon-32.png").read_bytes()).decode()


@pytest.fixture(autouse=True)
def _nothing_running(monkeypatch: pytest.MonkeyPatch) -> None:
    """A real Ember on this computer must not decide what the restore tests see."""
    monkeypatch.setattr(backups, "_running", lambda port: False)


def _chat(c: TestClient, *said: str) -> int:
    conv = int(c.post("/api/conversations", json={"kb": "none"}).json()["id"])
    for text in said:
        assert _say(c, conv, text).status_code == 200
    return conv


def _say(c: TestClient, conv: int, text: str, **more: Any) -> Any:
    return c.post(f"/api/conversations/{conv}/messages",
                  json={"content": text, "model": "qwen3.5-9b-4k:latest", "kb": "none", **more})


def _messages(c: TestClient, conv: int) -> list[dict[str, Any]]:
    got: list[dict[str, Any]] = c.get(f"/api/conversations/{conv}").json()["messages"]
    return got


# ---------- backups

def test_backup_is_private_checked_and_restores_everything(client: TestClient, settings: Settings) -> None:
    login(client, "matt", ADMIN_PW)
    conv = _chat(client, "remember the generator")
    (settings.data_dir / "notes").mkdir()
    (settings.data_dir / "notes" / "a.md").write_text("pinout")
    made = client.post("/api/admin/backup").json()
    path = settings.data_dir / "backups" / made["name"]
    assert path.stat().st_mode & 0o077 == 0
    assert backups.check(path) == (2, 1, 2)
    with tarfile.open(path) as tar:
        assert not [n for n in tar.getnames() if "secret" in n]
    _say(client, conv, "said after the backup")
    (settings.data_dir / "notes" / "a.md").write_text("changed")
    assert backups.restore(settings, path) == (2, 1, 2)
    assert (settings.data_dir / "notes" / "a.md").read_text() == "pinout"
    assert client.get("/api/me").status_code == 401  # a restore signs everyone out
    login(client, "matt", ADMIN_PW)
    assert [m["content"] for m in _messages(client, conv) if m["role"] == "user"] == ["remember the generator"]
    kept = [backups.check(settings.data_dir / "backups" / str(b["name"])) for b in backups.listing(settings.data_dir)]
    assert (2, 1, 4) in kept  # what was there before the restore was saved first
    assert not list((settings.data_dir / "backups").glob(".*"))


def test_damaged_or_hostile_backups_change_nothing(client: TestClient, settings: Settings, tmp_path: Path) -> None:
    before = settings.db_path.read_bytes()
    broken = tmp_path / "broken.tar.gz"
    broken.write_bytes(b"not a backup")
    with pytest.raises(tarfile.TarError):
        backups.restore(settings, broken)
    for name in ("../outside.txt", "/etc/ember-test", "other/file"):
        bad = tmp_path / "bad.tar.gz"
        with tarfile.open(bad, "w:gz") as tar:
            info = tarfile.TarInfo(name)
            info.size = 2
            tar.addfile(info, io.BytesIO(b"hi"))
        with pytest.raises(backups.BackupError, match="not an Ember backup"):
            backups.restore(settings, bad)
    for name, target in (("notes/x", "/etc/passwd"), ("notes/../../escape", "")):
        sly = tmp_path / "sly.tar.gz"
        with tarfile.open(sly, "w:gz") as tar:
            info = tarfile.TarInfo(name)
            info.type, info.linkname = (tarfile.SYMTYPE, target) if target else (tarfile.REGTYPE, "")
            tar.addfile(info)
        with pytest.raises(tarfile.FilterError):
            backups.restore(settings, sly)
    assert settings.db_path.read_bytes() == before
    assert not (tmp_path.parent / "outside.txt").exists()


def test_restore_refuses_while_ember_runs(settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(backups, "_running", lambda port: True)
    with pytest.raises(backups.BackupError, match="stop Ember first"):
        backups.restore(settings, tmp_path / "x")


def test_nightly_is_due_after_three_and_makes_up_missed_nights(client: TestClient, settings: Settings) -> None:
    today = datetime.now().replace(hour=12, minute=0)
    assert backups.due(settings.data_dir, today)
    home = backups.folder(settings.data_dir)
    stamp = today.replace(hour=2).strftime(backups.STAMP)
    (home / f"ember-{stamp}.tar.gz").write_bytes(b"x")
    assert not backups.due(settings.data_dir, today.replace(hour=2, minute=30))
    assert backups.due(settings.data_dir, today)
    (home / f"ember-{today.replace(hour=4).strftime(backups.STAMP)}.tar.gz").write_bytes(b"x")
    assert not backups.due(settings.data_dir, today)
    assert backups.due(settings.data_dir, today + timedelta(days=1))


def test_old_backups_are_removed_but_other_files_are_not(
    client: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = backups.folder(settings.data_dir)
    for day in range(1, 20):
        (home / f"ember-202601{day:02}-030000.tar.gz").write_bytes(b"x")
    (home / "mine.tar.gz").write_bytes(b"x")
    backups.make(settings)
    assert len(backups.listing(settings.data_dir)) == backups.KEEP
    assert (home / "mine.tar.gz").exists()


def test_a_failed_backup_is_shown_and_the_loop_goes_on(
    client: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(backups, "SPARE_BYTES", 10**18)
    assert backups.tick(settings) is False
    login(client, "matt", ADMIN_PW)
    assert "disk space" in client.get("/api/admin/health").json()["backup_error"]
    assert client.post("/api/admin/backup").status_code == 409
    monkeypatch.setattr(backups, "SPARE_BYTES", 0)
    stop = threading.Event()
    monkeypatch.setattr(backups, "CHECK_EVERY_SEC", 0.01)
    worker = threading.Thread(target=backups.run_nightly, args=(settings, stop))
    worker.start()
    for _ in range(200):
        if backups.listing(settings.data_dir):
            break
        stop.wait(0.05)
    stop.set()
    worker.join(10)
    assert not worker.is_alive()
    assert client.get("/api/admin/health").json()["backup_error"] == ""


def test_backup_and_restore_commands(
    client: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli, "load_settings", lambda: settings)
    assert cli.main(["backup"]) == 0
    name = str(backups.listing(settings.data_dir)[0]["name"])
    assert cli.main(["restore", name]) == 0
    assert "2 users" in capsys.readouterr().out
    assert cli.main(["restore", "missing.tar.gz"]) == 2


# ---------- invite codes

def _join(c: TestClient, name: str, code: str = "") -> Any:
    return c.post("/api/signup", json={
        "username": name, "password": "a-long-password", "display_name": name, "email": f"{name}@home.lan",
        "question": "What city were you born in?", "answer": "somewhere", "invite": code})


@pytest.fixture()
def gated(client: TestClient, settings: Settings) -> TestClient:
    invites.TRIES.reset()
    with connect(settings.db_path) as conn:
        conn.execute("DELETE FROM settings WHERE key = 'signup'")
    return client


def test_sign_up_needs_an_unused_code(gated: TestClient, settings: Settings) -> None:
    assert gated.get("/api/signup/info").json() == {"invite": True}
    assert _join(gated, "stranger").status_code == 403
    assert _join(gated, "matt").json()["detail"] == invites.WRONG  # says nothing about names in use
    login(gated, "matt", ADMIN_PW)
    code = gated.post("/api/admin/invites").json()["code"]
    assert re.fullmatch(r"[A-Z2-9]{4}-[A-Z2-9]{4}-[A-Z2-9]{4}", code)
    assert code.replace("-", "") not in settings.db_path.read_bytes().decode("latin-1")
    assert _join(gated, "matt", code).status_code == 400  # name taken: the code is not used up
    made = _join(gated, "guest", code.lower().replace("-", " "))
    assert made.status_code == 200
    assert made.json()["is_admin"] is False
    assert _join(gated, "second", code).status_code == 403


def test_codes_expire_can_be_cancelled_and_guesses_are_limited(gated: TestClient, settings: Settings) -> None:
    login(gated, "matt", ADMIN_PW)
    old, dropped = (gated.post("/api/admin/invites").json()["code"] for _ in range(2))
    with connect(settings.db_path) as conn:
        conn.execute("UPDATE invites SET expires_at = 1 WHERE id = 1")
    waiting = gated.get("/api/admin/invites").json()["waiting"]
    assert len(waiting) == 1
    assert gated.delete(f"/api/admin/invites/{waiting[0]['id']}").status_code == 200
    assert _join(gated, "a1", old).status_code == 403
    assert _join(gated, "a2", dropped).status_code == 403
    assert [_join(gated, "a3", "guess").status_code for _ in range(9)][-1] == 429


def test_only_admins_manage_codes_health_and_backups(gated: TestClient) -> None:
    login(gated, "rain", USER_PW)
    assert gated.get("/api/admin/invites").status_code == 403
    assert gated.post("/api/admin/invites").status_code == 403
    assert gated.put("/api/admin/signup", json={"invite": False}).status_code == 403
    assert gated.get("/api/admin/health").status_code == 403
    assert gated.post("/api/admin/backup").status_code == 403
    login(gated, "matt", ADMIN_PW)
    assert gated.put("/api/admin/signup", json={"invite": False}).status_code == 200
    assert _join(gated, "walkin").status_code == 200


def test_signup_default_can_be_opened_for_a_test_copy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    init_db(tmp_path / "x.db")
    with connect(tmp_path / "x.db") as conn:
        assert invites.required(conn)
        monkeypatch.setenv("EMBER_SIGNUP", "open")
        assert not invites.required(conn)
        set_setting(conn, "signup", "code")
        assert invites.required(conn)


# ---------- try again and edit

def test_edit_replaces_the_message_and_what_followed(client: TestClient, fake_ollama: dict[str, Any]) -> None:
    login(client, "matt", ADMIN_PW)
    conv = _chat(client, "first question", "secnd question", "third question")
    second = [m for m in _messages(client, conv) if m["role"] == "user"][1]
    assert _say(client, conv, "second question", replace_from=second["id"]).status_code == 200
    asked = [m["content"] for m in _messages(client, conv) if m["role"] == "user"]
    assert asked == ["first question", "second question"]
    sent = json.dumps(fake_ollama["messages"])
    assert "secnd" not in sent and "third" not in sent
    assert "first question" in sent


def test_replacing_forgets_the_summary_and_scratchpad(client: TestClient, settings: Settings) -> None:
    login(client, "matt", ADMIN_PW)
    conv = _chat(client, "please plan a very long trip to the coast with stops", "and the second part of it")
    asked = [m["id"] for m in _messages(client, conv) if m["role"] == "user"]
    with connect(settings.db_path) as conn:
        conn.execute("UPDATE conversations SET summary = 'old words', summary_upto = ?", (asked[1],))
        trash.rewind(conn, settings.data_dir, conv, asked[1])
        row = conn.execute("SELECT summary, summary_upto FROM conversations").fetchone()
        assert tuple(row) == ("", 0)
        assert conn.execute("SELECT COUNT(*) FROM task_state").fetchone()[0] == 0


def test_commands_from_replaced_messages_stay_in_the_audit(client: TestClient, settings: Settings) -> None:
    login(client, "matt", ADMIN_PW)
    conv = _chat(client, "run something")
    asked = _messages(client, conv)[0]["id"]
    with connect(settings.db_path) as conn:
        for status in ("ran", "pending"):
            conn.execute("INSERT INTO actions(conversation_id, after_message_id, user_id, target_name, command, risk, "
                         "status, created_at) VALUES (?, ?, 1, 't', 'ls', 'safe', ?, 1)", (conv, asked, status))
    _say(client, conv, "run something else", replace_from=asked)
    with connect(settings.db_path) as conn:
        rows = conn.execute("SELECT conversation_id, status FROM actions ORDER BY id").fetchall()
    assert [tuple(r) for r in rows] == [(None, "ran"), (None, "expired")]


def test_only_your_own_questions_can_be_replaced(client: TestClient) -> None:
    login(client, "matt", ADMIN_PW)
    conv, other = _chat(client, "one"), _chat(client, "two")
    question, answer = _messages(client, conv)
    assert _say(client, conv, "x", replace_from=answer["id"]).status_code == 404
    assert _say(client, other, "x", replace_from=question["id"]).status_code == 404
    login(client, "rain", USER_PW)
    assert _say(client, conv, "x", replace_from=question["id"]).status_code == 404
    login(client, "matt", ADMIN_PW)
    assert len(_messages(client, conv)) == 2


def test_a_refused_retry_loses_nothing(client: TestClient) -> None:
    login(client, "matt", ADMIN_PW)
    conv = _chat(client, "keep me")
    first = _messages(client, conv)[0]["id"]
    gone = client.post(f"/api/conversations/{conv}/messages",
                       json={"content": "x", "model": "not-installed", "kb": "none", "replace_from": first})
    assert gone.status_code == 400
    assert _say(client, conv, "a" * 500, replace_from=first).status_code == 400  # looks like spam
    assert _messages(client, conv)[0]["content"] == "keep me"


def test_pictures_stay_with_an_edited_message(
    client: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("ember.ollama.supports_vision", lambda url, model: True)
    login(client, "matt", ADMIN_PW)
    conv = _chat(client)
    assert _say(client, conv, "what is this", images=[{"mime": "image/png", "data": PNG}]).status_code == 200
    first = _messages(client, conv)[0]
    assert _say(client, conv, "what is this icon", replace_from=first["id"]).status_code == 200
    now = _messages(client, conv)[0]
    assert len(now["images"]) == 1
    assert client.get(f"/api/conversations/{conv}/images/{now['images'][0]['id']}").content == base64.b64decode(PNG)
    assert len(list(images.images_dir(settings.data_dir).iterdir())) == 1  # the replaced copy is gone


# ---------- recently deleted, export

def test_deleted_chats_come_back_and_are_private(client: TestClient) -> None:
    login(client, "matt", ADMIN_PW)
    conv = _chat(client, "the well pump")
    assert client.delete(f"/api/conversations/{conv}").status_code == 200
    assert client.get("/api/conversations?q=pump").json()["conversations"] == []
    for path in ("", "/export"):
        assert client.get(f"/api/conversations/{conv}{path}").status_code == 404
    assert _say(client, conv, "hello").status_code == 404
    assert client.get("/api/deleted-chats").json()["chats"][0]["days_left"] == 30
    login(client, "rain", USER_PW)
    assert client.get("/api/deleted-chats").json()["chats"] == []
    assert client.post(f"/api/deleted-chats/{conv}/restore").status_code == 404
    assert client.delete(f"/api/deleted-chats/{conv}").status_code == 404
    login(client, "matt", ADMIN_PW)
    assert client.post(f"/api/deleted-chats/{conv}/restore").status_code == 200
    assert len(_messages(client, conv)) == 2
    assert client.delete(f"/api/deleted-chats/{conv}").status_code == 404  # not in the trash: not erasable


def test_trash_empties_after_thirty_days(client: TestClient, settings: Settings) -> None:
    login(client, "matt", ADMIN_PW)
    old, recent, kept = _chat(client, "old"), _chat(client, "recent"), _chat(client, "kept")
    for conv in (old, recent):
        client.delete(f"/api/conversations/{conv}")
    with connect(settings.db_path) as conn:
        conn.execute("UPDATE conversations SET deleted_at = deleted_at - ? WHERE id = ?", (31 * 86_400, old))
        assert trash.purge(conn, settings.data_dir) == 1
        assert [r[0] for r in conn.execute("SELECT id FROM conversations ORDER BY id")] == [recent, kept]


def test_export_is_a_readable_file(client: TestClient) -> None:
    login(client, "matt", ADMIN_PW)
    conv = _chat(client, "Söme \"odd\"\ntitle/..\\name")
    got = client.get(f"/api/conversations/{conv}/export")
    assert got.headers["content-disposition"] == 'attachment; filename="ember-s-me-odd-title-name.md"'
    assert "## You" in got.text and "## Ember (qwen3.5-9b-4k:latest)" in got.text and "Hello there" in got.text


# ---------- sessions, health, page

def test_signing_out_other_devices_keeps_this_one(client: TestClient, settings: Settings) -> None:
    login(client, "matt", ADMIN_PW)
    with connect(settings.db_path) as conn:
        elsewhere = auth.new_session(conn, 1)
        somebody = auth.new_session(conn, 2)
    assert client.get("/api/me/sessions").json() == {"others": 1}
    assert client.post("/api/me/sessions/end-others").json() == {"ended": 1}
    assert client.get("/api/me").status_code == 200
    with connect(settings.db_path) as conn:
        assert auth.session_user(conn, elsewhere) is None
        assert auth.session_user(conn, somebody) is not None


def test_health_page_reports_what_is_down(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("ember.ollama.loaded_models", lambda url: None)
    monkeypatch.setattr("ember.routes_upkeep._answers", lambda url: False)
    login(client, "matt", ADMIN_PW)
    got = client.get("/api/admin/health").json()
    assert got["ollama"] is False and got["library"] is False and got["backups"] == []
    assert got["disk_total"] > got["disk_free"] > 0


def test_upgrade_from_the_previous_version_keeps_chats(client: TestClient, settings: Settings) -> None:
    login(client, "matt", ADMIN_PW)
    conv = _chat(client, "from before")
    raw = sqlite3.connect(settings.db_path)
    raw.executescript("ALTER TABLE conversations DROP COLUMN deleted_at; DROP TABLE invites;")
    raw.close()
    init_db(settings.db_path)
    init_db(settings.db_path)
    assert len(_messages(client, conv)) == 2
    with connect(settings.db_path) as conn:
        assert get_setting(conn, "signup", "") == "open"


def _luminance(value: str) -> float:
    parts = [int(value[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = (p / 12.92 if p <= 0.03928 else ((p + 0.055) / 1.055) ** 2.4 for p in parts)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


@pytest.mark.parametrize("start", [":root {", ':root[data-theme="light"] {'])
def test_text_is_readable_in_both_themes(start: str) -> None:
    css = (STATIC / "app.css").read_text()
    block = css[css.index(start):css.index("}", css.index(start))]
    colour = dict(re.findall(r"--([a-z0-9-]+): (#[0-9a-f]{6})", block))
    for text in ("text", "muted", "soft", "dim", "accent2", "danger", "ok", "warn"):
        for back in ("bg", "panel", "panel2"):
            high, low = sorted((_luminance(colour[text]), _luminance(colour[back])), reverse=True)
            assert (high + 0.05) / (low + 0.05) >= 4.5, (text, back)


def test_home_screen_files_and_labels(client: TestClient) -> None:
    page = client.get("/").text
    manifest = client.get("/static/manifest.json").json()
    assert manifest["start_url"] == "/"
    for icon in manifest["icons"]:
        assert client.get(icon["src"]).headers["content-type"] == "image/png"
    assert page.index("/static/theme.js") < page.index("/static/app.css")
    ids = re.findall(r'\bid="([^"]+)"', page)
    assert len(ids) == len(set(ids))
    for used in re.findall(r'\$\("([a-z0-9-]+)"\)', (STATIC / "extras.js").read_text()):
        assert used in ids, used
