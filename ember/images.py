"""Chat image uploads: validate, store, and load for vision models.

Client-side resize keeps files small. The server still checks count, MIME,
magic bytes, decoded size, and pixel bounds before anything is written.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import re
import sqlite3
from pathlib import Path
from typing import Any

from ember.db import now

LOG = logging.getLogger("ember.images")

MAX_IMAGES = 4
MAX_IMAGE_BYTES = 1_500_000
MAX_TOTAL_BYTES = 4_000_000
MAX_B64_CHARS = 2_100_000
MAX_EDGE_PX = 2048
ALLOWED_MIME = frozenset({"image/jpeg", "image/png", "image/webp"})
VISION_HINT = (
    "This model cannot see images. Pick a vision-capable model such as Qwen 3.5 or Gemma 4."
)
_B64 = re.compile(r"^[A-Za-z0-9+/]+={0,2}$")
_SAFE_NAME = re.compile(r"^[0-9]+\.(jpg|png|webp)$")
_MIME_EXT = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}


class ImageError(ValueError):
    """User-facing image rejection. Message is safe to return as HTTP 400."""


def images_dir(data_dir: Path) -> Path:
    path = data_dir / "chat-images"
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


def decode_uploads(raw: object) -> list[dict[str, Any]]:
    """Validate a list of {mime, data} uploads. Returns decoded records."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ImageError("images must be a list")
    if len(raw) > MAX_IMAGES:
        raise ImageError(f"at most {MAX_IMAGES} images per message")
    out: list[dict[str, Any]] = []
    total = 0
    for item in raw[:MAX_IMAGES]:
        rec = _decode_one(item)
        total += int(rec["size"])
        if total > MAX_TOTAL_BYTES:
            raise ImageError("attached images are too large together")
        out.append(rec)
    return out


def save_for_message(
    conn: sqlite3.Connection, data_dir: Path, message_id: int, records: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Write validated images for one user message. Returns public metadata."""
    if message_id <= 0:
        raise ImageError("message id is missing")
    folder = images_dir(data_dir) / str(message_id)
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    saved: list[dict[str, Any]] = []
    stamp = now()
    for rec in records[:MAX_IMAGES]:
        saved.append(_write_one(conn, folder, message_id, rec, stamp))
    return saved


def list_for_messages(conn: sqlite3.Connection, message_ids: list[int]) -> dict[int, list[dict[str, Any]]]:
    """Public image metadata keyed by message id. Caps the IN list."""
    ids = [int(i) for i in message_ids[:200] if int(i) > 0]
    if not ids:
        return {}
    marks = ",".join("?" for _ in ids)
    rows = conn.execute(
        f"SELECT id, message_id, mime, size FROM message_images WHERE message_id IN ({marks}) "  # noqa: S608 # nosec B608
        "ORDER BY id LIMIT 800",
        ids,
    ).fetchall()
    out: dict[int, list[dict[str, Any]]] = {}
    for row in rows:
        mid = int(row["message_id"])
        out.setdefault(mid, []).append(
            {"id": int(row["id"]), "mime": str(row["mime"]), "size": int(row["size"])}
        )
    return out


def load_b64_for_message(conn: sqlite3.Connection, data_dir: Path, message_id: int) -> list[str]:
    rows = conn.execute(
        "SELECT file_name, mime FROM message_images WHERE message_id = ? ORDER BY id LIMIT ?",
        (message_id, MAX_IMAGES),
    ).fetchall()
    out: list[str] = []
    folder = images_dir(data_dir) / str(message_id)
    for row in rows:
        blob = _read_file(folder, str(row["file_name"]))
        if blob:
            out.append(base64.b64encode(blob).decode("ascii"))
    return out


def uploads_of(conn: sqlite3.Connection, data_dir: Path, message_id: int) -> list[dict[str, str]]:
    """The pictures on a stored message, in the form a new message sends them."""
    mimes = [str(p["mime"]) for p in list_for_messages(conn, [message_id]).get(message_id, [])]
    blobs = load_b64_for_message(conn, data_dir, message_id)
    if len(mimes) != len(blobs):
        raise ImageError("a picture on that message is missing")
    return [{"mime": mime, "data": blob} for mime, blob in zip(mimes, blobs, strict=True)]


def file_for_image(
    conn: sqlite3.Connection, data_dir: Path, conv_id: int, user_id: int, image_id: int
) -> tuple[Path, str] | None:
    """Return (path, mime) when this user owns the conversation that holds the image."""
    row = conn.execute(
        "SELECT i.file_name, i.mime, i.message_id FROM message_images i "
        "JOIN messages m ON m.id = i.message_id "
        "JOIN conversations c ON c.id = m.conversation_id "
        "WHERE i.id = ? AND c.id = ? AND c.user_id = ?",
        (image_id, conv_id, user_id),
    ).fetchone()
    if row is None:
        return None
    path = _safe_path(images_dir(data_dir) / str(int(row["message_id"])), str(row["file_name"]))
    if path is None or not path.is_file():
        return None
    return path, str(row["mime"])


def delete_conversation_files(conn: sqlite3.Connection, data_dir: Path, conv_id: int, since_id: int = 0) -> None:
    rows = conn.execute(
        "SELECT m.id FROM messages m WHERE m.conversation_id = ? AND m.id >= ? LIMIT 2000",
        (conv_id, since_id),
    ).fetchall()
    root = images_dir(data_dir)
    for row in rows[:2000]:
        _rm_tree(root / str(int(row["id"])))


def attach_to_history(
    conn: sqlite3.Connection, data_dir: Path, messages: list[dict[str, Any]], vision: bool
) -> None:
    """Put base64 images on user messages that have stored attachments."""
    if not vision:
        return
    used = 0
    for msg in reversed(messages[-40:]):
        if used >= MAX_IMAGES:
            break
        if str(msg.get("role") or "") != "user":
            continue
        mid = _msg_id(msg)
        if mid <= 0:
            continue
        blobs = load_b64_for_message(conn, data_dir, mid)
        if not blobs:
            continue
        room = MAX_IMAGES - used
        msg["images"] = blobs[:room]
        used += len(msg["images"])


def attach_latest_user(
    conn: sqlite3.Connection, data_dir: Path, conv_id: int, messages: list[dict[str, Any]], vision: bool
) -> None:
    """Fallback for rewritten user turns (small-step mode): use the latest stored images."""
    if not vision:
        return
    if any(isinstance(m.get("images"), list) and m.get("images") for m in messages):
        return
    _attach_latest(conn, data_dir, messages, conv_id)


def _attach_latest(
    conn: sqlite3.Connection, data_dir: Path, messages: list[dict[str, Any]], conv_id: int = 0
) -> None:
    if conv_id <= 0:
        return
    row = conn.execute(
        "SELECT id FROM messages WHERE conversation_id = ? AND role = 'user' ORDER BY id DESC LIMIT 1",
        (conv_id,),
    ).fetchone()
    if row is None:
        return
    blobs = load_b64_for_message(conn, data_dir, int(row["id"]))
    if not blobs:
        return
    for msg in reversed(messages[-40:]):
        if str(msg.get("role") or "") == "user":
            msg["images"] = blobs[:MAX_IMAGES]
            return


def strip_ids(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for msg in messages:
        item = {k: v for k, v in msg.items() if k != "id"}
        out.append(item)
    return out


def model_sees(caps: set[str]) -> bool:
    return "vision" in caps


def _decode_one(item: object) -> dict[str, Any]:
    if not isinstance(item, dict):
        raise ImageError("each image must be an object")
    mime = str(item.get("mime") or "").strip().lower()
    data = item.get("data")
    if mime not in ALLOWED_MIME:
        raise ImageError("images must be JPEG, PNG, or WebP")
    if not isinstance(data, str) or not data or len(data) > MAX_B64_CHARS:
        raise ImageError("image data is missing or too large")
    raw = _b64decode(data)
    if len(raw) > MAX_IMAGE_BYTES:
        raise ImageError("an image is too large after decoding")
    kind = _magic_mime(raw)
    if kind != mime:
        raise ImageError("image type does not match its contents")
    width, height = _dimensions(raw, kind)
    if width < 1 or height < 1 or width > MAX_EDGE_PX or height > MAX_EDGE_PX:
        raise ImageError("image dimensions are out of range")
    return {"mime": mime, "bytes": raw, "size": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}


def _b64decode(data: str) -> bytes:
    text = "".join(data.split())
    if text.startswith("data:"):
        raise ImageError("send raw base64, not a data URL")
    if len(text) % 4 != 0 or not _B64.match(text):
        raise ImageError("image data is not valid base64")
    try:
        raw = base64.b64decode(text, validate=True)
    except (ValueError, TypeError) as exc:
        raise ImageError("image data is not valid base64") from exc
    if not raw:
        raise ImageError("image data is empty")
    return raw


def _magic_mime(raw: bytes) -> str:
    if raw.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "image/webp"
    raise ImageError("images must be JPEG, PNG, or WebP")


def _dimensions(raw: bytes, mime: str) -> tuple[int, int]:
    if mime == "image/png":
        return _png_size(raw)
    if mime == "image/jpeg":
        return _jpeg_size(raw)
    return _webp_size(raw)


def _png_size(raw: bytes) -> tuple[int, int]:
    if len(raw) < 24:
        raise ImageError("PNG header is truncated")
    width = int.from_bytes(raw[16:20], "big")
    height = int.from_bytes(raw[20:24], "big")
    return width, height


def _jpeg_size(raw: bytes) -> tuple[int, int]:
    i = 2
    limit = min(len(raw), 65_536)
    for _ in range(64):
        if i + 9 >= limit:
            break
        if raw[i] != 0xFF:
            i += 1
            continue
        marker = raw[i + 1]
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            height = int.from_bytes(raw[i + 5 : i + 7], "big")
            width = int.from_bytes(raw[i + 7 : i + 9], "big")
            return width, height
        if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        seglen = int.from_bytes(raw[i + 2 : i + 4], "big")
        if seglen < 2:
            break
        i += 2 + seglen
    raise ImageError("JPEG size could not be read")


def _webp_size(raw: bytes) -> tuple[int, int]:
    if len(raw) < 30:
        raise ImageError("WebP header is truncated")
    kind = raw[12:16]
    if kind == b"VP8X" and len(raw) >= 30:
        width = 1 + int.from_bytes(raw[24:27], "little")
        height = 1 + int.from_bytes(raw[27:30], "little")
        return width, height
    if kind == b"VP8 " and len(raw) >= 30:
        width = int.from_bytes(raw[26:28], "little") & 0x3FFF
        height = int.from_bytes(raw[28:30], "little") & 0x3FFF
        return width, height
    if kind == b"VP8L" and len(raw) >= 25:
        bits = int.from_bytes(raw[21:25], "little")
        width = (bits & 0x3FFF) + 1
        height = ((bits >> 14) & 0x3FFF) + 1
        return width, height
    raise ImageError("WebP size could not be read")


def _write_one(
    conn: sqlite3.Connection, folder: Path, message_id: int, rec: dict[str, Any], stamp: int
) -> dict[str, Any]:
    mime = str(rec["mime"])
    ext = _MIME_EXT[mime]
    cur = conn.execute(
        "INSERT INTO message_images(message_id, mime, size, sha256, file_name, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (message_id, mime, int(rec["size"]), str(rec["sha256"]), "pending", stamp),
    )
    image_id = int(cur.lastrowid or 0)
    name = f"{image_id}.{ext}"
    path = _safe_path(folder, name)
    if path is None:
        raise ImageError("could not store image")
    path.write_bytes(rec["bytes"])
    path.chmod(0o600)
    conn.execute("UPDATE message_images SET file_name = ? WHERE id = ?", (name, image_id))
    return {"id": image_id, "mime": mime, "size": int(rec["size"])}


def _read_file(folder: Path, name: str) -> bytes:
    path = _safe_path(folder, name)
    if path is None or not path.is_file():
        LOG.warning("chat image missing under message folder")
        return b""
    data = path.read_bytes()
    if len(data) > MAX_IMAGE_BYTES:
        LOG.warning("chat image on disk exceeded size cap")
        return b""
    return data


def _safe_path(folder: Path, name: str) -> Path | None:
    if not _SAFE_NAME.match(name or ""):
        return None
    base = folder.resolve()
    path = (folder / name).resolve()
    try:
        path.relative_to(base)
    except ValueError:
        return None
    return path


def _rm_tree(folder: Path) -> None:
    if not folder.is_dir():
        return
    for child in list(folder.iterdir())[:MAX_IMAGES + 2]:
        if child.is_file():
            child.unlink(missing_ok=True)
    try:
        folder.rmdir()
    except OSError as exc:
        LOG.warning("could not remove chat image folder: %s", exc)


def _msg_id(msg: dict[str, Any]) -> int:
    raw = msg.get("id")
    try:
        return int(raw) if raw is not None else 0
    except (TypeError, ValueError):
        return 0
