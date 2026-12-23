"""Sign-up, security questions, recovery, and per-account code choices.

Passwords and security answers are argon2id hashes. Recovery uses one
generic failure message. Sign-up needs a one-time code from an admin (invites.py) unless an admin opens it.
"""

from __future__ import annotations

import re
import sqlite3
from typing import Any

from ember import auth, config
from ember.auth import AuthError, burn_answer, clean_username, hash_answer, hash_password, verify_answer
from ember.db import audit, now

QUESTIONS: tuple[str, ...] = (
    "What was the name of your first pet?",
    "What city were you born in?",
    "What was the model of your first radio?",
    "What is your favorite workshop tool?",
    "What street did you grow up on?",
)
CUSTOM_QUESTION = "custom"
MISMATCH = "That didn't match."
LIMITED = "Too many attempts. Wait 15 minutes."
_EMAIL_RE = re.compile(r"^[a-z0-9._%+-]+@[a-z0-9]([a-z0-9.-]{0,61}[a-z0-9])?$")
_PROFILE = (
    "SELECT id, is_admin, display_name, email, sec_question, setup_done, "
    "see_all_repos, may_see_all, commit_as_user_id FROM users WHERE id = ?"
)


def question_list() -> list[str]:
    return list(QUESTIONS)


def clean_display_name(raw: object) -> str:
    if not isinstance(raw, str):
        raise ValueError("name must be text")
    name = " ".join(raw.split())
    if not name or len(name) > config.MAX_DISPLAY_NAME:
        raise ValueError("name must be 1 to 80 characters")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in name):
        raise ValueError("name has invalid characters")
    return name


def clean_email(raw: object) -> str:
    if not isinstance(raw, str):
        raise ValueError("email must be text")
    mail = raw.strip().lower()
    if len(mail) > config.MAX_EMAIL or _EMAIL_RE.fullmatch(mail) is None:
        raise ValueError("email is not valid")
    return mail


def clean_question(choice: object, custom: object) -> str:
    if not isinstance(choice, str):
        raise ValueError("pick a security question")
    if choice == CUSTOM_QUESTION:
        return _custom_question(custom)
    if choice not in QUESTIONS:
        raise ValueError("pick a security question")
    return choice


def _custom_question(custom: object) -> str:
    if not isinstance(custom, str):
        raise ValueError("write a security question")
    text = " ".join(custom.split())
    if len(text) < 8 or len(text) > config.MAX_QUESTION:
        raise ValueError("the security question must be 8 to 120 characters")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise ValueError("the security question has invalid characters")
    return text


def register_user(
    conn: sqlite3.Connection, username: str, password: str, display_name: str, email: str,
    question: str, custom: str, answer: str,
) -> int:
    """Create a normal account that can run commands and must finish setup."""
    name = clean_username(username)
    shown = clean_display_name(display_name)
    mail = clean_email(email)
    asked = clean_question(question, custom)
    _room_for_user(conn)
    _name_free(conn, name)
    _email_free(conn, mail, 0)
    try:
        cur = conn.execute(
            "INSERT INTO users(username, pw_hash, is_admin, is_active, can_exec, created_at, "
            "display_name, email, sec_question, sec_answer_hash, setup_done, see_all_repos, may_see_all) "
            "VALUES (?, ?, 0, 1, 1, ?, ?, ?, ?, ?, 0, 0, 0)",
            (name, hash_password(password), now(), shown, mail, asked, hash_answer(answer)),
        )
    except sqlite3.IntegrityError as exc:
        raise ValueError("that username or email is already used") from exc
    user_id = int(cur.lastrowid or 0)
    if user_id <= 0:
        raise RuntimeError("user insert failed")
    audit(conn, user_id, "signup", name)
    return user_id


def _room_for_user(conn: sqlite3.Connection) -> None:
    count = int(conn.execute("SELECT COUNT(*) FROM users").fetchone()[0])
    if count >= config.MAX_USERS:
        raise ValueError("user limit reached")


def _name_free(conn: sqlite3.Connection, name: str) -> None:
    if conn.execute("SELECT 1 FROM users WHERE username = ?", (name,)).fetchone():
        raise ValueError("that username is taken. Sign in, or use Forgot password.")


def _email_free(conn: sqlite3.Connection, email: str, user_id: int) -> None:
    row = conn.execute("SELECT id FROM users WHERE email = ? AND id != ?", (email, user_id)).fetchone()
    if row is not None:
        raise ValueError("that email is already used. Sign in, or use Forgot username.")


def gate(ip: str, subject: str) -> None:
    """Count one recovery try against the computer and the username or email."""
    safe_ip = "".join(ch for ch in (ip or "") if ch.isalnum() or ch in ".:")[:64] or "unknown"
    if not auth.RECOVERY.allow(f"ip:{safe_ip}"):
        raise AuthError(LIMITED)
    if not auth.RECOVERY.allow(f"sub:{subject[:80]}"):
        raise AuthError(LIMITED)


def begin_password_reset(conn: sqlite3.Connection, username: object, ip: str) -> str:
    key = _loose_username(username)
    gate(ip, f"user:{key or '-'}")
    row = _password_row(conn, key)
    if row is None:
        audit(conn, None, "recover_pw_fail", key[:32])
        raise AuthError(MISMATCH)
    return str(row["sec_question"])


def finish_password_reset(
    conn: sqlite3.Connection, username: object, answer: object, password: str, ip: str,
) -> None:
    key = _loose_username(username)
    gate(ip, f"user:{key or '-'}")
    row = _password_row(conn, key)
    if row is None:
        burn_answer(answer)
        audit(conn, None, "recover_pw_fail", key[:32])
        raise AuthError(MISMATCH)
    if not verify_answer(str(row["sec_answer_hash"]), answer):
        audit(conn, int(row["id"]), "recover_pw_fail", key[:32])
        raise AuthError(MISMATCH)
    try:
        auth.set_password(conn, int(row["id"]), password)
    except ValueError as exc:
        raise AuthError(str(exc)) from exc
    audit(conn, int(row["id"]), "recover_pw_ok", "")


def _password_row(conn: sqlite3.Connection, key: str) -> sqlite3.Row | None:
    if not key:
        return None
    row: sqlite3.Row | None = conn.execute(
        "SELECT id, sec_question, sec_answer_hash, is_active FROM users WHERE username = ?",
        (key,),
    ).fetchone()
    if row is None or not row["is_active"] or not row["sec_question"] or not row["sec_answer_hash"]:
        return None
    return row


def begin_username_lookup(conn: sqlite3.Connection, email: object, ip: str) -> str:
    key = _loose_email(email)
    gate(ip, f"email:{key or '-'}")
    row = _email_row(conn, key)
    if row is None:
        audit(conn, None, "recover_user_fail", "")
        raise AuthError(MISMATCH)
    return str(row["sec_question"])


def finish_username_lookup(conn: sqlite3.Connection, email: object, answer: object, ip: str) -> str:
    key = _loose_email(email)
    gate(ip, f"email:{key or '-'}")
    row = _email_row(conn, key)
    if row is None:
        burn_answer(answer)
        audit(conn, None, "recover_user_fail", "")
        raise AuthError(MISMATCH)
    if not verify_answer(str(row["sec_answer_hash"]), answer):
        audit(conn, int(row["id"]), "recover_user_fail", "")
        raise AuthError(MISMATCH)
    audit(conn, int(row["id"]), "recover_user_ok", str(row["username"]))
    return str(row["username"])


def _email_row(conn: sqlite3.Connection, key: str) -> sqlite3.Row | None:
    if not key or _EMAIL_RE.fullmatch(key) is None:
        return None
    row: sqlite3.Row | None = conn.execute(
        "SELECT id, username, sec_question, sec_answer_hash, is_active FROM users WHERE email = ?",
        (key,),
    ).fetchone()
    if row is None or not row["is_active"] or not row["sec_question"] or not row["sec_answer_hash"]:
        return None
    return row


def _loose_username(raw: object) -> str:
    if not isinstance(raw, str):
        return ""
    return raw.strip().lower()[: config.MAX_USERNAME]


def _loose_email(raw: object) -> str:
    if not isinstance(raw, str):
        return ""
    return raw.strip().lower()[: config.MAX_EMAIL]


def public_me(conn: sqlite3.Connection, user_id: int) -> dict[str, Any]:
    row = conn.execute("SELECT display_name, email, setup_done FROM users WHERE id = ?", (user_id,)).fetchone()
    if row is None:
        return {"display_name": "", "email": "", "needs_setup": False}
    return {
        "display_name": str(row["display_name"]),
        "email": str(row["email"]),
        "needs_setup": not bool(row["setup_done"]),
    }


def account_view(conn: sqlite3.Connection, user_id: int, repos: list[dict[str, str]]) -> dict[str, Any]:
    row = _profile_row(conn, user_id)
    chosen = _chosen(conn, user_id)
    see_all = bool(row["see_all_repos"])
    return {
        "display_name": str(row["display_name"]),
        "email": str(row["email"]),
        "question": str(row["sec_question"]),
        "commit_as_id": int(row["commit_as_user_id"]) if row["commit_as_user_id"] else None,
        "see_all_repos": see_all,
        "needs_setup": not bool(row["setup_done"]),
        "can_see_all": bool(row["is_admin"] or row["may_see_all"]),
        "identities": _identities(conn, user_id),
        "repos": _mark_repos(repos, chosen, see_all),
    }


def _mark_repos(repos: list[dict[str, str]], chosen: set[str], see_all: bool) -> list[dict[str, Any]]:
    marked: list[dict[str, Any]] = []
    for item in repos[:40]:
        marked.append({
            "name": item["name"],
            "branch": item.get("branch") or "",
            "remote": item.get("remote") or "",
            "chosen": see_all or item["name"] in chosen,
        })
    return marked


def _identities(conn: sqlite3.Connection, user_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT id, display_name, email FROM users "
        "WHERE id != ? AND is_active = 1 AND display_name != '' AND email != '' "
        "ORDER BY username LIMIT ?",
        (user_id, config.MAX_USERS),
    ).fetchall()
    return [{"id": int(row["id"]), "label": f"{row['display_name']} ({row['email']})"[:160]} for row in rows]


def _profile_row(conn: sqlite3.Connection, user_id: int) -> sqlite3.Row:
    row: sqlite3.Row | None = conn.execute(_PROFILE, (user_id,)).fetchone()
    if row is None:
        raise ValueError("no such account")
    return row


def _chosen(conn: sqlite3.Connection, user_id: int) -> set[str]:
    rows = conn.execute(
        "SELECT repo FROM user_repos WHERE user_id = ? ORDER BY repo LIMIT 40",
        (user_id,),
    ).fetchall()
    return {str(item["repo"]) for item in rows}


def save_account(
    conn: sqlite3.Connection, user_id: int, display_name: str, email: str, commit_as_id: int | None,
    repo_names: list[str], see_all: bool, known: set[str], question: str, custom: str, answer: str,
) -> None:
    shown = clean_display_name(display_name)
    mail = clean_email(email)
    row = _profile_row(conn, user_id)
    _email_free(conn, mail, user_id)
    keep_all = _resolve_see_all(row, see_all)
    chosen = _clean_repos(repo_names, known, keep_all)
    target = _commit_target(conn, user_id, commit_as_id)
    _write_profile(conn, user_id, shown, mail, target, keep_all)
    _replace_repos(conn, user_id, chosen)
    _maybe_question(conn, user_id, question, custom, answer)
    audit(conn, user_id, "account_saved", "")


def _resolve_see_all(row: sqlite3.Row, requested: bool) -> bool:
    if not requested:
        return False
    return bool(row["is_admin"] or row["may_see_all"])


def _clean_repos(names: list[str], known: set[str], see_all: bool) -> list[str]:
    if len(names) > 40:
        raise ValueError("pick at most 40 projects")
    chosen: list[str] = []
    for name in names:
        if not isinstance(name, str) or len(name) > 80 or name not in known:
            raise ValueError("pick projects from the list")
        if name not in chosen:
            chosen.append(name)
    if not see_all and known and not chosen:
        raise ValueError("pick at least one project")
    return chosen


def _commit_target(conn: sqlite3.Connection, user_id: int, other_id: int | None) -> int | None:
    if other_id is None or other_id <= 0 or other_id == user_id:
        return None
    row = conn.execute(
        "SELECT display_name, email, is_active FROM users WHERE id = ?",
        (other_id,),
    ).fetchone()
    if row is None or not row["is_active"]:
        raise ValueError("that account cannot be used for commits yet")
    if not str(row["display_name"]).strip() or not str(row["email"]).strip():
        raise ValueError("that account cannot be used for commits yet")
    return other_id


def _write_profile(
    conn: sqlite3.Connection, user_id: int, name: str, email: str, target: int | None, see_all: bool,
) -> None:
    try:
        conn.execute(
            "UPDATE users SET display_name = ?, email = ?, commit_as_user_id = ?, "
            "see_all_repos = ?, setup_done = 1 WHERE id = ?",
            (name, email, target, int(see_all), user_id),
        )
    except sqlite3.IntegrityError as exc:
        raise ValueError("that email is already used. Sign in, or use Forgot username.") from exc


def _replace_repos(conn: sqlite3.Connection, user_id: int, names: list[str]) -> None:
    conn.execute("DELETE FROM user_repos WHERE user_id = ?", (user_id,))
    for name in names[:40]:
        conn.execute("INSERT INTO user_repos(user_id, repo) VALUES (?, ?)", (user_id, name))


def _maybe_question(conn: sqlite3.Connection, user_id: int, question: str, custom: str, answer: str) -> None:
    picked = question.strip() if isinstance(question, str) else ""
    typed = answer if isinstance(answer, str) else ""
    if not picked and not typed.strip():
        return
    if not picked:
        raise ValueError("pick a question to go with the new answer")
    conn.execute(
        "UPDATE users SET sec_question = ?, sec_answer_hash = ? WHERE id = ?",
        (clean_question(question, custom), hash_answer(typed), user_id),
    )


def allowed_names(conn: sqlite3.Connection, user_id: int) -> set[str] | None:
    """None means every project. A set is the account's chosen names."""
    row = conn.execute("SELECT see_all_repos FROM users WHERE id = ?", (user_id,)).fetchone()
    if row is None:
        return set()
    if row["see_all_repos"]:
        return None
    return _chosen(conn, user_id)


def repo_visible(conn: sqlite3.Connection, user_id: int, name: str) -> bool:
    allowed = allowed_names(conn, user_id)
    if allowed is None:
        return True
    return name in allowed


def commit_identity(conn: sqlite3.Connection, user_id: int) -> tuple[str, str]:
    row = _profile_row(conn, user_id)
    name, email = str(row["display_name"]).strip(), str(row["email"]).strip()
    other_id = row["commit_as_user_id"]
    if other_id:
        name, email = _other_identity(conn, int(other_id))
    if not name or not email:
        raise ValueError("Set a name and email under Account before saving.")
    return name, email


def _other_identity(conn: sqlite3.Connection, other_id: int) -> tuple[str, str]:
    other = conn.execute(
        "SELECT display_name, email, is_active FROM users WHERE id = ?",
        (other_id,),
    ).fetchone()
    if other is None or not other["is_active"]:
        raise ValueError("The account you commit as is not available. Pick another under Account.")
    return str(other["display_name"]).strip(), str(other["email"]).strip()


def identity_label(conn: sqlite3.Connection, user_id: int) -> str:
    try:
        name, email = commit_identity(conn, user_id)
    except ValueError:
        return ""
    return f"{name} ({email})"[:160]
