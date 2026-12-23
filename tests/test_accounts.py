"""Sign-up, recovery, rate limits, setup wizard, repo filtering, and commit identity."""

from __future__ import annotations

import shutil
import sqlite3
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ember import auth, codework
from ember.app import create_app
from ember.auth import hash_answer, verify_answer
from ember.config import Settings
from ember.db import SCHEMA_VERSION, connect, init_db
from tests.conftest import ADMIN_PW, USER_PW, login

Q = "What was the name of your first pet?"
ADA_PW = "ada-password-1"
NEW_PW = "ada-password-2"
GIT = shutil.which("git") or "/usr/bin/git"


def test_answer_ignores_case_and_whitespace() -> None:
    hashed = hash_answer("My Dog")
    assert hashed.startswith("$argon2")
    assert "mydog" not in hashed.lower()
    assert verify_answer(hashed, "mydog")
    assert verify_answer(hashed, "  MY   dog ")
    assert not verify_answer(hashed, "my cat")
    assert not verify_answer(hashed, "x")


def test_login_page_links_and_question_list(client: TestClient) -> None:
    html = client.get("/").text
    assert "Create account" in html
    assert "Forgot password" in html
    assert "Forgot username" in html
    listed = client.get("/api/account/questions")
    assert listed.status_code == 200
    assert Q in listed.json()["questions"]


def _signup(
    client: TestClient, username: str = "ada", email: str = "ada@home.lan",
    name: str = "Ada Lovelace", password: str = ADA_PW, answer: str = "My Dog",
    question: str = Q, custom: str = "",
) -> object:
    return client.post("/api/signup", json={
        "username": username, "password": password, "display_name": name, "email": email,
        "question": question, "custom_question": custom, "answer": answer,
    })


def test_signup_hashes_secrets_and_can_run_commands(client: TestClient, settings: Settings) -> None:
    made = _signup(client)
    assert made.status_code == 200, made.text  # type: ignore[attr-defined]
    me = client.get("/api/me").json()
    assert me["username"] == "ada" and me["needs_setup"] is True and me["is_admin"] is False
    assert client.get("/api/capabilities").json()["can_exec"] is True
    with connect(settings.db_path) as conn:
        row = conn.execute(
            "SELECT pw_hash, sec_answer_hash, see_all_repos, may_see_all FROM users WHERE username = 'ada'"
        ).fetchone()
        assert str(row["pw_hash"]).startswith("$argon2")
        assert str(row["sec_answer_hash"]).startswith("$argon2")
        assert row["see_all_repos"] == 0 and row["may_see_all"] == 0
        blob = " ".join(item["detail"] for item in conn.execute("SELECT detail FROM audit"))
    assert ADA_PW not in blob and "My Dog" not in blob and "mydog" not in blob
    client.post("/api/logout")
    login(client, "ada", ADA_PW)
    assert client.get("/api/me").status_code == 200
    again = _signup(client, username="ada", email="other@home.lan")
    assert again.status_code == 400  # type: ignore[attr-defined]
    assert "taken" in again.json()["detail"]  # type: ignore[attr-defined]
    short = client.post("/api/signup", json={
        "username": "bea", "password": "short", "display_name": "Bea", "email": "bea@home.lan",
        "question": Q, "answer": "ab",
    })
    assert short.status_code == 422


def test_custom_question_and_duplicate_email(client: TestClient) -> None:
    _signup(client)
    client.post("/api/logout")
    custom = _signup(
        client, username="bea", email="ada@home.lan", name="Bea",
        question="custom", custom="What color is the shop radio?",
    )
    assert custom.status_code == 400  # type: ignore[attr-defined]
    assert "email" in custom.json()["detail"]  # type: ignore[attr-defined]
    made = _signup(
        client, username="bea", email="bea@home.lan", name="Bea",
        question="custom", custom="What color is the shop radio?", answer="orange",
    )
    assert made.status_code == 200, made.text  # type: ignore[attr-defined]


def test_recovery_password_and_username(client: TestClient) -> None:
    assert _signup(client).status_code == 200  # type: ignore[attr-defined]
    missing = client.post("/api/recover/password/start", json={"username": "nobody"})
    start = client.post("/api/recover/password/start", json={"username": "Ada"})
    assert start.status_code == 200
    assert start.json()["question"] == Q
    wrong = client.post("/api/recover/password", json={"username": "ada", "answer": "nope", "password": NEW_PW})
    assert missing.status_code == 400 and wrong.status_code == 400
    assert missing.json()["detail"] == wrong.json()["detail"] == "That didn't match."
    reset = client.post("/api/recover/password", json={"username": "ada", "answer": "  my   DOG ", "password": NEW_PW})
    assert reset.status_code == 200, reset.text
    assert client.get("/api/me").status_code == 401
    assert client.post("/api/login", json={"username": "ada", "password": ADA_PW}).status_code == 401
    login(client, "ada", NEW_PW)


def test_recovery_username(client: TestClient) -> None:
    assert _signup(client).status_code == 200  # type: ignore[attr-defined]
    client.post("/api/logout")
    looked = client.post("/api/recover/username/start", json={"email": "Ada@Home.Lan"})
    assert looked.status_code == 200 and looked.json()["question"] == Q
    found = client.post("/api/recover/username", json={"email": "ada@home.lan", "answer": "MYDOG"})
    assert found.status_code == 200 and found.json()["username"] == "ada"
    unknown = client.post("/api/recover/username/start", json={"email": "no@home.lan"})
    bad = client.post("/api/recover/username", json={"email": "ada@home.lan", "answer": "nope-nope"})
    assert unknown.status_code == 400 and bad.status_code == 400
    assert unknown.json()["detail"] == bad.json()["detail"] == "That didn't match."


def test_recovery_counts_ip_and_username(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []
    real = auth.RECOVERY.allow

    def allow(key: str) -> bool:
        seen.append(key)
        return real(key)

    monkeypatch.setattr(auth.RECOVERY, "allow", allow)
    client.post("/api/recover/password/start", json={"username": "Matt"})
    assert "sub:user:matt" in seen
    assert any(key.startswith("ip:") for key in seen)


def test_recovery_rate_limit_then_window(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    clock = {"now": 1_000.0}
    monkeypatch.setattr(auth.time, "monotonic", lambda: clock["now"])
    for _ in range(5):
        trial = client.post("/api/recover/password/start", json={"username": "nobody"})
        assert trial.status_code == 400
        assert trial.json()["detail"] == "That didn't match."
    blocked = client.post("/api/recover/password/start", json={"username": "matt"})
    assert blocked.status_code == 429
    assert blocked.json()["detail"] == "Too many attempts. Wait 15 minutes."
    clock["now"] += 15 * 60 + 1
    again = client.post("/api/recover/password/start", json={"username": "nobody"})
    assert again.status_code == 400
    assert again.json()["detail"] == "That didn't match."


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        data_dir=tmp_path,
        ollama_url="http://127.0.0.1:11434",
        qdrant_url="http://127.0.0.1:6333",
        default_model="qwen3.5-9b-4k",
        host="127.0.0.1",
        port=8600,
        secure_cookies=False,
        secret_key_file=tmp_path / "secret.key",
    )


def test_legacy_user_and_rows_survive_migration(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    pw = auth.hash_password("legacy-pass-1234")
    conn = sqlite3.connect(settings.db_path)
    conn.executescript(
        "CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE COLLATE NOCASE, "
        "pw_hash TEXT NOT NULL, is_admin INTEGER NOT NULL DEFAULT 0, is_active INTEGER NOT NULL DEFAULT 1, "
        "created_at INTEGER NOT NULL, can_exec INTEGER NOT NULL DEFAULT 0);"
        "CREATE TABLE conversations (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, title TEXT NOT NULL, "
        "model TEXT NOT NULL, kb TEXT NOT NULL DEFAULT 'none', created_at INTEGER NOT NULL, "
        "updated_at INTEGER NOT NULL);"
        "CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);"
    )
    conn.execute(
        "INSERT INTO users(username, pw_hash, is_admin, is_active, created_at, can_exec) "
        "VALUES ('matt', ?, 1, 1, 1, 1)",
        (pw,),
    )
    conn.execute(
        "INSERT INTO conversations(user_id, title, model, created_at, updated_at) VALUES (1, 'keep me', 'qwen', 1, 1)"
    )
    conn.execute("INSERT INTO settings(key, value) VALUES ('code_repos_root', '/home/matt/repos')")
    conn.commit()
    conn.close()
    app = create_app(settings, kbs={})
    init_db(settings.db_path)
    with connect(settings.db_path) as db:
        row = db.execute(
            "SELECT username, see_all_repos, may_see_all, setup_done, display_name FROM users"
        ).fetchone()
        assert row["username"] == "matt"
        assert row["see_all_repos"] == 1 and row["may_see_all"] == 1 and row["setup_done"] == 1
        assert row["display_name"] == ""
        kept = db.execute("SELECT title, project FROM conversations").fetchone()
        assert kept["title"] == "keep me" and kept["project"] == ""
        root = db.execute("SELECT value FROM settings WHERE key = 'code_repos_root'").fetchone()
        assert root["value"] == "/home/matt/repos"
        version = db.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
        assert version["value"] == str(SCHEMA_VERSION)
        flags = db.execute(
            "SELECT invest_on, invest_write, invest_auto, cred_warned FROM conversations"
        ).fetchone()
        assert flags["invest_on"] == 0 and flags["invest_write"] == 0
        assert flags["invest_auto"] == "" and flags["cred_warned"] == 0
    client = TestClient(app)
    client.headers.update({"X-Ember": "1"})
    login(client, "matt", "legacy-pass-1234")
    assert client.get("/api/me").json()["needs_setup"] is False


def test_migration_with_no_users_then_signup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EMBER_SIGNUP", "open")
    settings = _settings(tmp_path)
    conn = sqlite3.connect(settings.db_path)
    conn.executescript(
        "CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);"
        "CREATE TABLE audit (id INTEGER PRIMARY KEY, at INTEGER NOT NULL, user_id INTEGER, "
        "event TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '');"
        "INSERT INTO settings(key, value) VALUES ('code_repos_root', '/home/matt/repos');"
        "INSERT INTO audit(at, user_id, event, detail) VALUES (1, NULL, 'kept', 'old-event');"
    )
    conn.commit()
    conn.close()
    auth.RECOVERY.reset()
    app = create_app(settings, kbs={})
    client = TestClient(app)
    client.headers.update({"X-Ember": "1"})
    made = _signup(client)
    assert made.status_code == 200, made.text  # type: ignore[attr-defined]
    with connect(settings.db_path) as db:
        assert db.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1
        assert db.execute("SELECT detail FROM audit WHERE event = 'kept'").fetchone()["detail"] == "old-event"
        saved_root = db.execute("SELECT value FROM settings WHERE key = 'code_repos_root'").fetchone()
        assert saved_root["value"] == "/home/matt/repos"


def _git(repo: Path, *args: str) -> None:
    subprocess.run([GIT, "-C", str(repo), *args], check=True, capture_output=True, timeout=60)  # noqa: S603


def _checkout(parent: Path, name: str) -> Path:
    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    repo = parent / name
    repo.mkdir()
    subprocess.run([GIT, "init", "-b", "main", str(repo)], check=True, capture_output=True, timeout=60)  # noqa: S603
    _git(repo, "config", "user.email", "matt@localhost")
    _git(repo, "config", "user.name", "Matt")
    (repo / "a.py").write_text("value = 1\n")
    _git(repo, "add", "a.py")
    _git(repo, "commit", "-m", "start")
    _git(repo, "remote", "add", "origin", f"https://user:ghp_secret@mint/git/{name}.git")
    return repo


def _code_root(client: TestClient, root: Path) -> None:
    login(client, "matt", ADMIN_PW)
    assert client.put("/api/admin/exec", json={"exec_enabled": True}).status_code == 200
    saved = client.put("/api/code/settings", json={
        "repos_root": str(root), "git_remote": "origin",
        "planner_model": "qwen3.5-9b-4k", "worker_model": "llama3.2-4k",
    })
    assert saved.status_code == 200, saved.text
    client.post("/api/logout")


def test_wizard_filters_repos_and_legacy_sees_all(client: TestClient, tmp_path: Path) -> None:
    root = tmp_path / "repos"
    root.mkdir()
    _checkout(root, "widget")
    _checkout(root, "other")
    _code_root(client, root)
    assert _signup(client).status_code == 200  # type: ignore[attr-defined]
    view = client.get("/api/account").json()
    assert view["display_name"] == "Ada Lovelace" and view["email"] == "ada@home.lan"
    assert view["needs_setup"] is True and view["can_see_all"] is False
    names = {item["name"]: item["remote"] for item in view["repos"]}
    assert set(names) == {"widget", "other"}
    assert "ghp_secret" not in names["widget"] and names["widget"].startswith("https://mint/")
    saved = client.put("/api/account", json={
        "display_name": "Ada Lovelace", "email": "ada@home.lan", "commit_as_id": None,
        "repos": ["widget"], "see_all_repos": True,
    })
    assert saved.status_code == 200, saved.text
    assert saved.json()["see_all_repos"] is False
    assert client.get("/api/me").json()["needs_setup"] is False
    shown = client.get("/api/code/settings").json()
    assert [item["name"] for item in shown["repos"]] == ["widget"]
    denied = client.post("/api/code/jobs", json={"repo": "other", "request": "set value to 2"})
    assert denied.status_code == 400 and "not in your list" in denied.json()["detail"]
    assert client.get("/api/code/repos/other").status_code == 400
    client.post("/api/logout")
    login(client, "matt", ADMIN_PW)
    matt_repos = {item["name"] for item in client.get("/api/code/settings").json()["repos"]}
    assert matt_repos == {"widget", "other"}
    client.post("/api/logout")
    login(client, "rain", USER_PW)
    rain_repos = {item["name"] for item in client.get("/api/code/settings").json()["repos"]}
    assert rain_repos == {"widget", "other"}
    assert client.get("/api/capabilities").json()["can_exec"] is False


def test_commit_uses_chosen_account_not_git_config(
    client: TestClient, settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "repos"
    root.mkdir()
    widget = _checkout(root, "widget")
    _code_root(client, root)
    assert _signup(client, username="bob", email="bob@home.lan", name="Bob Builder").status_code == 200  # type: ignore[attr-defined]
    bob_id = client.get("/api/me").json()["id"]
    client.post("/api/logout")
    assert _signup(client).status_code == 200  # type: ignore[attr-defined]
    ada_id = client.get("/api/me").json()["id"]
    view = client.get("/api/account").json()
    assert any(item["id"] == bob_id for item in view["identities"])
    saved = client.put("/api/account", json={
        "display_name": "Ada Lovelace", "email": "ada@home.lan", "commit_as_id": bob_id,
        "repos": ["widget"], "see_all_repos": False,
    })
    assert saved.status_code == 200, saved.text
    plan = '{"summary": "Set the value", "steps": []}'
    with connect(settings.db_path) as conn:
        conn.execute(
            "INSERT INTO code_jobs(user_id, repo, branch, request, planner_model, worker_model, status, summary, "
            "plan_json, step_index, error, created_at, updated_at) "
            "VALUES (?, 'widget', 'main', 'set it', 'qwen3.5-9b-4k', 'llama3.2-4k', 'done', 'Set the value', "
            "?, 0, '', 1, 1)",
            (ada_id, plan),
        )
        job_id = int(conn.execute("SELECT id FROM code_jobs WHERE user_id = ?", (ada_id,)).fetchone()["id"])
    (widget / "a.py").write_text("value = 2\n")
    real = codework.git_run

    def wrapped(
        folder: Path, args: list[str], timeout: int = 60, *, identity: tuple[str, str] | None = None,
    ) -> tuple[int, str]:
        if args and args[0] == "push":
            return 0, "ok"
        return real(folder, args, timeout, identity=identity)

    monkeypatch.setattr(codework, "git_run", wrapped)
    done = client.post(f"/api/code/jobs/{job_id}/commit", json={"message": "Set the value"})
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "committed"
    log = subprocess.run(  # noqa: S603
        [GIT, "-C", str(widget), "log", "-1", "--format=%an%n%ae"],
        capture_output=True, text=True, check=True, timeout=60,
    )
    assert log.stdout.splitlines() == ["Bob Builder", "bob@home.lan"]
    local = subprocess.run(  # noqa: S603
        [GIT, "-C", str(widget), "config", "--local", "--get", "user.name"],
        capture_output=True, text=True, check=True, timeout=60,
    )
    assert local.stdout.strip() == "Matt"
