"""Passwords a person types in a chat. Memory only.

The first offer in a chat is refused. A later offer is kept here until logout,
the chat is deleted, or the process stops. Nothing in this module writes a
password to the database, a log line, or a file.
"""

from __future__ import annotations

import re
import threading
from collections import OrderedDict
from dataclasses import dataclass

from ember import config

_SKIP = frozenset({
    "the", "a", "an", "my", "your", "to", "for", "not", "off", "on", "set", "needed",
    "required", "please", "this", "that", "it", "one", "password", "secret", "here",
    "chat", "again", "redacted",
})
# The value has to sit right after the label on the same line. A pasted terminal prompt ("[sudo] password for
# matt:" and then the command's own output) named the next word as Matt's password and accused him of sending it.
_OFFER = re.compile(
    r"(?i)\b(?P<label>sudo\s+password|sudo\s+passwd|ssh\s+password|password|passwd|passphrase|credentials?|secret)"
    r"[ \t]*(?:is|are|=|:)[ \t]{0,3}"
    r"(?P<value>[^\s\"'`]{1,256})"
)

_PEM_START = re.compile(r"-----BEGIN [A-Z0-9 ]{0,40}PRIVATE KEY-----")
_PEM_END = re.compile(r"-----END [A-Z0-9 ]{0,40}PRIVATE KEY-----")
_MAX_SCRUB = 200  # every password after a label is removed; this many are also removed elsewhere in the text

CRED_WARNING = (
    "Stop. Don't put a password in the chat. Ember refused it this time and did not save it. "
    "If you send the password again, Ember keeps it in memory for this chat only and never writes "
    "it into the chat history, the log, or the disk. It is forgotten when you sign out or Ember restarts. "
    "An SSH key is safer: turn on Investigate and click Make an SSH key, then put the public key "
    "on the other computer."
)
KEY_WARNING = (
    "Don't paste a private key into the chat. Ember removed it and did not save it. "
    "Turn on Investigate and use Make an SSH key, or open \"I already have a key\" and paste it there. "
    "That box saves the key encrypted. A password typed in the chat is not saved."
)


@dataclass(frozen=True)
class Offer:
    ssh_password: str = ""
    sudo_password: str = ""
    redacted: str = ""
    private_key: bool = False

    @property
    def found(self) -> bool:
        return bool(self.ssh_password or self.sudo_password)


@dataclass
class _Held:
    ssh_password: str = ""
    sudo_password: str = ""

    def __repr__(self) -> str:
        return f"_Held(ssh={bool(self.ssh_password)}, sudo={bool(self.sudo_password)})"


_LOCK = threading.Lock()
_HELD: OrderedDict[tuple[int, int], _Held] = OrderedDict()


def clear_all() -> None:
    """Drop every held password. Used by tests and process shutdown."""
    with _LOCK:
        _HELD.clear()


def drop_user(user_id: int) -> None:
    with _LOCK:
        for key in [k for k in _HELD if k[0] == user_id]:
            _HELD.pop(key, None)


def drop_chat(conv_id: int) -> None:
    with _LOCK:
        for key in [k for k in _HELD if k[1] == conv_id]:
            _HELD.pop(key, None)


def remember(user_id: int, conv_id: int, ssh_password: str, sudo_password: str) -> None:
    """Keep a password for this chat. Empty strings do not erase one already held."""
    if not ssh_password and not sudo_password:
        return
    with _LOCK:
        key = (user_id, conv_id)
        held = _HELD.get(key)
        if held is None:
            while len(_HELD) >= config.MAX_HELD_CHATS:
                _HELD.popitem(last=False)
            held = _Held()
            _HELD[key] = held
        else:
            _HELD.move_to_end(key)
        if ssh_password:
            held.ssh_password = ssh_password
        if sudo_password:
            held.sudo_password = sudo_password


def snapshot(user_id: int, conv_id: int) -> tuple[str, str]:
    """Return ``(ssh_password, sudo_password)``. Do not log the result."""
    with _LOCK:
        held = _HELD.get((user_id, conv_id))
        if held is None:
            return "", ""
        return held.ssh_password, held.sudo_password


def secret_values(ssh_password: str, sudo_password: str) -> list[str]:
    out: list[str] = []
    for secret in (ssh_password, sudo_password):
        if secret and secret not in out:
            out.append(secret)
    return out


def scrub(text: str, secrets: list[str]) -> str:
    """Replace held secrets. Short ones are removed only as whole words."""
    out = text
    known = sorted({s for s in secrets if s}, key=len, reverse=True)[:_MAX_SCRUB]
    for secret in (s for s in known if len(s) >= 4):
        out = out.replace(secret, "[redacted]")
    short = "|".join(re.escape(s) for s in known if len(s) < 4)
    return re.sub(rf"(?<!\w)(?:{short})(?!\w)", "[redacted]", out) if short else out


def contains_secret(text: str, secrets: list[str]) -> bool:
    for secret in secrets:
        if not secret:
            continue
        if len(secret) >= 4 and secret in text:
            return True
        if len(secret) < 4 and re.search(rf"(?<!\w){re.escape(secret)}(?!\w)", text):
            return True
    return False


def _clean(value: str) -> str:
    return value.strip("\"'`()[]{}.,;:")


def _usable(raw: str) -> str:
    text = _clean(raw)
    if not text or len(text) > config.MAX_PASSWORD or text.lower() in _SKIP:
        return ""
    if text.startswith("[") and text.endswith("]"):
        return ""
    return text


def _redact_keys(text: str) -> tuple[str, bool]:
    """Remove every complete private key, in one pass over the text."""
    pieces: list[str] = []
    pos = 0
    for start in _PEM_START.finditer(text):
        if start.start() < pos:
            continue  # inside the key just removed
        end = _PEM_END.search(text, start.end())
        if end is None:
            break
        pieces.extend((text[pos:start.start()], "[private key redacted]"))
        pos = end.end()
    pieces.append(text[pos:])
    return "".join(pieces), pos > 0


def scan(text: str) -> Offer:
    """Find password offers and private keys. The returned text has them removed."""
    redacted, had_key = _redact_keys(text or "")
    ssh = ""
    sudo = ""
    secrets: list[str] = []
    pieces: list[str] = []
    pos = 0
    for match in _OFFER.finditer(redacted):
        pieces.append(redacted[pos:match.start()])
        value = _usable(match.group("value"))
        if not value:
            pieces.append(match.group(0))
        else:
            pieces.append(f"{match.group('label')} is [redacted]")
            secrets.append(value)
            if match.group("label").lower().startswith("sudo"):
                sudo = value
            else:
                ssh = value
        pos = match.end()
    pieces.append(redacted[pos:])
    return Offer(ssh, sudo, scrub("".join(pieces), secrets), had_key)
