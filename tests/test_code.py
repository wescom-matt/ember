"""Code tab: planner parsing, worker steps, diffs, path refusal, confirm gate."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ember import codework, ollama
from ember.codework import (
    CodeDenied,
    CodeError,
    NeedConfirm,
    apply_prepared,
    build_edit,
    fill_step,
    guard_command,
    inside_repo,
    make_plan,
    preview,
    write_file,
)
from ember.runner import RunResult
from tests.conftest import ADMIN_PW, USER_PW, login


def _repo(path: Path) -> Path:
    repo = path / "repo"
    repo.mkdir()
    (repo / "a.py").write_text("value = 1\n")
    return repo


GIT = shutil.which("git") or "/usr/bin/git"


def _git(repo: Path, *args: str) -> None:
    subprocess.run([GIT, "-C", str(repo), *args], check=True, capture_output=True, timeout=60)  # noqa: S603


def _git_repo(path: Path) -> Path:
    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    repo = path / "widget"
    repo.mkdir()
    subprocess.run([GIT, "init", "-b", "main", str(repo)], check=True, capture_output=True, timeout=60)  # noqa: S603
    _git(repo, "config", "user.email", "matt@localhost")
    _git(repo, "config", "user.name", "Matt")
    (repo / "a.py").write_text("value = 1\n")
    _git(repo, "add", "a.py")
    _git(repo, "commit", "-m", "start")
    return repo


def test_planner_retries_once_then_parses(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    seen = {"n": 0, "rejected": False}

    def complete(model: str, messages: list[dict[str, str]], schema: dict, max_tokens: int) -> str:
        seen["n"] += 1
        if seen["n"] == 1:
            return "not json at all"
        seen["rejected"] = any("Rejected:" in item["content"] for item in messages)
        return json.dumps({
            "summary": "Set value to 2",
            "steps": [{"n": 1, "kind": "edit", "path": "a.py", "summary": "Set value to 2", "command": ""}],
        })

    plan = make_plan(complete, "qwen3.5-9b-4k", repo, "set value to 2")
    assert seen["n"] == 2
    assert seen["rejected"] is True
    assert plan["steps"][0]["path"] == "a.py"
    assert plan["steps"][0]["kind"] == "edit"


def test_planner_asks_instead_of_guessing(tmp_path: Path) -> None:
    repo = _repo(tmp_path)

    def complete(model: str, messages: list[dict[str, str]], schema: dict, max_tokens: int) -> str:
        return "still not json"

    with pytest.raises(CodeError, match="couldn't"):
        make_plan(complete, "qwen3.5-9b-4k", repo, "set value to 2")


def test_worker_replace_then_apply(tmp_path: Path) -> None:
    repo = _repo(tmp_path)

    def complete(model: str, messages: list[dict[str, str]], schema: dict, max_tokens: int) -> str:
        return json.dumps({"mode": "replace", "text": "value = 2\n"})

    step = {"n": 1, "kind": "edit", "path": "a.py", "summary": "Set value to 2", "command": "", "status": "pending"}
    proposed = preview(repo, fill_step(complete, "llama3.2-4k", step, "value = 1\n"))
    assert proposed["status"] == "proposed"
    apply_prepared(repo, proposed, confirm=True, exec_on=True)
    assert (repo / "a.py").read_text(encoding="utf-8") == "value = 2\n"


def test_unified_diff_applies_inside_repo(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / "a.py").write_text("def a():\n    return 1\n")
    diff = "@@ -1,2 +1,2 @@\n def a():\n-    return 1\n+    return 2\n"
    new, shown = build_edit(repo, "a.py", "diff", diff)
    assert "return 2" in new
    assert "return 2" in shown
    step = {"kind": "edit", "path": "a.py", "mode": "diff", "text": diff, "status": "pending", "summary": "change"}
    proposed = preview(repo, step)
    with pytest.raises(NeedConfirm):
        apply_prepared(repo, proposed, confirm=False, exec_on=True)
    assert "return 1" in (repo / "a.py").read_text(encoding="utf-8")
    apply_prepared(repo, proposed, confirm=True, exec_on=True)
    assert "return 2" in (repo / "a.py").read_text(encoding="utf-8")


def test_paths_outside_the_repo_are_refused(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (repo / "link").symlink_to(outside, target_is_directory=True)
    for rel in ("../nope.txt", "/etc/passwd", "link/x.txt", "foo/../../nope.txt"):
        with pytest.raises(CodeError, match="outside"):
            inside_repo(repo, rel)
        with pytest.raises(CodeError, match="outside"):
            write_file(repo, rel, "nope\n")
    assert not (tmp_path / "nope.txt").exists()
    assert not (outside / "x.txt").exists()
    stepped = {
        "kind": "run", "status": "proposed", "risk": "risky", "command": "tee /etc/ember-test-out",
        "text": "tee /etc/ember-test-out", "summary": "write outside",
    }
    with pytest.raises(CodeError, match="outside"):
        apply_prepared(repo, stepped, confirm=True, exec_on=True)
    assert not Path("/etc/ember-test-out").exists()


def test_confirm_gate_blocks_risky_until_ok(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _repo(tmp_path)
    called: dict[str, str] = {}

    def fake(command: str, timeout: int, cwd: str | None = None) -> RunResult:
        called["ran"] = command
        return RunResult(exit_code=0, output="ok", error="")

    monkeypatch.setattr(codework, "run_local", fake)
    proposed = preview(repo, {
        "kind": "run", "status": "pending", "command": "rm -rf build", "text": "rm -rf build",
        "mode": "command", "summary": "remove the build folder", "path": "",
    })
    assert proposed["risk"] == "risky"
    with pytest.raises(NeedConfirm):
        apply_prepared(repo, proposed, confirm=False, exec_on=True)
    with pytest.raises(CodeDenied):
        apply_prepared(repo, proposed, confirm=True, exec_on=False)
    assert "ran" not in called
    apply_prepared(repo, proposed, confirm=True, exec_on=True)
    assert called["ran"] == "rm -rf build"


def test_force_push_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _git_repo(tmp_path)
    with pytest.raises(CodeError):
        guard_command("git push --force origin main")
    with pytest.raises(CodeError):
        codework.git_run(repo, ["push", "origin", "+main:main"])
    (repo / "a.py").write_text("value = 2\n")
    calls: list[list[str]] = []
    idents: list[tuple[str, str] | None] = []
    real = codework.git_run

    def wrapped(
        folder: Path, args: list[str], timeout: int = 60, *, identity: tuple[str, str] | None = None,
    ) -> tuple[int, str]:
        calls.append(list(args))
        idents.append(identity)
        if args[0] == "push":
            return 0, "ok"
        return real(folder, args, timeout, identity=identity)

    monkeypatch.setattr(codework, "git_run", wrapped)
    note = codework.commit_and_push(repo, "origin", "main", "Set the value", ("Matt", "matt@localhost"))
    assert "Jenkins" in note
    assert ["push", "origin", "main:main"] in calls
    assert idents[calls.index(["commit", "-m", "Set the value"])] == ("Matt", "matt@localhost")
    assert idents[calls.index(["push", "origin", "main:main"])] is None
    assert all("--force" not in args and "-f" not in args for args in calls)


def test_commit_identity_is_per_command(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _git_repo(tmp_path)
    _git(repo, "config", "--unset", "user.name")
    _git(repo, "config", "--unset", "user.email")
    (repo / "a.py").write_text("value = 2\n")
    recorded: list[list[str]] = []
    real_run = subprocess.run

    def spy(cmd: list[str] | str, **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        if isinstance(cmd, list):
            recorded.append([str(part) for part in cmd])
            if "push" in cmd:
                return subprocess.CompletedProcess(cmd, 0, stdout=b"ok\n")
        return real_run(cmd, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(codework.subprocess, "run", spy)
    note = codework.commit_and_push(repo, "origin", "main", "Set the value", ("Ada Lovelace", "ada@home.lan"))
    assert "Jenkins" in note
    commit = [cmd for cmd in recorded if "commit" in cmd][-1]
    assert "user.name=Ada Lovelace" in commit
    assert "user.email=ada@home.lan" in commit
    push = [cmd for cmd in recorded if "push" in cmd][-1]
    assert all(not part.startswith("user.") for part in push)
    assert all("config" not in cmd for cmd in recorded)
    log = subprocess.run(  # noqa: S603
        [GIT, "-C", str(repo), "log", "-1", "--format=%an%n%ae%n%cn%n%ce"],
        capture_output=True, text=True, check=True, timeout=60,
    )
    assert log.stdout.splitlines() == ["Ada Lovelace", "ada@home.lan", "Ada Lovelace", "ada@home.lan"]
    local = subprocess.run(  # noqa: S603
        [GIT, "-C", str(repo), "config", "--local", "--get", "user.name"],
        capture_output=True, timeout=60,
    )
    assert local.returncode != 0


def _enable(client: TestClient) -> None:
    login(client, "matt", ADMIN_PW)
    assert client.put("/api/admin/exec", json={"exec_enabled": True}).status_code == 200


def _complete(payload: dict[str, str]) -> object:
    def complete(
        base_url: str, model: str, messages: list[dict[str, str]], max_tokens: int, schema: dict | None = None,
    ) -> str:
        system = messages[0]["content"] if messages else ""
        if system.startswith("You fill in one code step"):
            return payload["worker"]
        return payload["plan"]

    return complete


def test_code_helper_is_the_fast_default_model(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EMBER_WORKER_MODEL", raising=False)
    _enable(client)
    assert client.get("/api/code/settings").json()["worker_model"] == "qwen3.5:4b"


def test_api_plan_apply_and_confirm_gate(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "repos"
    root.mkdir()
    repo = _git_repo(root)
    _enable(client)
    saved = client.put("/api/code/settings", json={
        "repos_root": str(root), "git_remote": "origin",
        "planner_model": "qwen3.5-9b-4k", "worker_model": "llama3.2-4k",
    })
    assert saved.status_code == 200, saved.text
    assert any(item["name"] == "widget" for item in saved.json()["repos"])
    monkeypatch.setattr(ollama, "complete", _complete({
        "plan": json.dumps({"summary": "Set value to 2", "steps": [
            {"n": 1, "kind": "edit", "path": "a.py", "summary": "Set value to 2", "command": ""},
        ]}),
        "worker": json.dumps({"mode": "replace", "text": "value = 2\n"}),
    }))
    created = client.post("/api/code/jobs", json={"repo": "widget", "request": "set value to 2"})
    assert created.status_code == 200, created.text
    job = created.json()
    assert job["status"] == "awaiting_approval"
    job_id = job["id"]
    outside = client.post(f"/api/code/jobs/{job_id}/plan", json={"text": "1. edit ../secret — steal it"})
    assert outside.status_code == 400
    assert "outside" in outside.json()["detail"]
    approved = client.post(f"/api/code/jobs/{job_id}/approve")
    assert approved.status_code == 200
    prepared = client.post(f"/api/code/jobs/{job_id}/prepare")
    assert prepared.status_code == 200, prepared.text
    assert prepared.json()["needs_confirm"] is True
    blocked = client.post(f"/api/code/jobs/{job_id}/apply", json={"confirm": False})
    assert blocked.status_code == 409
    assert (repo / "a.py").read_text(encoding="utf-8") == "value = 1\n"
    client.put("/api/admin/exec", json={"exec_enabled": False})
    denied = client.post(f"/api/code/jobs/{job_id}/apply", json={"confirm": True})
    assert denied.status_code == 403
    assert (repo / "a.py").read_text(encoding="utf-8") == "value = 1\n"
    client.put("/api/admin/exec", json={"exec_enabled": True})
    applied = client.post(f"/api/code/jobs/{job_id}/apply", json={"confirm": True})
    assert applied.status_code == 200, applied.text
    assert applied.json()["status"] == "done"
    assert (repo / "a.py").read_text(encoding="utf-8") == "value = 2\n"
    client.post("/api/logout")
    login(client, "rain", USER_PW)
    forbidden = client.put("/api/code/settings", json={"repos_root": str(root), "git_remote": "origin"})
    assert forbidden.status_code == 403
