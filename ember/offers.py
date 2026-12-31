"""Offers to save what the user just said. Each waits for a yes: nothing is saved without one."""

from __future__ import annotations

import json
import logging
import re
import sqlite3
from collections.abc import Iterator
from typing import Any

from ember import facts, followup, records
from ember.db import audit, now

LOG = logging.getLogger("ember.offers")
MAX_KEPT = 2_000  # offers remembered for each login
SECRET_NOTICE = "Ember does not save passwords or keys in records."  # noqa: S105 # nosec B105  # a message
LABELS = {
    "kind": "kind",
    "name": "name",
    "aliases": "other words",
    "qty": "quantity",
    "location": "where",
    "details": "details",
}

# Only a message that is nothing but one of these answers an offer.
_SAVE = re.compile(
    r"^(?:(?:yes|yeah|yep|sure|ok|okay|please)\s+)*(?:please\s+)?(?:save|add|record|store|keep)"
    r"(?:\s+(?:it|that|this|them|those|both|all|all of them))?(?:\s+please)?$"
)
_DROP = re.compile(
    r"^(?:no\s+)?(?:thanks\s+)?(?:don['’]?t|do not)\s+(?:save|add|record|store|keep)(?:\s+(?:it|that|this|them|"
    r"those))?$"
)
_YES = frozenset({"yes", "y", "yep", "yeah", "yes please", "please do", "sure", "ok", "okay"})
_NO = frozenset({"no", "n", "nope", "no thanks", "no thank you", "not now"})


def _version(conn: sqlite3.Connection, record_id: int) -> int:
    """Number of the record's newest change, to notice an edit made after the offer."""
    row = conn.execute("SELECT MAX(id) AS last FROM record_log WHERE record_id = ?", (record_id,)).fetchone()
    return int(row["last"] or 0)


def _view(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    data = json.loads(row["payload"])
    record, old = data["record"], data["old"]
    action = data["action"]
    if action == "add":
        lines = [
            f"{LABELS[f]}: {record[f]}"
            for f in ("qty", "location", "details")
            if record[f] and record[f] != record["name"]
        ]
        title = f"Add {record['kind']} record: {record['name']}"
    elif action == "change":
        lines = [
            f"{LABELS[f]}: {old[f] or 'blank'} → {record[f] or 'blank'}" for f in records.FIELDS if old[f] != record[f]
        ]
        title = f"Change {old['name']}"
    else:
        lines, title = ["It can be restored later from Records."], f"Remove {record['name']} from the records"
    if data["links"]:
        lines.append(f"linked to: {', '.join(data['links'])}")
    return {
        "id": row["id"],
        "message_id": row["message_id"],
        "status": row["status"],
        "action": action,
        "title": title,
        "lines": lines,
        "record": record,
        "hint": data["hint"],
        "saved_as": row["saved_as"],
    }


def _rows(conn: sqlite3.Connection, user_id: int, where: str, *args: Any) -> list[sqlite3.Row]:
    # Every condition is written in this file; values always go in as parameters.
    query = f"SELECT * FROM record_offers WHERE user_id = ? AND {where} ORDER BY id"  # noqa: S608 # nosec B608
    return conn.execute(query, (user_id, *args)).fetchall()


def listing(conn: sqlite3.Connection, user_id: int, conversation_id: int) -> list[dict[str, Any]]:
    """Offers still open, and what was saved, for redrawing a chat."""
    rows = _rows(conn, user_id, "conversation_id = ? AND status IN ('pending', 'saved')", conversation_id)
    return [_view(conn, row) for row in rows]


def _earlier(conn: sqlite3.Connection, conversation_id: int, message_id: int) -> sqlite3.Row | None:
    found: sqlite3.Row | None = conn.execute(
        "SELECT id, content FROM messages WHERE conversation_id = ? AND role = 'user' AND id < ? ORDER BY id "
        "DESC LIMIT 1",
        (conversation_id, message_id),
    ).fetchone()
    return found


def make(
    conn: sqlite3.Connection, user_id: int, conversation_id: int, message_id: int, text: str, auto: bool = True
) -> tuple[list[dict[str, Any]], str]:
    """(offers for this message, notice to show). auto=False offers only when asked to remember."""
    earlier = _earlier(conn, conversation_id, message_id)
    if earlier is not None and earlier["content"] == text:  # sent again with Retry
        before = _rows(conn, user_id, "message_id = ?", earlier["id"])
        if any(row["status"] != "pending" for row in before):
            return [], ""  # already answered
        conn.execute(
            "UPDATE record_offers SET status = 'expired' WHERE message_id = ? AND user_id = ?", (earlier["id"], user_id)
        )
    visible = records.listing(conn, user_id)
    by_id = {r["id"]: r for r in visible}
    try:
        found = facts.read(text, visible, str(earlier["content"]) if earlier else "", auto=auto)
    except facts.SecretError:
        return [], SECRET_NOTICE
    out = []
    for fact in found:
        try:
            records.check(fact["record"])
        except records.RecordError as exc:
            LOG.info("offer dropped: %s", exc)
            continue
        old = by_id.get(fact["record_id"])
        payload = {
            **fact,
            "old": {f: old[f] for f in ("kind", *records.FIELDS)} if old else None,
            "version": _version(conn, fact["record_id"]) if old else 0,
        }
        cur = conn.execute(
            "INSERT INTO record_offers(user_id, conversation_id, message_id, payload, created_at) VALUES (?, ?, "
            "?, ?, ?)",
            (user_id, conversation_id, message_id, json.dumps(payload, ensure_ascii=False), now()),
        )
        out.append(_view(conn, _rows(conn, user_id, "id = ?", int(cur.lastrowid or 0))[0]))
    if out:
        conn.execute(
            "DELETE FROM record_offers WHERE user_id = ? AND id NOT IN "
            "(SELECT id FROM record_offers WHERE user_id = ? ORDER BY id DESC LIMIT ?)",
            (user_id, user_id, MAX_KEPT),
        )
    return out, ""


def save(conn: sqlite3.Connection, user_id: int, offer_id: int, edited: dict[str, Any] | None = None) -> dict[str, Any]:
    """Carry out one offer, once. `edited` is the record as the user corrected it."""
    row = _claim(conn, user_id, offer_id, "saved")
    data = json.loads(row["payload"])
    record_id, action = int(data["record_id"]), data["action"]
    if record_id and _version(conn, record_id) != data["version"]:
        raise records.RecordError("that record was changed after this offer; open Records to edit it")
    body = {**data["record"], **{k: v for k, v in (edited or {}).items() if v is not None}, "links": data["links"]}
    if action == "delete":
        records.delete(conn, user_id, record_id)
    elif action == "change":
        records.update(conn, user_id, record_id, body)
    else:
        record_id = records.add(conn, user_id, body)
    audit(
        conn,
        user_id,
        {"add": "record_added", "change": "record_changed", "delete": "record_deleted"}[action],
        f"id={record_id} from chat",
    )
    name = records.get(conn, user_id, record_id)["name"]
    text = f"Removed from records: {name}" if action == "delete" else f"Saved to records: {name}"
    conn.execute("UPDATE record_offers SET saved_as = ? WHERE id = ?", (text, offer_id))
    return _view(conn, _rows(conn, user_id, "id = ?", offer_id)[0])


def dismiss(conn: sqlite3.Connection, user_id: int, offer_id: int) -> dict[str, Any]:
    _claim(conn, user_id, offer_id, "dismissed")
    return _view(conn, _rows(conn, user_id, "id = ?", offer_id)[0])


def _claim(conn: sqlite3.Connection, user_id: int, offer_id: int, status: str) -> sqlite3.Row:
    """Settle an open offer. A second press finds nothing to do; an error rolls this back with the rest."""
    cur = conn.execute(
        "UPDATE record_offers SET status = ? WHERE id = ? AND user_id = ? AND status = 'pending'",
        (status, offer_id, user_id),
    )
    found = _rows(conn, user_id, "id = ?", offer_id)
    if not found:
        raise records.RecordError("no such offer")
    if cur.rowcount != 1:
        raise records.RecordError("this was already answered")
    return found[0]


def _asks(text: str) -> bool:
    """The model's own reply ends with a question, so a bare "yes" may be meant for it."""
    return "?" in text.rstrip()[-300:]


def answered(conn: sqlite3.Connection, user_id: int, conversation_id: int, text: str) -> tuple[str, list[int]] | None:
    """("saved" or "dismissed", offers) when this message answers the offers made just before it."""
    word = " ".join(re.sub(r"[,.!]", " ", followup.normalize(text)).split())
    clear_yes, clear_no = bool(_SAVE.match(word)), bool(_DROP.match(word))
    if not (clear_yes or clear_no or word in _YES or word in _NO):
        return None
    last = conn.execute(
        "SELECT id FROM messages WHERE conversation_id = ? AND role = 'user' ORDER BY id DESC LIMIT 1",
        (conversation_id,),
    ).fetchone()
    waiting = (
        [int(r["id"]) for r in _rows(conn, user_id, "message_id = ? AND status = 'pending'", last["id"])]
        if last
        else []
    )
    if not waiting:
        return None
    if not (clear_yes or clear_no):
        reply = conn.execute(
            "SELECT content FROM messages WHERE conversation_id = ? AND id > ? ORDER BY id DESC LIMIT 1",
            (conversation_id, last["id"]),
        ).fetchone()
        command = conn.execute(
            "SELECT 1 FROM actions WHERE conversation_id = ? AND status = 'pending' LIMIT 1", (conversation_id,)
        ).fetchone()
        if command or (reply and _asks(str(reply["content"]))):
            return None  # could be meant for the model; the buttons still work
    return ("saved" if clear_yes or word in _YES else "dismissed"), waiting


def settle(
    conn: sqlite3.Connection, user_id: int, decision: str, offer_ids: list[int]
) -> tuple[str, list[dict[str, Any]]]:
    """Carry out a typed yes or no. Returns (what to tell the user, the offers as they now stand)."""
    lines, done = [], []
    for offer_id in offer_ids:
        conn.execute("SAVEPOINT offer")
        try:
            view = save(conn, user_id, offer_id) if decision == "saved" else dismiss(conn, user_id, offer_id)
            done.append(view)
            lines.append(f"{view['saved_as']}." if decision == "saved" else "")
        except records.RecordError as exc:
            conn.execute("ROLLBACK TO offer")
            lines.append(f"Not saved: {exc}.")
        conn.execute("RELEASE offer")
    return "\n\n".join(line for line in lines if line) or "OK, nothing was saved.", done


def note(conn: sqlite3.Connection, conversation_id: int) -> str:
    """Tells the model about the box on screen, so it does not claim to have saved anything itself."""
    rows = conn.execute(
        "SELECT * FROM record_offers WHERE conversation_id = ? AND status = 'pending' AND message_id = "
        "(SELECT MAX(id) FROM messages WHERE conversation_id = ? AND role = 'user') ORDER BY id",
        (conversation_id, conversation_id),
    ).fetchall()
    if not rows:
        return ""
    what = "; ".join(_view(conn, row)["title"] for row in rows)
    return (
        f"NOT SAVED YET: Ember is showing the user a box with Save and Not now buttons ({what}). "
        "Only the user can save it. "
        "Never write that it is recorded, saved, updated or removed, and do not ask whether to save it. "
        "Reply in one or two sentences to what the user said."
    )


_CLAIM = re.compile(
    r"\b(?:recorded|saved|logged|noted down|updated|removed|deleted|added)\b[^.\n]{0,60}"
    r"\b(?:records?|database|inventory|log)\b|"
    r"\b(?:records?|database|inventory|log)\b[^.\n]{0,40}\b(?:updated|saved|changed)\b|"
    r"^\W*(?:recorded|saved|logged|updated|removed|deleted)\b|"
    r"\bi(?:'ve| have)? (?:recorded|saved|logged|updated|removed)\b",
    re.IGNORECASE,
)
NOT_SAVED = "\n\n**Not saved yet:** nothing changes in your records until you agree in the box."


def false_claim(conn: sqlite3.Connection, conversation_id: int, reply: str) -> str:
    """A correction to add when the model says it saved something that is still waiting for a yes."""
    return NOT_SAVED if _CLAIM.search(reply) and note(conn, conversation_id) else ""


def ahead(events: list[bytes], stream: Iterator[bytes]) -> Iterator[bytes]:
    """The events, then the stream; closing this closes the stream."""
    try:
        yield from events
        yield from stream
    finally:
        closer = getattr(stream, "close", None)
        if closer is not None:
            closer()
