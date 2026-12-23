"""Health page, backups, invite codes, and signing out other devices."""

from __future__ import annotations

import http.client
import shutil
import time
from typing import Any
from urllib.parse import urlparse

from fastapi import APIRouter, FastAPI, HTTPException, Request
from pydantic import BaseModel

from ember import __version__, auth, backups, invites, ollama
from ember.config import Settings
from ember.db import audit, connect, get_setting, set_setting
from ember.deps import COOKIE, Admin, User, _db

UPKEEP = APIRouter()
STARTED = time.monotonic()
PROBE_SEC = 3


class SignupModeIn(BaseModel):
    invite: bool


@UPKEEP.get("/api/signup/info")
def signup_info(request: Request) -> dict[str, bool]:
    with connect(_db(request)) as conn:
        return {"invite": invites.required(conn)}


@UPKEEP.get("/api/admin/invites")
def list_invites(admin: Admin, request: Request) -> dict[str, Any]:
    with connect(_db(request)) as conn:
        return {"invite": invites.required(conn), "waiting": invites.waiting(conn), "days": invites.DAYS}


@UPKEEP.post("/api/admin/invites")
def add_invite(admin: Admin, request: Request) -> dict[str, Any]:
    try:
        with connect(_db(request)) as conn:
            return {"code": invites.create(conn, admin["id"]), "days": invites.DAYS}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@UPKEEP.delete("/api/admin/invites/{invite_id}")
def cancel_invite(invite_id: int, admin: Admin, request: Request) -> dict[str, bool]:
    with connect(_db(request)) as conn:
        if not invites.cancel(conn, admin["id"], invite_id):
            raise HTTPException(status_code=404, detail="no such unused code")
    return {"ok": True}


@UPKEEP.put("/api/admin/signup")
def signup_mode(body: SignupModeIn, admin: Admin, request: Request) -> dict[str, bool]:
    with connect(_db(request)) as conn:
        invites.set_required(conn, admin["id"], body.invite)
    return {"ok": True}


@UPKEEP.get("/api/admin/health")
def health(admin: Admin, request: Request) -> dict[str, Any]:
    settings: Settings = request.app.state.settings
    disk = shutil.disk_usage(settings.data_dir)
    with connect(settings.db_path) as conn:
        error = get_setting(conn, "backup_error", "")
    return {
        "version": __version__, "up_seconds": int(time.monotonic() - STARTED),
        "ollama": ollama.loaded_models(settings.ollama_url) is not None, "library": _answers(settings.qdrant_url),
        "disk_free": disk.free, "disk_total": disk.total, "db_size": settings.db_path.stat().st_size,
        "backups": backups.listing(settings.data_dir), "backup_error": error, "keep": backups.KEEP,
    }


def _answers(origin: str) -> bool:
    """Whether a loopback service replies at all. The address was checked when settings were loaded."""
    parts = urlparse(origin)
    conn = http.client.HTTPConnection(parts.hostname or "127.0.0.1", parts.port or 80, timeout=PROBE_SEC)
    try:
        conn.request("GET", "/")
        return conn.getresponse().status < 500
    except (OSError, http.client.HTTPException):
        return False
    finally:
        conn.close()


@UPKEEP.post("/api/admin/backup")
def backup_now(admin: Admin, request: Request) -> dict[str, Any]:
    settings: Settings = request.app.state.settings
    try:
        made = backups.make(settings)
    except backups.BackupError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    with connect(settings.db_path) as conn:
        set_setting(conn, "backup_error", "")
        audit(conn, admin["id"], "backup_made", made.name)
    return {"name": made.name, "size": made.stat().st_size}


@UPKEEP.get("/api/me/sessions")
def my_sessions(user: User, request: Request) -> dict[str, int]:
    with connect(_db(request)) as conn:
        return {"others": auth.other_sessions(conn, user["id"], request.cookies.get(COOKIE))}


@UPKEEP.post("/api/me/sessions/end-others")
def end_others(user: User, request: Request) -> dict[str, int]:
    with connect(_db(request)) as conn:
        ended = auth.end_other_sessions(conn, user["id"], request.cookies.get(COOKIE))
        audit(conn, user["id"], "other_sessions_ended", str(ended))
    return {"ended": ended}


def register_upkeep_routes(app: FastAPI) -> None:
    app.include_router(UPKEEP)
