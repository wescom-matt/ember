"""Nightly copies of Ember's data, each one opened and checked before it counts.

A backup is one private .tar.gz under data_dir/backups: the database, chat pictures, radio
images, notes and projects.json. The key that unlocks saved logins is not in it, on purpose.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import socket
import sqlite3
import tarfile
import tempfile
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from ember import trash
from ember.config import Settings
from ember.db import audit, connect, init_db, set_setting

LOG = logging.getLogger("ember.backups")
NAME = re.compile(r"ember-(\d{8}-\d{6})\.tar\.gz")
STAMP = "%Y%m%d-%H%M%S"
PARTS = ("chat-images", "radios", "notes", "projects.json")
KEEP = 14
NIGHTLY_HOUR = 3
CHECK_EVERY_SEC = 600
RETRY_SEC = 3600
MAX_FILES = 100_000
MAX_BYTES = 20_000_000_000
SPARE_BYTES = 500_000_000  # never fill the disk with backups
FAILURES = (OSError, sqlite3.Error, tarfile.TarError, EOFError, ValueError)
_ONE_AT_A_TIME = threading.Lock()


class BackupError(ValueError):
    """Why a backup or restore was refused. Safe to show the user."""


def folder(data_dir: Path) -> Path:
    path = data_dir / "backups"
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


def listing(data_dir: Path) -> list[dict[str, Any]]:
    """Newest first. Only files this module made."""
    out = []
    for path in folder(data_dir).iterdir():
        match = NAME.fullmatch(path.name)
        if match and path.is_file():
            at = datetime.strptime(match.group(1), STAMP)
            out.append({"name": path.name, "size": path.stat().st_size, "at": int(at.timestamp())})
    return sorted(out, key=lambda item: str(item["name"]), reverse=True)


def due(data_dir: Path, at: datetime | None = None) -> bool:
    """True when there is no backup since the last 3 am, so a night spent switched off is made up."""
    at = at or datetime.now()
    mark = at.replace(hour=NIGHTLY_HOUR, minute=0, second=0, microsecond=0)
    if at < mark:
        mark -= timedelta(days=1)
    made = listing(data_dir)
    return not made or int(made[0]["at"]) < mark.timestamp()


def make(settings: Settings) -> Path:
    """Copy, pack, check, then keep. A backup that fails its check never replaces a good one."""
    if not _ONE_AT_A_TIME.acquire(blocking=False):
        raise BackupError("a backup is already running")
    try:
        home = folder(settings.data_dir)
        _room(settings.data_dir, home)
        with tempfile.TemporaryDirectory(dir=home, prefix=".work-") as tmp:
            work = Path(tmp)
            _copy_db(settings.db_path, work / "ember.db")
            packed = work / "packed.tar.gz"
            with tarfile.open(packed, "w:gz", compresslevel=6) as tar:
                tar.add(work / "ember.db", "ember.db")
                for name in PARTS:
                    if (settings.data_dir / name).exists():
                        tar.add(settings.data_dir / name, name)
            packed.chmod(0o600)
            if check(packed) != _counts(work / "ember.db"):
                raise BackupError("the backup does not match the database")
            target = home / f"ember-{datetime.now().strftime(STAMP)}.tar.gz"
            os.replace(packed, target)
        for old in listing(settings.data_dir)[KEEP:]:
            (home / str(old["name"])).unlink(missing_ok=True)
        return target
    finally:
        _ONE_AT_A_TIME.release()


def _room(data_dir: Path, home: Path) -> None:
    need = 0
    for part in ("ember.db", *PARTS):
        root = data_dir / part
        files = [root] if root.is_file() else root.rglob("*")
        for count, path in enumerate(files):
            if count >= MAX_FILES:
                raise BackupError("too many files to back up")
            if path.is_file() and not path.is_symlink():
                need += path.stat().st_size
    if need > MAX_BYTES or shutil.disk_usage(home).free < 2 * need + SPARE_BYTES:
        raise BackupError("not enough free disk space for a backup")


def _copy_db(source: Path, target: Path) -> None:
    src = sqlite3.connect(f"file:{source}?mode=ro", uri=True, timeout=10)
    dst = sqlite3.connect(str(target), timeout=10)
    try:
        src.backup(dst)
        dst.execute("PRAGMA journal_mode = DELETE")  # one file, nothing left beside it
    finally:
        dst.close()
        src.close()


def _counts(db: Path) -> tuple[int, int, int]:
    """(users, chats, messages) of a database that passes its own integrity check."""
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=10)
    try:
        if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise BackupError("the database copy is damaged")
        users = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        chats = conn.execute("SELECT COUNT(*) FROM conversations").fetchone()[0]
        messages = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
        return int(users), int(chats), int(messages)
    finally:
        conn.close()


def _unpack(packed: Path, into: Path) -> None:
    """Extract only what a backup may hold. The "data" filter refuses links and paths that lead outside."""
    total = 0
    with tarfile.open(packed, "r:gz") as tar:
        for count, member in enumerate(tar):
            total += member.size
            if count >= MAX_FILES or total > MAX_BYTES:
                raise BackupError("the backup is too large")
            if member.name.split("/")[0] not in ("ember.db", *PARTS):
                raise BackupError("this is not an Ember backup")
            tar.extract(member, into, filter="data")
    if not (into / "ember.db").is_file():
        raise BackupError("this is not an Ember backup")


def check(packed: Path) -> tuple[int, int, int]:
    """Unpack into a throwaway folder and open the database. Raises when anything is wrong."""
    with tempfile.TemporaryDirectory(dir=packed.parent, prefix=".check-") as tmp:
        _unpack(packed, Path(tmp))
        return _counts(Path(tmp) / "ember.db")


def restore(settings: Settings, packed: Path) -> tuple[int, int, int]:
    """Put a backup in place of the current data, which is itself backed up first. Ember must be stopped."""
    if _running(settings.port):
        raise BackupError("stop Ember first: systemctl --user stop ember")
    if not packed.is_file():
        raise BackupError("no such backup file")
    data = settings.data_dir
    with tempfile.TemporaryDirectory(dir=folder(data), prefix=".work-") as tmp:
        new, old = Path(tmp) / "new", Path(tmp) / "old"
        new.mkdir()
        old.mkdir()
        _unpack(packed, new)
        counts = _counts(new / "ember.db")
        if settings.db_path.is_file():
            make(settings)
        for name in ("ember.db", "ember.db-wal", "ember.db-shm", *PARTS):
            if (data / name).exists():
                os.replace(data / name, old / name)
            if (new / name).exists():
                os.replace(new / name, data / name)
    init_db(settings.db_path)
    with connect(settings.db_path) as conn:
        conn.execute("DELETE FROM sessions")
        audit(conn, None, "backup_restored", packed.name)
    return counts


def _running(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(2)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def tick(settings: Settings) -> bool:
    """One round of night work. False when it failed, so the next try can wait longer."""
    try:
        with connect(settings.db_path) as conn:
            trash.purge(conn, settings.data_dir)
        if due(settings.data_dir):
            made = make(settings)
            _note(settings, "", f"{made.name} {made.stat().st_size} bytes")
            LOG.info("backup made: %s", made.name)
        return True
    except FAILURES as exc:
        LOG.exception("nightly work failed")
        try:
            _note(settings, str(exc)[:200] or "failed", "")
        except sqlite3.Error:
            LOG.exception("could not record the failed backup")
        return False


def _note(settings: Settings, error: str, detail: str) -> None:
    with connect(settings.db_path) as conn:
        set_setting(conn, "backup_error", error)
        audit(conn, None, "backup_failed" if error else "backup_made", error or detail)


def run_nightly(settings: Settings, stop: threading.Event) -> None:
    """Runs beside the web app until it stops."""
    while not stop.is_set():
        stop.wait(CHECK_EVERY_SEC if tick(settings) else RETRY_SEC)
