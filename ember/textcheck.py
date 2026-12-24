"""Bound and clean chat text at the HTTP trust boundary."""

from __future__ import annotations

import unicodedata

from ember import config

# Keep tab/newline; drop other C0 controls, DEL, and Unicode format marks.
_KEEP = frozenset({"\t", "\n"})
MAX_IDENTICAL_RUN = 400


def clean_message(raw: object, allow_empty: bool = False, limit: int = config.MAX_MESSAGE_CHARS) -> str:
    """Return a safe chat message or raise ValueError with a user-facing reason."""
    if not isinstance(raw, str):
        raise ValueError("message must be text")
    if len(raw) > limit:
        raise ValueError("message is too long")
    cleaned = _strip_controls(raw).strip()
    if not cleaned:
        if allow_empty:
            return ""
        raise ValueError("type a message first")
    if _longest_run(cleaned) > MAX_IDENTICAL_RUN:
        raise ValueError("message looks like repeated spam; shorten it")
    return cleaned


def gist(text: str) -> str:
    """Both ends of a very long message. The question is nearly always at one of them.

    Lookups, sums and safety checks read this. The model still gets the whole message.
    """
    half = config.MAX_MESSAGE_CHARS // 2
    return text if len(text) <= 2 * half else f"{text[:half]}\n{text[-half:]}"


def _strip_controls(text: str) -> str:
    out: list[str] = []
    for ch in text[: config.MAX_LONG_MESSAGE_CHARS]:
        if ch in _KEEP:
            out.append(ch)
            continue
        cat = unicodedata.category(ch)
        if cat in ("Cc", "Cf", "Cs", "Co", "Cn"):
            continue
        out.append(ch)
    return "".join(out)


def _longest_run(text: str) -> int:
    best = 1
    run = 1
    prev = ""
    for ch in text[: config.MAX_LONG_MESSAGE_CHARS]:
        if ch == prev:
            run += 1
            if run > best:
                best = run
        else:
            run = 1
            prev = ch
    return best
