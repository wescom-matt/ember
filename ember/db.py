"""SQLite storage. Every query uses bound parameters (CERT / CWE-89)."""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

SCHEMA_VERSION = 13

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    pw_hash TEXT NOT NULL,
    is_admin INTEGER NOT NULL DEFAULT 0,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
CREATE TABLE IF NOT EXISTS conversations (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    model TEXT NOT NULL,
    kb TEXT NOT NULL DEFAULT 'none',
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_conv_user ON conversations(user_id, updated_at DESC);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY,
    conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content TEXT NOT NULL,
    thinking TEXT NOT NULL DEFAULT '',
    sources TEXT NOT NULL DEFAULT '[]',
    model TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_msg_conv ON messages(conversation_id, id);
CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY,
    at INTEGER NOT NULL,
    user_id INTEGER,
    event TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT ''
);
"""

MAX_AUDIT_ROWS = 20_000
MAX_ACTION_ROWS = 20_000

# Phase 2: command targets, credentials, actions, settings.
SCHEMA_V2 = """
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS credentials (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    kind TEXT NOT NULL CHECK (kind IN ('key', 'password')),
    public_key TEXT NOT NULL DEFAULT '',
    secret_enc TEXT NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS targets (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    kind TEXT NOT NULL CHECK (kind IN ('local', 'ssh', 'printer')),
    host TEXT NOT NULL DEFAULT '',
    port INTEGER NOT NULL DEFAULT 22,
    username TEXT NOT NULL DEFAULT '',
    os TEXT NOT NULL DEFAULT 'linux' CHECK (os IN ('linux', 'windows')),
    credential_id INTEGER REFERENCES credentials(id) ON DELETE SET NULL,
    host_fingerprint TEXT NOT NULL DEFAULT '',
    enabled INTEGER NOT NULL DEFAULT 1,
    roles TEXT NOT NULL DEFAULT 'general',
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS actions (
    id INTEGER PRIMARY KEY,
    conversation_id INTEGER REFERENCES conversations(id) ON DELETE SET NULL,
    after_message_id INTEGER NOT NULL DEFAULT 0,
    user_id INTEGER NOT NULL,
    target_id INTEGER,
    target_name TEXT NOT NULL,
    command TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    risk TEXT NOT NULL,
    risk_reasons TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL CHECK (status IN ('pending', 'ran', 'cancelled', 'blocked', 'expired', 'failed')),
    mode TEXT NOT NULL DEFAULT 'auto' CHECK (mode IN ('auto', 'confirmed', 'none')),
    exit_code INTEGER,
    output TEXT NOT NULL DEFAULT '',
    context TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL,
    finished_at INTEGER
);
CREATE INDEX IF NOT EXISTS idx_actions_conv ON actions(conversation_id, id);
"""

# Phase 4: radios and their stored images (files live under data_dir/radios/<id>/).
SCHEMA_V3 = """
CREATE TABLE IF NOT EXISTS radios (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    model_key TEXT NOT NULL,
    port TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS radio_images (
    id INTEGER PRIMARY KEY,
    radio_id INTEGER NOT NULL REFERENCES radios(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (kind IN ('backup', 'edited', 'uploaded', 'snapshot')),
    file_name TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    size INTEGER NOT NULL,
    parent_id INTEGER,
    note TEXT NOT NULL DEFAULT '',
    user_id INTEGER,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_radio_images ON radio_images(radio_id, id);
"""

# Code tab: one planning job per request. The plan itself lives in plan_json.
SCHEMA_V4 = """
CREATE TABLE IF NOT EXISTS code_jobs (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    repo TEXT NOT NULL,
    branch TEXT NOT NULL DEFAULT '',
    request TEXT NOT NULL,
    planner_model TEXT NOT NULL,
    worker_model TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN (
        'awaiting_approval', 'rejected', 'ready', 'needs_you', 'failed',
        'awaiting_fix', 'done', 'committed'
    )),
    summary TEXT NOT NULL DEFAULT '',
    plan_json TEXT NOT NULL DEFAULT '{}',
    step_index INTEGER NOT NULL DEFAULT 0,
    error TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_code_jobs_user ON code_jobs(user_id, id DESC);
"""

# Accounts: which repos a person picked, and one email per account when set.
SCHEMA_V5 = """
CREATE TABLE IF NOT EXISTS user_repos (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    repo TEXT NOT NULL,
    PRIMARY KEY (user_id, repo)
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_users_email_unique ON users(email) WHERE email != '';
"""

# Chat image attachments. Files live under data_dir/chat-images/<message_id>/.
SCHEMA_V9 = """
CREATE TABLE IF NOT EXISTS message_images (
    id INTEGER PRIMARY KEY,
    message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    mime TEXT NOT NULL CHECK (mime IN ('image/jpeg', 'image/png', 'image/webp')),
    size INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    file_name TEXT NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_msg_images ON message_images(message_id, id);
"""

# Per-conversation task scratchpad. Compact JSON lists; never rewritten in place.
SCHEMA_V8 = """
CREATE TABLE IF NOT EXISTS task_state (
    conversation_id INTEGER PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE,
    goal TEXT NOT NULL DEFAULT '',
    constraints TEXT NOT NULL DEFAULT '',
    plan TEXT NOT NULL DEFAULT '[]',
    open_question TEXT NOT NULL DEFAULT '',
    decisions TEXT NOT NULL DEFAULT '[]',
    done_items TEXT NOT NULL DEFAULT '[]',
    updated_at INTEGER NOT NULL DEFAULT 0
);
"""

# Per-user durable notes. Passwords and keys are rejected before insert.
SCHEMA_V7 = """
CREATE TABLE IF NOT EXISTS user_memory (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_memory_user ON user_memory(user_id, id);
"""

# Investigate: toggles live on the chat. The SSH private key is encrypted.
# Passwords typed in a chat are NOT stored in any of these tables.
SCHEMA_V6 = """
CREATE TABLE IF NOT EXISTS user_ssh_keys (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    public_key TEXT NOT NULL,
    secret_enc TEXT NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS ssh_known (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    host TEXT NOT NULL,
    port INTEGER NOT NULL,
    fingerprint TEXT NOT NULL,
    PRIMARY KEY (user_id, host, port)
);
"""

# Household records, what links them, and every change made to them.
SCHEMA_V10 = """
CREATE TABLE IF NOT EXISTS records (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,
    name TEXT NOT NULL,
    aliases TEXT NOT NULL DEFAULT '',
    qty TEXT NOT NULL DEFAULT '',
    location TEXT NOT NULL DEFAULT '',
    details TEXT NOT NULL DEFAULT '',
    shared INTEGER NOT NULL DEFAULT 1,
    deleted INTEGER NOT NULL DEFAULT 0,
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    updated_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS record_links (
    a_id INTEGER NOT NULL REFERENCES records(id) ON DELETE CASCADE,
    b_id INTEGER NOT NULL REFERENCES records(id) ON DELETE CASCADE,
    PRIMARY KEY (a_id, b_id)
);
CREATE TABLE IF NOT EXISTS record_log (
    id INTEGER PRIMARY KEY,
    record_id INTEGER NOT NULL REFERENCES records(id) ON DELETE CASCADE,
    user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    action TEXT NOT NULL,
    before TEXT NOT NULL DEFAULT '',
    at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_record_log ON record_log(record_id, id);
"""

# Record changes suggested by a chat message, each waiting for the user's yes or no.
SCHEMA_V11 = """
CREATE TABLE IF NOT EXISTS record_offers (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    payload TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    saved_as TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_record_offers ON record_offers(conversation_id, message_id);
"""

# One-time sign-up codes. Only a hash of each code is kept.
SCHEMA_V12 = """
CREATE TABLE IF NOT EXISTS invites (
    id INTEGER PRIMARY KEY,
    code_hash TEXT NOT NULL UNIQUE,
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL,
    used_at INTEGER NOT NULL DEFAULT 0,
    used_by INTEGER REFERENCES users(id) ON DELETE SET NULL
);
"""

# Oracle mode: one question each, from the first draft to the answer.
SCHEMA_V13 = """
CREATE TABLE IF NOT EXISTS oracle_jobs (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    conversation_id INTEGER REFERENCES conversations(id) ON DELETE SET NULL,
    status TEXT NOT NULL CHECK (status IN ('draft', 'working', 'done', 'stopped', 'failed')),
    question TEXT NOT NULL,
    answers TEXT NOT NULL DEFAULT '[]',
    hits TEXT NOT NULL DEFAULT '[]',
    off TEXT NOT NULL DEFAULT '[]',
    built TEXT NOT NULL DEFAULT '',
    prompt TEXT NOT NULL DEFAULT '',
    think INTEGER NOT NULL DEFAULT 1,
    raw INTEGER NOT NULL DEFAULT 0,
    note TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL,
    ended_at INTEGER NOT NULL DEFAULT 0,
    seen INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_oracle_user ON oracle_jobs(user_id, id DESC);
"""

TARGETS_V3_REBUILD = """
CREATE TABLE targets_v3 (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    kind TEXT NOT NULL CHECK (kind IN ('local', 'ssh', 'printer')),
    host TEXT NOT NULL DEFAULT '',
    port INTEGER NOT NULL DEFAULT 22,
    username TEXT NOT NULL DEFAULT '',
    os TEXT NOT NULL DEFAULT 'linux' CHECK (os IN ('linux', 'windows')),
    credential_id INTEGER REFERENCES credentials(id) ON DELETE SET NULL,
    host_fingerprint TEXT NOT NULL DEFAULT '',
    enabled INTEGER NOT NULL DEFAULT 1,
    roles TEXT NOT NULL DEFAULT 'general',
    created_at INTEGER NOT NULL
);
INSERT INTO targets_v3(id, name, kind, host, port, username, os, credential_id, host_fingerprint, enabled, created_at)
    SELECT id, name, kind, host, port, username, os, credential_id, host_fingerprint, enabled, created_at FROM targets;
DROP TABLE targets;
ALTER TABLE targets_v3 RENAME TO targets;
"""


def now() -> int:
    return int(time.time())


@contextmanager
def connect(path: Path) -> Iterator[sqlite3.Connection]:
    """Open a short-lived connection; commit on success, roll back on error."""
    conn = sqlite3.connect(str(path), timeout=10, isolation_level=None)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 10000")
        conn.execute("BEGIN")
        try:
            yield conn
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        conn.execute("COMMIT")
    finally:
        conn.close()


def init_db(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)
        conn.executescript(SCHEMA_V2)
        _migrate_targets_v3(conn)
        conn.executescript(SCHEMA_V3)
        conn.executescript(SCHEMA_V4)
        for table, column, decl in ADDED_COLUMNS:
            _add_column(conn, table, column, decl)
        conn.executescript(SCHEMA_V5)
        conn.executescript(SCHEMA_V6)
        conn.executescript(SCHEMA_V7)
        conn.executescript(SCHEMA_V8)
        conn.executescript(SCHEMA_V9)
        conn.executescript(SCHEMA_V10)
        conn.executescript(SCHEMA_V11)
        conn.executescript(SCHEMA_V12)
        conn.executescript(SCHEMA_V13)
        conn.execute(
            "INSERT OR IGNORE INTO meta(key, value) VALUES ('schema_version', ?)",
            (str(SCHEMA_VERSION),),
        )
        conn.execute("UPDATE meta SET value = ? WHERE key = 'schema_version'", (str(SCHEMA_VERSION),))
        conn.commit()
    finally:
        conn.close()
    path.chmod(0o600)


# Columns added after a table's first version: table, column, declaration.
ADDED_COLUMNS = (
    ("users", "can_exec", "INTEGER NOT NULL DEFAULT 0"),
    ("conversations", "exec_on", "INTEGER NOT NULL DEFAULT 0"),
    ("conversations", "ctx", "INTEGER NOT NULL DEFAULT 0"),
    ("conversations", "target_id", "INTEGER"),
    ("conversations", "radio_target_id", "INTEGER"),
    ("conversations", "build_target_id", "INTEGER"),
    ("conversations", "printer_target_id", "INTEGER"),
    ("actions", "kind", "TEXT NOT NULL DEFAULT 'command'"),
    ("actions", "payload", "TEXT NOT NULL DEFAULT ''"),
    ("actions", "diff", "TEXT NOT NULL DEFAULT ''"),
    ("conversations", "project", "TEXT NOT NULL DEFAULT ''"),
    ("conversations", "small_steps", "INTEGER NOT NULL DEFAULT 0"),
    ("conversations", "summary", "TEXT NOT NULL DEFAULT ''"),
    ("conversations", "summary_upto", "INTEGER NOT NULL DEFAULT 0"),
    ("users", "display_name", "TEXT NOT NULL DEFAULT ''"),
    ("users", "email", "TEXT NOT NULL DEFAULT ''"),
    ("users", "sec_question", "TEXT NOT NULL DEFAULT ''"),
    ("users", "sec_answer_hash", "TEXT NOT NULL DEFAULT ''"),
    ("users", "setup_done", "INTEGER NOT NULL DEFAULT 1"),
    ("users", "see_all_repos", "INTEGER NOT NULL DEFAULT 1"),
    ("users", "may_see_all", "INTEGER NOT NULL DEFAULT 1"),
    ("users", "commit_as_user_id", "INTEGER"),
    ("conversations", "invest_on", "INTEGER NOT NULL DEFAULT 0"),
    ("conversations", "invest_write", "INTEGER NOT NULL DEFAULT 0"),
    ("conversations", "invest_auto", "TEXT NOT NULL DEFAULT ''"),
    ("conversations", "cred_warned", "INTEGER NOT NULL DEFAULT 0"),
    ("conversations", "survival", "INTEGER NOT NULL DEFAULT 0"),
    ("conversations", "host_pin", "TEXT NOT NULL DEFAULT 'auto'"),
    ("actions", "duration_ms", "INTEGER"),
    ("actions", "truncated", "INTEGER NOT NULL DEFAULT 0"),
    ("conversations", "deleted_at", "INTEGER NOT NULL DEFAULT 0"),
    ("conversations", "lane", "TEXT NOT NULL DEFAULT ''"),
    ("conversations", "sos_hidden", "INTEGER NOT NULL DEFAULT 1"),
    ("conversations", "raw", "INTEGER NOT NULL DEFAULT 0"),
    ("messages", "raw", "INTEGER NOT NULL DEFAULT 0"),  # went straight to the model, or came straight back
    ("messages", "lane", "TEXT NOT NULL DEFAULT ''"),  # whose books came first for this question
    ("messages", "guess", "TEXT NOT NULL DEFAULT ''"),  # the same, when Ember worked the lane out itself
)


def _migrate_targets_v3(conn: sqlite3.Connection) -> None:
    """v2 -> v3: allow kind 'printer' and add roles. SQLite can't alter a CHECK, so rebuild the table."""
    cols = {row[1] for row in conn.execute("PRAGMA table_info(targets)")}
    if "roles" in cols:
        return
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.executescript("BEGIN;" + TARGETS_V3_REBUILD + "COMMIT;")


def _add_column(conn: sqlite3.Connection, table: str, column: str, decl: str) -> None:
    """Idempotent migration. Names come from the fixed allowlist above, never from input."""
    if (table, column, decl) not in ADDED_COLUMNS:
        raise ValueError("column not allowed")
    cols = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}  # noqa: S608 # nosec B608
    if column not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")  # nosec B608


def get_setting(conn: sqlite3.Connection, key: str, default: str) -> str:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return str(row["value"]) if row is not None else default


def set_setting(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def audit(conn: sqlite3.Connection, user_id: int | None, event: str, detail: str = "") -> None:
    """Record a security event. Never pass secrets in detail."""
    conn.execute(
        "INSERT INTO audit(at, user_id, event, detail) VALUES (?, ?, ?, ?)",
        (now(), user_id, event[:64], detail[:200]),
    )
    conn.execute(
        "DELETE FROM audit WHERE id <= (SELECT MAX(id) FROM audit) - ?",
        (MAX_AUDIT_ROWS,),
    )
