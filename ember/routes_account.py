"""Sign-up (with an invite code unless an admin opened it), recovery, and account settings."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from typing import Any, cast

from fastapi import FastAPI, HTTPException, Request, Response
from pydantic import BaseModel, Field

from ember import accounts, auth, config, invites
from ember.accounts import LIMITED
from ember.auth import AuthError, clean_username
from ember.codework import CodeError, check_repos_root, list_repos
from ember.config import Settings
from ember.db import audit, connect
from ember.deps import User, _db, set_session_cookie
from ember.routes_code import _config


class SignupIn(BaseModel):
    username: str = Field(min_length=1, max_length=config.MAX_USERNAME)
    password: str = Field(min_length=config.MIN_PASSWORD, max_length=config.MAX_PASSWORD)
    display_name: str = Field(min_length=1, max_length=config.MAX_DISPLAY_NAME)
    email: str = Field(min_length=3, max_length=config.MAX_EMAIL)
    question: str = Field(min_length=1, max_length=config.MAX_QUESTION)
    custom_question: str = Field(default="", max_length=config.MAX_QUESTION)
    answer: str = Field(min_length=1, max_length=config.MAX_ANSWER)
    invite: str = Field(default="", max_length=40)


class PasswordStartIn(BaseModel):
    username: str = Field(min_length=1, max_length=config.MAX_USERNAME)


class PasswordFinishIn(BaseModel):
    username: str = Field(min_length=1, max_length=config.MAX_USERNAME)
    answer: str = Field(min_length=1, max_length=config.MAX_ANSWER)
    password: str = Field(min_length=config.MIN_PASSWORD, max_length=config.MAX_PASSWORD)


class UsernameStartIn(BaseModel):
    email: str = Field(min_length=3, max_length=config.MAX_EMAIL)


class UsernameFinishIn(BaseModel):
    email: str = Field(min_length=3, max_length=config.MAX_EMAIL)
    answer: str = Field(min_length=1, max_length=config.MAX_ANSWER)


class AccountIn(BaseModel):
    display_name: str = Field(min_length=1, max_length=config.MAX_DISPLAY_NAME)
    email: str = Field(min_length=3, max_length=config.MAX_EMAIL)
    commit_as_id: int | None = None
    repos: list[str] = Field(default_factory=list, max_length=40)
    see_all_repos: bool = False
    question: str = Field(default="", max_length=config.MAX_QUESTION)
    custom_question: str = Field(default="", max_length=config.MAX_QUESTION)
    answer: str = Field(default="", max_length=config.MAX_ANSWER)


def register_account_routes(app: FastAPI) -> None:
    @app.get("/api/account/questions")
    def questions() -> dict[str, list[str]]:
        return {"questions": accounts.question_list()}

    @app.post("/api/signup")
    def signup(body: SignupIn, request: Request, response: Response) -> dict[str, Any]:
        return _signup(body, request, response)

    @app.post("/api/recover/password/start")
    def password_start(body: PasswordStartIn, request: Request) -> dict[str, str]:
        question = _call(request, lambda conn: accounts.begin_password_reset(conn, body.username, _ip(request)))
        return {"question": question}

    @app.post("/api/recover/password")
    def password_finish(body: PasswordFinishIn, request: Request) -> dict[str, bool]:
        _call(
            request,
            lambda conn: accounts.finish_password_reset(conn, body.username, body.answer, body.password, _ip(request)),
        )
        return {"ok": True}

    @app.post("/api/recover/username/start")
    def username_start(body: UsernameStartIn, request: Request) -> dict[str, str]:
        question = _call(request, lambda conn: accounts.begin_username_lookup(conn, body.email, _ip(request)))
        return {"question": question}

    @app.post("/api/recover/username")
    def username_finish(body: UsernameFinishIn, request: Request) -> dict[str, str]:
        found = _call(
            request,
            lambda conn: accounts.finish_username_lookup(conn, body.email, body.answer, _ip(request)),
        )
        return {"username": found}

    @app.get("/api/account")
    def get_account(user: User, request: Request) -> dict[str, Any]:
        return _account_get(user, request)

    @app.put("/api/account")
    def put_account(body: AccountIn, user: User, request: Request) -> dict[str, Any]:
        return _account_put(body, user, request)


def _ip(request: Request) -> str:
    if request.client is None:
        return "unknown"
    return request.client.host or "unknown"


def _call[T](request: Request, fn: Callable[[sqlite3.Connection], T]) -> T:
    auth_err: AuthError | None = None
    val_err: ValueError | None = None
    result: T | None = None
    ok = False
    with connect(_db(request)) as conn:
        try:
            result = fn(conn)
            ok = True
        except AuthError as exc:
            auth_err = exc
        except ValueError as exc:
            val_err = exc
    if auth_err is not None:
        status = 429 if str(auth_err) == LIMITED else 400
        raise HTTPException(status_code=status, detail=str(auth_err)) from auth_err
    if val_err is not None:
        raise HTTPException(status_code=400, detail=str(val_err)[:200]) from val_err
    if not ok:
        raise HTTPException(status_code=500, detail="request failed")
    return cast(T, result)


def _signup(body: SignupIn, request: Request, response: Response) -> dict[str, Any]:
    settings: Settings = request.app.state.settings
    gated = _invite_gate(body, request)
    try:
        with connect(_db(request)) as conn:
            user_id = accounts.register_user(
                conn, body.username, body.password, body.display_name, body.email,
                body.question, body.custom_question, body.answer,
            )
            if gated:
                invites.spend(conn, body.invite, user_id)
            token = auth.new_session(conn, user_id)
            username = clean_username(body.username)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)[:200]) from exc
    set_session_cookie(response, token, settings.secure_cookies)
    return {"username": username, "is_admin": False}


def _invite_gate(body: SignupIn, request: Request) -> bool:
    """Check the code before anything else, so a stranger learns nothing about names already taken."""
    with connect(_db(request)) as conn:
        if not invites.required(conn):
            return False
        good = invites.valid(conn, body.invite)
        if not good:
            audit(conn, None, "signup_refused", _ip(request))
    if good:
        return True
    if not invites.TRIES.allow(_ip(request)):
        raise HTTPException(status_code=429, detail=invites.SLOW_DOWN)
    raise HTTPException(status_code=403, detail=invites.WRONG)


def _known(cfg: dict[str, str]) -> tuple[list[dict[str, str]], str]:
    if not cfg["repos_root"]:
        return [], ""
    try:
        return list_repos(check_repos_root(cfg["repos_root"]), cfg["git_remote"]), ""
    except CodeError as exc:
        return [], str(exc)


def _account_get(user: User, request: Request) -> dict[str, Any]:
    with connect(_db(request)) as conn:
        cfg = _config(conn)
    repos, problem = _known(cfg)
    with connect(_db(request)) as conn:
        view = accounts.account_view(conn, user["id"], repos)
    view["root_error"] = problem
    return view


def _account_put(body: AccountIn, user: User, request: Request) -> dict[str, Any]:
    with connect(_db(request)) as conn:
        cfg = _config(conn)
    repos, problem = _known(cfg)
    known = {item["name"] for item in repos}
    try:
        with connect(_db(request)) as conn:
            accounts.save_account(
                conn, user["id"], body.display_name, body.email, body.commit_as_id, list(body.repos),
                body.see_all_repos, known, body.question, body.custom_question, body.answer,
            )
            view = accounts.account_view(conn, user["id"], repos)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)[:200]) from exc
    view["root_error"] = problem
    return view
