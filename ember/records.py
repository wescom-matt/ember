"""Household records (equipment, inventory, places, service, people, notes) and their lookup.

Code does the looking up, not the model: the names and other words for each record are
matched against the message, linked records are followed one step, and only those go to
the model. Shared records are seen by every login; the rest only by whoever made them.
"""

from __future__ import annotations

import json
import re
import sqlite3
from typing import Any

from ember import credmem
from ember.db import now

KINDS = ("equipment", "item", "place", "service", "person", "note")
SHARED_BY_DEFAULT = frozenset({"equipment", "item", "place", "service"})
FIELDS = {"name": 80, "aliases": 200, "qty": 40, "location": 80, "details": 600}
MAX_RECORDS = 5_000
MAX_LINKS = 20
MAX_CHANGES_PER_RECORD = 200  # older ones can no longer be undone
LOOKUP_CHARS = 1_400  # for a 4k window; grows with the window
HEADER = (
    "Saved records that match this message, from this household's database. "
    "Use these facts; say so if something needed is not listed."
)
# Words that ask for a whole kind of record ("what equipment do I have?").
KIND_WORDS = {
    "equipment": "equipment", "gear": "equipment", "inventory": "item", "stock": "item", "supply": "item",
    "spare": "item", "place": "place", "address": "place", "service": "service", "maintenance": "service",
}
_FOLLOW_UP = re.compile(r"\b(it|its|them|they|that one|those|these)\b", re.IGNORECASE)


class RecordError(ValueError):
    """The message is safe to show."""


def _words(text: str) -> list[str]:
    out = []
    for word in re.findall(r"[a-z0-9]+", (text or "").lower()):
        if len(word) > 4 and word.endswith("ies"):
            word = word[:-3] + "y"
        elif len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
            word = word[:-1]
        out.append(word)
    return out


def _terms(name: str, aliases: str) -> set[str]:
    """Phrases that point at a record: its name, its last word, and every other word given for it."""
    terms: set[str] = set()
    for raw in [name, *aliases.split(",")]:
        words = _words(raw)
        if words:
            terms.add(" ".join(words))
        if len(words) > 1 and words[0].isdigit():
            terms.add(" ".join(words[1:]))  # "7 Example Way" is also "Example Way"
    head = _words(name)
    if len(head) > 1 and len(head[-1]) > 3 and not head[-1].isdigit():
        terms.add(head[-1])
    return terms


def _visible(conn: sqlite3.Connection, user_id: int, deleted: bool = False) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT r.*, c.username AS created_by_name, u.username AS updated_by_name FROM records r "
        "LEFT JOIN users c ON c.id = r.created_by LEFT JOIN users u ON u.id = r.updated_by "
        "WHERE r.deleted = ? AND (r.shared = 1 OR r.created_by = ?) ORDER BY r.kind, r.name COLLATE NOCASE",
        (int(deleted), user_id),
    ).fetchall()
    return [dict(row) for row in rows]


def _link_map(conn: sqlite3.Connection) -> dict[int, set[int]]:
    links: dict[int, set[int]] = {}
    for row in conn.execute("SELECT a_id, b_id FROM record_links"):
        links.setdefault(row["a_id"], set()).add(row["b_id"])
        links.setdefault(row["b_id"], set()).add(row["a_id"])
    return links


def listing(conn: sqlite3.Connection, user_id: int, deleted: bool = False) -> list[dict[str, Any]]:
    items = _visible(conn, user_id, deleted)
    names = {r["id"]: r["name"] for r in _visible(conn, user_id)}
    links = _link_map(conn)
    for item in items:
        item["links"] = sorted(names[i] for i in links.get(item["id"], ()) if i in names)
        item["mine"] = item["created_by"] == user_id
    return items


def get(conn: sqlite3.Connection, user_id: int, record_id: int) -> dict[str, Any]:
    for deleted in (False, True):
        for item in listing(conn, user_id, deleted):
            if item["id"] == record_id:
                return item
    raise RecordError("no such record")


def _clean(data: dict[str, Any]) -> dict[str, Any]:
    kind = str(data.get("kind") or "")
    if kind not in KINDS:
        raise RecordError("unknown kind of record")
    out: dict[str, Any] = {"kind": kind}
    for field, limit in FIELDS.items():
        out[field] = " ".join(str(data.get(field) or "").split())[:limit]
    if not out["name"]:
        raise RecordError("a name is required")
    text = " ".join(str(out[f]) for f in FIELDS)
    scanned = credmem.scan(text)
    if scanned.found or scanned.private_key:
        raise RecordError("do not store passwords or keys in records")
    shared = data.get("shared")
    out["shared"] = int(kind in SHARED_BY_DEFAULT if shared is None else bool(shared))
    return out


def check(data: dict[str, Any]) -> None:
    """Raises RecordError when the record could not be saved."""
    _clean(data)


def _link_ids(conn: sqlite3.Connection, user_id: int, names: list[str], own_id: int) -> set[int]:
    by_name = {r["name"].lower(): r["id"] for r in _visible(conn, user_id)}
    out: set[int] = set()
    for name in [n.strip() for n in names if n.strip()][:MAX_LINKS]:
        found = by_name.get(name.lower())
        if found is None:
            raise RecordError(f"no record called '{name[:80]}' to link to")
        if found != own_id:
            out.add(found)
    return out


def _set_links(conn: sqlite3.Connection, user_id: int, record_id: int, wanted: set[int]) -> None:
    for other in {r["id"] for r in _visible(conn, user_id)}:  # links to records hidden from this user stay
        conn.execute(
            "DELETE FROM record_links WHERE (a_id = ? AND b_id = ?) OR (a_id = ? AND b_id = ?)",
            (record_id, other, other, record_id),
        )
    for other in wanted:
        conn.execute("INSERT OR IGNORE INTO record_links(a_id, b_id) VALUES (?, ?)",
                     (min(record_id, other), max(record_id, other)))


def _snapshot(conn: sqlite3.Connection, record_id: int) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM records WHERE id = ?", (record_id,)).fetchone()
    snap = {key: row[key] for key in ("kind", "shared", "deleted", *FIELDS)}
    snap["link_ids"] = sorted(_link_map(conn).get(record_id, ()))
    return snap


def _log(conn: sqlite3.Connection, record_id: int, user_id: int, action: str, before: dict[str, Any] | None) -> None:
    conn.execute(
        "INSERT INTO record_log(record_id, user_id, action, before, at) VALUES (?, ?, ?, ?, ?)",
        (record_id, user_id, action, json.dumps(before) if before else "", now()),
    )
    conn.execute(
        "DELETE FROM record_log WHERE record_id = ? AND id NOT IN "
        "(SELECT id FROM record_log WHERE record_id = ? ORDER BY id DESC LIMIT ?)",
        (record_id, record_id, MAX_CHANGES_PER_RECORD),
    )


def add(conn: sqlite3.Connection, user_id: int, data: dict[str, Any]) -> int:
    clean = _clean(data)
    if conn.execute("SELECT COUNT(*) FROM records").fetchone()[0] >= MAX_RECORDS:
        raise RecordError("the database is full; delete some records first")
    stamp = now()
    cur = conn.execute(
        "INSERT INTO records(kind, name, aliases, qty, location, details, shared, created_by, updated_by, "
        "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (clean["kind"], *(clean[f] for f in FIELDS), clean["shared"], user_id, user_id, stamp, stamp),
    )
    record_id = int(cur.lastrowid or 0)
    _set_links(conn, user_id, record_id, _link_ids(conn, user_id, list(data.get("links") or []), record_id))
    _log(conn, record_id, user_id, "added", None)
    return record_id


def _write(conn: sqlite3.Connection, user_id: int, record_id: int, clean: dict[str, Any], deleted: int) -> None:
    conn.execute(
        "UPDATE records SET kind = ?, name = ?, aliases = ?, qty = ?, location = ?, details = ?, shared = ?, "
        "deleted = ?, updated_by = ?, updated_at = ? WHERE id = ?",
        (clean["kind"], *(clean[f] for f in FIELDS), clean["shared"], deleted, user_id, now(), record_id),
    )


def update(conn: sqlite3.Connection, user_id: int, record_id: int, data: dict[str, Any]) -> None:
    old = get(conn, user_id, record_id)
    clean = _clean({**data, "shared": old["shared"] if data.get("shared") is None else data["shared"]})
    if clean["shared"] != old["shared"] and not old["mine"]:
        raise RecordError("only whoever added a record can change who sees it")
    before = _snapshot(conn, record_id)
    _write(conn, user_id, record_id, clean, old["deleted"])
    if data.get("links") is not None:
        _set_links(conn, user_id, record_id, _link_ids(conn, user_id, list(data["links"]), record_id))
    _log(conn, record_id, user_id, "changed", before)


def delete(conn: sqlite3.Connection, user_id: int, record_id: int) -> None:
    get(conn, user_id, record_id)
    before = _snapshot(conn, record_id)
    conn.execute("UPDATE records SET deleted = 1, updated_by = ?, updated_at = ? WHERE id = ?",
                 (user_id, now(), record_id))
    _log(conn, record_id, user_id, "deleted", before)


def history(conn: sqlite3.Connection, user_id: int, record_id: int) -> list[dict[str, Any]]:
    item = get(conn, user_id, record_id)
    rows = conn.execute(
        "SELECT l.id, l.action, l.before, l.at, u.username FROM record_log l LEFT JOIN users u ON u.id = l.user_id "
        "WHERE l.record_id = ? ORDER BY l.id DESC LIMIT 30",
        (record_id,),
    ).fetchall()
    out = []
    for row in rows:
        before = json.loads(row["before"]) if row["before"] else None
        if before and not before["shared"] and not item["mine"]:
            before = None  # what it said while private stays private
        if before:
            before.pop("link_ids", None)
        out.append({"id": row["id"], "action": row["action"], "at": row["at"], "by": row["username"], "before": before})
    return out


def restore(conn: sqlite3.Connection, user_id: int, record_id: int, log_id: int) -> None:
    """Put a record back the way it was just before one logged change."""
    item = get(conn, user_id, record_id)
    row = conn.execute("SELECT before FROM record_log WHERE id = ? AND record_id = ?", (log_id, record_id)).fetchone()
    if row is None or not row["before"]:
        raise RecordError("nothing to restore there")
    old = json.loads(row["before"])
    if old["shared"] != item["shared"] and not item["mine"]:
        raise RecordError("only whoever added a record can change who sees it")
    before = _snapshot(conn, record_id)
    _write(conn, user_id, record_id, old, int(old["deleted"]))
    visible = {r["id"] for r in _visible(conn, user_id)}
    _set_links(conn, user_id, record_id, {i for i in old.get("link_ids", []) if i in visible})
    _log(conn, record_id, user_id, "restored", before)


def _match(items: list[dict[str, Any]], question: str) -> tuple[list[dict[str, Any]], set[str]]:
    words = _words(question)
    text = f" {' '.join(words)} "
    scored = []
    for item in items:
        hits = [len(t) for t in _terms(item["name"], item["aliases"]) if f" {t} " in text]
        if hits:
            scored.append((-max(hits), item["name"].lower(), item))
    kinds = {KIND_WORDS[w] for w in words if w in KIND_WORDS}
    return [item for _, _, item in sorted(scored, key=lambda s: s[:2])], kinds


def _line(item: dict[str, Any]) -> str:
    facts = [item["kind"]]
    if item["qty"]:
        facts.append(f"quantity {item['qty']}")
    if item["location"]:
        facts.append(f"at {item['location']}")
    line = f"- {item['name']} ({'; '.join(facts)})"
    return f"{line}: {item['details']}" if item["details"] else line


def lookup(
    conn: sqlite3.Connection, user_id: int, question: str, previous: str, max_chars: int
) -> tuple[str, list[str]]:
    """(text for the model, names included) for the records this message is about."""
    items = _visible(conn, user_id)
    if not items:
        return "", []
    direct, kinds = _match(items, question)
    if not direct and not kinds and (len(question.split()) <= 4 or _FOLLOW_UP.search(question)):
        direct, kinds = _match(items, previous)  # "how do I fix it?"
    links = _link_map(conn)
    wanted = {i["id"] for i in direct}
    linked_ids = {other for i in wanted for other in links.get(i, ())}
    places = {t for i in direct if i["kind"] == "place" for t in _terms(i["name"], i["aliases"])}
    linked = [
        i for i in items
        if i["id"] not in wanted and (i["id"] in linked_ids or (places and " ".join(_words(i["location"])) in places))
    ]
    # Service history last, newest first, so a long history never crowds out the rest.
    linked.sort(key=lambda i: (1, -i["created_at"]) if i["kind"] == "service" else (0, 0))
    wanted |= {i["id"] for i in linked}
    of_kind = [i for i in items if i["kind"] in kinds and i["id"] not in wanted]
    lines, names, left = [HEADER], [], []
    used = len(HEADER)
    for item in [*direct, *linked, *of_kind]:
        line = _line(item)
        if used + len(line) + 1 > max_chars:
            left.append(item["name"])
            continue
        lines.append(line)
        names.append(item["name"])
        used += len(line) + 1
    if left:  # never cut silently
        more = ", ".join(left)
        lines.append(f"{len(left)} more records matched but did not fit: {more[:200]}{'…' if len(more) > 200 else ''}")
    return ("\n".join(lines), names) if len(lines) > 1 else ("", [])


def owned_by_conversation(conn: sqlite3.Connection, conversation_id: int) -> list[dict[str, Any]]:
    """Every record the chat's owner may see."""
    row = conn.execute("SELECT user_id FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
    return _visible(conn, int(row["user_id"])) if row is not None else []


def for_turn(
    conn: sqlite3.Connection, conversation_id: int, question: str, previous: str, max_chars: int
) -> tuple[str, list[str]]:
    row = conn.execute("SELECT user_id FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
    if row is None:
        return "", []
    return lookup(conn, int(row["user_id"]), question, previous, max_chars)
