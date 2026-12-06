"""Code tab HTTP: pick a project, approve a plan, apply one step, send it to Jenkins."""

from __future__ import annotations

import json
import logging
import os
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from ember import accounts, config, ollama, tools
from ember.codework import (
    RISKY,
    CodeError,
    apply_prepared,
    check_branch,
    check_plan,
    check_remote,
    check_repos_root,
    clean_message,
    commit_and_push,
    ensure_branch,
    file_for_worker,
    fill_step,
    fix_count,
    format_plan,
    list_repos,
    local_branches,
    make_fix,
    make_plan,
    parse_edited_plan,
    preview,
    repo_path,
    view_step,
)
from ember.codework import (
    current_branch as read_branch,
)
from ember.db import audit, connect, now, set_setting
from ember.deps import Admin, User, _check_model, _db

LOG = logging.getLogger("ember.code")
MAX_JOBS = 20


class CodeSettingsIn(BaseModel):
    repos_root: str = Field(min_length=1, max_length=300)
    git_remote: str = Field(default=config.DEFAULT_GIT_REMOTE, min_length=1, max_length=40)
    planner_model: str = Field(default="", max_length=100)
    worker_model: str = Field(default="", max_length=100)


class JobIn(BaseModel):
    repo: str = Field(min_length=1, max_length=80)
    request: str = Field(min_length=3, max_length=4_000)
    branch: str = Field(default="", max_length=80)
    planner_model: str = Field(default="", max_length=100)
    worker_model: str = Field(default="", max_length=100)


class PlanTextIn(BaseModel):
    text: str = Field(min_length=1, max_length=4_000)


class ApplyIn(BaseModel):
    confirm: bool = False


class CommitIn(BaseModel):
    message: str = Field(default="", max_length=200)


def _http(exc: CodeError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=str(exc)[:300])


def _guarded[T](fn: Callable[..., T]) -> Callable[..., T]:
    """Turn a CodeError into an HTTP error after the database transaction ends."""

    def wrapped(*args: Any, **kwargs: Any) -> T:
        try:
            return fn(*args, **kwargs)
        except CodeError as exc:
            raise _http(exc) from exc

    return wrapped


def _soft(exc: CodeError) -> bool:
    return str(exc).startswith("I couldn't")


def _pref(conn: sqlite3.Connection, key: str, env_name: str, default: str) -> str:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    if row is not None and str(row["value"]).strip():
        return str(row["value"]).strip()
    env = os.environ.get(env_name, "").strip()
    return env or default


def _config(conn: sqlite3.Connection) -> dict[str, str]:
    return {
        "repos_root": _pref(conn, "code_repos_root", "EMBER_REPOS_ROOT", ""),
        "git_remote": _pref(conn, "code_git_remote", "EMBER_GIT_REMOTE", config.DEFAULT_GIT_REMOTE),
        "planner_model": _pref(conn, "code_planner_model", "EMBER_PLANNER_MODEL", ""),
        "worker_model": _pref(conn, "code_worker_model", "EMBER_WORKER_MODEL", config.DEFAULT_WORKER_MODEL),
    }


def _root_repo(conn: sqlite3.Connection, name: str) -> tuple[Path, Path, str]:
    cfg = _config(conn)
    root = check_repos_root(cfg["repos_root"])
    return root, repo_path(root, name), check_remote(cfg["git_remote"])


def _load(conn: sqlite3.Connection, job_id: int, user_id: int) -> sqlite3.Row:
    row = conn.execute(
        "SELECT id, user_id, repo, branch, request, planner_model, worker_model, status, summary, "
        "plan_json, step_index, error FROM code_jobs WHERE id = ? AND user_id = ?",
        (job_id, user_id),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="that coding job was not found")
    return cast(sqlite3.Row, row)


def _steps(row: sqlite3.Row) -> tuple[dict[str, Any], list[Any], int]:
    try:
        plan = json.loads(row["plan_json"] or "{}")
    except json.JSONDecodeError as exc:
        raise CodeError("the saved plan is damaged") from exc
    if not isinstance(plan, dict) or not isinstance(plan.get("steps"), list):
        raise CodeError("the saved plan is damaged")
    return plan, plan["steps"], int(row["step_index"])


def _store(
    conn: sqlite3.Connection, row: sqlite3.Row, status: str, plan: dict[str, Any], index: int, error: str,
) -> None:
    blob = json.dumps(plan, ensure_ascii=False)
    if len(blob) > 200_000:
        raise CodeError("the plan is too large to save")
    summary = str(plan.get("summary") or row["summary"] or "")[:400]
    conn.execute(
        "UPDATE code_jobs SET status = ?, summary = ?, plan_json = ?, step_index = ?, error = ?, updated_at = ? "
        "WHERE id = ?",
        (status, summary, blob, index, error[:500], now(), int(row["id"])),
    )


def _view(row: sqlite3.Row) -> dict[str, Any]:
    plan, steps, idx = _steps(row)
    clean = [step for step in steps if isinstance(step, dict)][:8]
    current = clean[idx] if 0 <= idx < len(clean) else None
    return {
        "id": int(row["id"]),
        "repo": row["repo"],
        "branch": row["branch"],
        "request": row["request"],
        "status": row["status"],
        "summary": plan.get("summary") or row["summary"],
        "error": row["error"],
        "step_index": idx,
        "step_count": len(clean),
        "planner_model": row["planner_model"],
        "worker_model": row["worker_model"],
        "steps": [view_step(step) for step in clean],
        "current": view_step(current),
        "plan_text": format_plan(clean),
        "needs_confirm": bool(current and current.get("status") == "proposed" and current.get("risk") == RISKY),
    }


def _public(conn: sqlite3.Connection, job_id: int, user_id: int) -> dict[str, Any]:
    return _view(_load(conn, job_id, user_id))


def _insert(
    conn: sqlite3.Connection, user_id: int, repo: str, branch: str, request: str,
    planner: str, worker: str, status: str, plan: dict[str, Any], error: str,
) -> int:
    blob = json.dumps(plan, ensure_ascii=False)
    if len(blob) > 200_000:
        raise CodeError("the plan is too large to save")
    stamp = now()
    cur = conn.execute(
        "INSERT INTO code_jobs(user_id, repo, branch, request, planner_model, worker_model, status, summary, "
        "plan_json, step_index, error, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)",
        (user_id, repo, branch, request[:4000], planner, worker, status, str(plan.get("summary") or "")[:400],
         blob, error[:500], stamp, stamp),
    )
    conn.execute("DELETE FROM code_jobs WHERE id <= (SELECT IFNULL(MAX(id), 0) FROM code_jobs) - ?", (500,))
    return int(cur.lastrowid or 0)


def _complete(settings: Any) -> Any:
    def complete(model: str, messages: list[dict[str, str]], schema: dict[str, Any], max_tokens: int) -> str:
        return ollama.complete(settings.ollama_url, model, messages, max_tokens, schema=schema)

    return complete


def _pair(request: Request, planner_in: str, worker_in: str, cfg: dict[str, str]) -> tuple[str, str]:
    settings = request.app.state.settings
    planner = _check_model(request, (planner_in or cfg["planner_model"] or settings.default_model).strip())
    worker = _check_model(request, (worker_in or cfg["worker_model"] or config.DEFAULT_WORKER_MODEL).strip())
    return planner, worker


def _repos(cfg: dict[str, str]) -> tuple[list[dict[str, str]], str]:
    if not cfg["repos_root"]:
        return [], "An admin needs to set the folder of projects."
    try:
        return list_repos(check_repos_root(cfg["repos_root"]), cfg["git_remote"]), ""
    except CodeError as exc:
        return [], str(exc)


def _filter_repos(
    repos: list[dict[str, str]], problem: str, allowed: set[str] | None,
) -> tuple[list[dict[str, str]], str]:
    if problem:
        return [], problem
    if allowed is None:
        return repos, ""
    chosen = [item for item in repos if item["name"] in allowed]
    if not chosen:
        return [], "No projects are selected for this account. Open Account to choose some."
    return chosen, ""


def _advance(steps: list[Any], index: int) -> tuple[int, str]:
    nxt = index + 1
    if nxt >= len(steps):
        return index, "done"
    return nxt, "ready"


def _current(steps: list[Any], index: int) -> dict[str, Any]:
    if index < 0 or index >= len(steps) or not isinstance(steps[index], dict):
        raise CodeError("that step is missing")
    return cast(dict[str, Any], steps[index])


def register_code_routes(app: FastAPI) -> None:
    @app.get("/api/code/settings")
    def code_settings(user: User, request: Request) -> dict[str, Any]:
        with connect(_db(request)) as conn:
            cfg = _config(conn)
            caps = tools.capabilities(conn, user["id"])
            allowed = accounts.allowed_names(conn, user["id"])
            commit_as = accounts.identity_label(conn, user["id"])
        repos, problem = _filter_repos(*_repos(cfg), allowed)
        models = _model_list(request)
        shown = dict(cfg)
        if not shown["planner_model"]:
            shown["planner_model"] = request.app.state.settings.default_model
        return {
            **shown, "repos": repos, "root_error": problem, "models": models,
            "is_admin": user["is_admin"], "commit_as": commit_as, **caps,
        }

    @app.put("/api/code/settings")
    def save_code_settings(body: CodeSettingsIn, admin: Admin, request: Request) -> dict[str, Any]:
        try:
            root = check_repos_root(body.repos_root)
            remote = check_remote(body.git_remote)
            planner = _check_model(request, body.planner_model) if body.planner_model else ""
            worker_name = body.worker_model or config.DEFAULT_WORKER_MODEL
            worker = _check_model(request, worker_name)
        except CodeError as exc:
            raise _http(exc) from exc
        with connect(_db(request)) as conn:
            set_setting(conn, "code_repos_root", root.as_posix())
            set_setting(conn, "code_git_remote", remote)
            set_setting(conn, "code_planner_model", planner)
            set_setting(conn, "code_worker_model", worker)
            audit(conn, admin["id"], "code_settings", f"remote={remote}")
        return code_settings(admin, request)

    @app.get("/api/code/repos/{name}")
    def code_repo(name: str, user: User, request: Request) -> dict[str, Any]:
        try:
            with connect(_db(request)) as conn:
                if not accounts.repo_visible(conn, user["id"], name):
                    raise CodeError("that project is not in your list")
                _root, repo, _remote = _root_repo(conn, name)
            branch = read_branch(repo)
            branches = local_branches(repo)
        except CodeError as exc:
            raise _http(exc) from exc
        return {"name": name, "branch": branch, "branches": branches[:40]}

    @app.get("/api/code/jobs")
    def code_jobs(user: User, request: Request) -> dict[str, Any]:
        with connect(_db(request)) as conn:
            rows = conn.execute(
                "SELECT id, repo, branch, request, status, summary, updated_at FROM code_jobs "
                "WHERE user_id = ? ORDER BY id DESC LIMIT ?",
                (user["id"], MAX_JOBS),
            ).fetchall()
        return {"jobs": [dict(row) for row in rows]}

    @app.post("/api/code/jobs")
    def create_job(body: JobIn, user: User, request: Request) -> dict[str, Any]:
        return _create_job(body, user, request)

    @app.get("/api/code/jobs/{job_id}")
    def get_job(job_id: int, user: User, request: Request) -> dict[str, Any]:
        try:
            with connect(_db(request)) as conn:
                return _public(conn, job_id, user["id"])
        except CodeError as exc:
            raise _http(exc) from exc

    @app.post("/api/code/jobs/{job_id}/plan")
    def edit_plan(job_id: int, body: PlanTextIn, user: User, request: Request) -> dict[str, Any]:
        return _edit_plan(job_id, body, user, request)

    @app.post("/api/code/jobs/{job_id}/approve")
    def approve_job(job_id: int, user: User, request: Request) -> dict[str, Any]:
        return _approve(job_id, user, request)

    @app.post("/api/code/jobs/{job_id}/reject")
    def reject_job(job_id: int, user: User, request: Request) -> dict[str, Any]:
        return _reject(job_id, user, request)

    @app.post("/api/code/jobs/{job_id}/prepare")
    def prepare_job(job_id: int, user: User, request: Request) -> dict[str, Any]:
        return _prepare(job_id, user, request)

    @app.post("/api/code/jobs/{job_id}/apply")
    def apply_job(job_id: int, body: ApplyIn, user: User, request: Request) -> dict[str, Any]:
        return _apply(job_id, body, user, request)

    @app.post("/api/code/jobs/{job_id}/skip")
    def skip_job(job_id: int, user: User, request: Request) -> dict[str, Any]:
        return _skip(job_id, user, request)

    @app.post("/api/code/jobs/{job_id}/fix")
    def fix_job(job_id: int, user: User, request: Request) -> dict[str, Any]:
        return _fix(job_id, user, request)

    @app.post("/api/code/jobs/{job_id}/commit")
    def commit_job(job_id: int, body: CommitIn, user: User, request: Request) -> dict[str, Any]:
        return _commit(job_id, body, user, request)


def _model_list(request: Request) -> list[dict[str, Any]]:
    try:
        return ollama.list_models(request.app.state.settings.ollama_url)
    except RuntimeError as exc:
        LOG.warning("code model list failed: %s", exc)
        return []


@_guarded
def _create_job(body: JobIn, user: User, request: Request) -> dict[str, Any]:
    with connect(_db(request)) as conn:
        cfg = _config(conn)
        if not accounts.repo_visible(conn, user["id"], body.repo):
            raise CodeError("that project is not in your list")
    try:
        root = check_repos_root(cfg["repos_root"])
        repo = repo_path(root, body.repo)
        branch = ensure_branch(repo, body.branch)
        if body.branch:
            check_branch(body.branch)
    except CodeError as exc:
        raise _http(exc) from exc
    planner, worker = _pair(request, body.planner_model, body.worker_model, cfg)
    try:
        plan = make_plan(_complete(request.app.state.settings), planner, repo, body.request)
        status, error = "awaiting_approval", ""
    except CodeError as exc:
        if not _soft(exc):
            raise _http(exc) from exc
        plan, status, error = {"summary": "", "steps": []}, "needs_you", str(exc)
        LOG.info("code plan needs the user: %s", error[:200])
    with connect(_db(request)) as conn:
        job_id = _insert(conn, user["id"], body.repo, branch, body.request, planner, worker, status, plan, error)
        audit(conn, user["id"], "code_plan", f"repo={body.repo} status={status}")
        return _public(conn, job_id, user["id"])


@_guarded
def _edit_plan(job_id: int, body: PlanTextIn, user: User, request: Request) -> dict[str, Any]:
    with connect(_db(request)) as conn:
        row = _load(conn, job_id, user["id"])
        if row["status"] not in ("awaiting_approval", "needs_you"):
            raise HTTPException(status_code=400, detail="the plan can be changed before you approve it")
        plan, _steps_now, _idx = _steps(row)
        _root, repo, _remote = _root_repo(conn, str(row["repo"]))
    try:
        steps = parse_edited_plan(body.text)
        plan = {"summary": plan.get("summary") or "Custom plan", "steps": steps}
        check_plan(repo, plan)
    except CodeError as exc:
        raise _http(exc) from exc
    with connect(_db(request)) as conn:
        row = _load(conn, job_id, user["id"])
        _store(conn, row, "awaiting_approval", plan, 0, "")
        audit(conn, user["id"], "code_plan", f"repo={row['repo']} edited")
        return _public(conn, job_id, user["id"])


@_guarded
def _approve(job_id: int, user: User, request: Request) -> dict[str, Any]:
    with connect(_db(request)) as conn:
        row = _load(conn, job_id, user["id"])
        plan, steps, index = _steps(row)
        _root, repo, _remote = _root_repo(conn, str(row["repo"]))
        if row["status"] == "awaiting_approval":
            if not steps:
                raise HTTPException(status_code=400, detail="write a plan first")
            check_plan(repo, plan)
            status, index = "ready", 0
        elif row["status"] == "awaiting_fix":
            status = "ready"
        else:
            raise HTTPException(status_code=400, detail="there is nothing to approve")
        _store(conn, row, status, plan, index, "")
        audit(conn, user["id"], "code_approve", f"repo={row['repo']}")
        return _public(conn, job_id, user["id"])


@_guarded
def _reject(job_id: int, user: User, request: Request) -> dict[str, Any]:
    with connect(_db(request)) as conn:
        row = _load(conn, job_id, user["id"])
        if row["status"] in ("committed", "rejected"):
            raise HTTPException(status_code=400, detail="this is already finished")
        plan, steps, index = _steps(row)
        applied = any(isinstance(step, dict) and step.get("status") == "applied" for step in steps)
        if applied:
            status, error = "done", "Stopped. You can still send what was saved."
        else:
            status, error = "rejected", "Stopped. Nothing else will run."
        _store(conn, row, status, plan, index, error)
        audit(conn, user["id"], "code_reject", f"repo={row['repo']}")
        return _public(conn, job_id, user["id"])


@_guarded
def _prepare(job_id: int, user: User, request: Request) -> dict[str, Any]:
    with connect(_db(request)) as conn:
        row = _load(conn, job_id, user["id"])
        if row["status"] != "ready":
            raise HTTPException(status_code=400, detail="approve the plan first")
        plan, steps, index = _steps(row)
        step = dict(_current(steps, index))
        if step.get("status") == "proposed":
            return _view(row)
        if step.get("status") != "pending":
            raise HTTPException(status_code=400, detail="this step is already done")
        _root, repo, _remote = _root_repo(conn, str(row["repo"]))
        worker = str(row["worker_model"])
    try:
        filled = fill_step(_complete(request.app.state.settings), worker, step, file_for_worker(repo, step))
        proposed = preview(repo, filled)
    except CodeError as exc:
        return _prepare_failed(job_id, user, request, plan, index, exc)
    plan["steps"][index] = proposed
    with connect(_db(request)) as conn:
        row = _load(conn, job_id, user["id"])
        _store(conn, row, "ready", plan, index, "")
        audit(conn, user["id"], "code_prepare", f"repo={row['repo']} step={index + 1}")
        return _public(conn, job_id, user["id"])


@_guarded
def _prepare_failed(
    job_id: int, user: User, request: Request, plan: dict[str, Any], index: int, exc: CodeError,
) -> dict[str, Any]:
    if not _soft(exc):
        raise _http(exc) from exc
    LOG.info("code step needs the user: %s", str(exc)[:200])
    with connect(_db(request)) as conn:
        row = _load(conn, job_id, user["id"])
        _store(conn, row, "needs_you", plan, index, str(exc))
        return _public(conn, job_id, user["id"])


@_guarded
def _apply(job_id: int, body: ApplyIn, user: User, request: Request) -> dict[str, Any]:
    with connect(_db(request)) as conn:
        row = _load(conn, job_id, user["id"])
        if row["status"] != "ready":
            raise HTTPException(status_code=400, detail="this step is not waiting to run")
        plan, steps, index = _steps(row)
        step = dict(_current(steps, index))
        allowed = tools.exec_allowed(conn, user["id"])
        _root, repo, _remote = _root_repo(conn, str(row["repo"]))
    try:
        done = apply_prepared(repo, step, confirm=body.confirm, exec_on=allowed)
    except CodeError as exc:
        _audit_block(request, user["id"], row["repo"], exc)
        raise _http(exc) from exc
    plan["steps"][index] = done
    if done.get("status") == "failed":
        status, error, new_index = "failed", str(done.get("error") or "the step failed"), index
    else:
        new_index, status = _advance(plan["steps"], index)
        error = ""
    with connect(_db(request)) as conn:
        row = _load(conn, job_id, user["id"])
        _store(conn, row, status, plan, new_index, error)
        audit(conn, user["id"], "code_apply", f"repo={row['repo']} step={index + 1} status={done.get('status')}")
        return _public(conn, job_id, user["id"])


def _audit_block(request: Request, user_id: int, repo: str, exc: CodeError) -> None:
    with connect(_db(request)) as conn:
        audit(conn, user_id, "code_apply_blocked", f"repo={repo} {exc.status}")


@_guarded
def _skip(job_id: int, user: User, request: Request) -> dict[str, Any]:
    with connect(_db(request)) as conn:
        row = _load(conn, job_id, user["id"])
        if row["status"] not in ("ready", "failed"):
            raise HTTPException(status_code=400, detail="there is no step to skip")
        plan, steps, index = _steps(row)
        step = _current(steps, index)
        if step.get("status") not in ("pending", "proposed", "failed"):
            raise HTTPException(status_code=400, detail="this step is already done")
        step["status"] = "skipped"
        new_index, status = _advance(steps, index)
        _store(conn, row, status, plan, new_index, "")
        audit(conn, user["id"], "code_skip", f"repo={row['repo']} step={index + 1}")
        return _public(conn, job_id, user["id"])


@_guarded
def _fix(job_id: int, user: User, request: Request) -> dict[str, Any]:
    with connect(_db(request)) as conn:
        row = _load(conn, job_id, user["id"])
        if row["status"] != "failed":
            raise HTTPException(status_code=400, detail="a step has to fail before asking for a fix")
        plan, steps, index = _steps(row)
        if fix_count([step for step in steps if isinstance(step, dict)]) >= 3:
            raise HTTPException(status_code=400, detail="this has already been fixed 3 times")
        step = dict(_current(steps, index))
        _root, repo, _remote = _root_repo(conn, str(row["repo"]))
        planner = str(row["planner_model"])
        request_text = str(row["request"])
        error = str(row["error"] or step.get("error") or "")
    try:
        fixed = make_fix(_complete(request.app.state.settings), planner, repo, request_text, step, error)
    except CodeError as exc:
        if not _soft(exc):
            raise _http(exc) from exc
        return _prepare_failed(job_id, user, request, plan, index, exc)
    fixed["n"] = len(steps) + 1
    plan["steps"] = [*steps, fixed]
    with connect(_db(request)) as conn:
        row = _load(conn, job_id, user["id"])
        _store(conn, row, "awaiting_fix", plan, len(plan["steps"]) - 1, "")
        audit(conn, user["id"], "code_fix", f"repo={row['repo']}")
        return _public(conn, job_id, user["id"])


@_guarded
def _commit(job_id: int, body: CommitIn, user: User, request: Request) -> dict[str, Any]:
    with connect(_db(request)) as conn:
        row = _load(conn, job_id, user["id"])
        if row["status"] != "done":
            raise HTTPException(status_code=400, detail="finish the steps first")
        if not tools.exec_allowed(conn, user["id"]):
            raise HTTPException(status_code=403, detail="Command running is turned off.")
        plan, _steps_now, index = _steps(row)
        _root, repo, remote = _root_repo(conn, str(row["repo"]))
        summary = str(plan.get("summary") or row["summary"] or "")
        try:
            identity = accounts.commit_identity(conn, user["id"])
        except ValueError as exc:
            raise CodeError(str(exc)) from exc
    try:
        message = clean_message(body.message, summary)
        note = commit_and_push(repo, remote, str(row["branch"]), message, identity)
    except CodeError as exc:
        return _commit_failed(job_id, user, request, plan, index, exc)
    pushed = "" if note.startswith("Saved") else note
    with connect(_db(request)) as conn:
        row = _load(conn, job_id, user["id"])
        _store(conn, row, "committed", plan, index, pushed)
        audit(conn, user["id"], "code_push", f"repo={row['repo']} branch={row['branch']}")
        return _public(conn, job_id, user["id"])


@_guarded
def _commit_failed(
    job_id: int, user: User, request: Request, plan: dict[str, Any], index: int, exc: CodeError,
) -> dict[str, Any]:
    if not str(exc).startswith("saved here"):
        raise _http(exc) from exc
    with connect(_db(request)) as conn:
        row = _load(conn, job_id, user["id"])
        _store(conn, row, "done", plan, index, str(exc))
        audit(conn, user["id"], "code_push", f"repo={row['repo']} failed")
        return _public(conn, job_id, user["id"])
