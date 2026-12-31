"""The computers saved in Ember, by name: a short list for the model, and "can you reach Mint?" without the model."""

from __future__ import annotations

import re
import sqlite3
from typing import Any

from ember import hostpick
from ember.followup import FILE_MARK, about_computers

MAX_CHECKED = 6
LOCAL_NAMES = ("p1", "thinkpad p1", "the p1")
_KIND = r"(?:machine|computer|box|laptop|pc|server|host|one)"
_THE = r"(?:the |my |our |that )?"
_WHO = rf"{_THE}@(?: {_KIND})?(?:(?:,| and| or|, and|, or) {_THE}@(?: {_KIND})?){{0,5}}"
_POLITE = r"(?:(?:hey|ok|okay|so|and|now|please|ember|yes|no)[ ,]+){0,3}"
_LATER = r"(?: (?:now|again|right now|today|from here|please|at all|for me|ok|okay|yet|still|time))*"
_REACH = re.compile(
    rf"{_POLITE}(?:(?:can|could|do|did|are|will) (?:you|we|ember) )?(?:still |please |try to |able to |to |even )*"
    rf"(?:reach|connect to|connect with|ping|log ?in ?to|log on to|get into|talk to|ssh (?:to|into|in to)|access)"
    rf" {_WHO}{_LATER}")
_SEE = re.compile(rf"{_POLITE}(?:can|do) (?:you|we) (?:still )?(?:see|find) {_THE}@ {_KIND}{_LATER}")
_UP = re.compile(rf"{_POLITE}(?:check (?:if|whether|that) )?(?:is |are |if )?{_WHO}(?: is| are)?(?: still)? "
                 rf"(?:up(?: and running)?|online|on ?line|reachable|alive|awake|running|down|offline|responding|"
                 rf"connected|there){_LATER}")
_NEXT = re.compile(rf"{_POLITE}(?:(?:how|what) about|and|now|then|try|or)? ?{_WHO}{_LATER}")
_ALL = re.compile(
    rf"{_POLITE}(?:(?:which|what) (?:machines|computers|hosts|servers) "
    rf"(?:can (?:you|we) (?:reach|see|connect to|access)|are (?:up|online|on|reachable|running))|"
    rf"(?:can you )?(?:reach|ping|check|connect to)(?: all)?(?: of)? "
    rf"(?:the|my|our|all|every)(?: (?:the|my|our))? (?:machines?|computers?|hosts?|servers?)){_LATER}")


def _pattern(name: str) -> re.Pattern[str]:
    words = [re.escape(w) for w in re.split(r"[ _.-]+", name.lower()) if w]
    return re.compile(r"(?<![\w-])" + r"[ _.-]?".join(words) + r"(?![\w-])")


def _names(item: dict[str, Any]) -> list[str]:
    names = [str(item["name"])]
    return [*names, *LOCAL_NAMES] if item["kind"] == "local" else names


def _marked(text: str, items: list[dict[str, Any]]) -> tuple[str, list[int]]:
    """The text in small letters with every saved name as @, and which computers they were, in order."""
    low = " ".join((text or "").partition(FILE_MARK)[0].lower().split()).strip(" ?.!,")
    found: list[tuple[int, int]] = []
    for item in items:
        for name in sorted(_names(item), key=len, reverse=True):
            spot = _pattern(name).search(low) if name != hostpick.LOCAL_LABEL else None
            if spot:
                found.append((spot.start(), int(item["id"])))
                low = low[:spot.start()] + "@" + "\x00" * (spot.end() - spot.start() - 1) + low[spot.end():]
                break
    return low.replace("\x00", ""), [target_id for _at, target_id in sorted(found)]


def named(conn: sqlite3.Connection, text: str) -> list[int]:
    """The ids of the saved computers a message names. Mint in "peppermint" is not one."""
    return _marked(text, hostpick.command_targets(conn))[1]


def _asks_reach(low: str) -> bool:
    return any(p.fullmatch(low) for p in (_REACH, _SEE, _UP))


def to_check(conn: sqlite3.Connection, question: str, earlier: list[str]) -> list[int]:
    """Which computers a message asks Ember to reach. earlier: the user's messages before it, newest first."""
    items = hostpick.command_targets(conn)
    low, ids = _marked(question, items)
    if _ALL.fullmatch(low):
        return [int(i["id"]) for i in items][:MAX_CHECKED]
    if not ids:
        return []
    follows = False
    if _NEXT.fullmatch(low):  # "how about Los Gatos?" right after asking about Mint
        for older in earlier:
            before = _marked(older, items)[0]
            follows = _asks_reach(before) or bool(_ALL.fullmatch(before))
            if follows or not _NEXT.fullmatch(before):
                break
    return ids[:MAX_CHECKED] if follows or _asks_reach(low) else []


def is_about_one(conn: sqlite3.Connection, question: str) -> bool:
    """A question about a saved computer, for which library pages only get in the way."""
    return bool(named(conn, question)) and about_computers(question)


def sheet(conn: sqlite3.Connection, picked_id: int) -> str:
    """The list of computers for the model's instructions."""
    lines = []
    for item in hostpick.command_targets(conn):
        shell = "Windows, PowerShell" if item["os"] == "windows" else "Linux, bash"
        where = "this computer; Ember, Ollama and the library run here" if item["kind"] == "local" else item["host"]
        picked = " (picked for this chat)" if int(item["id"]) == picked_id else ""
        lines.append(f"- {item['label']}{picked}: {where}; {shell}")
    return "\n".join(lines)


def names(conn: sqlite3.Connection) -> str:
    """The names to choose from in a tool call."""
    return ", ".join(str(i["label"]) for i in hostpick.command_targets(conn))


def result_line(name: str, host: str, local: bool, answered: bool, error: str, took_ms: int) -> str:
    """What Ember says about one computer it tried."""
    if local:
        return f"**{name}** is the computer I run on, so yes."
    where = f"**{name}** ({host})"
    if answered:
        return f"Yes, I can reach {where}. I logged in and it answered in {max(took_ms, 100) / 1000:.1f} seconds."
    if "login failed" in error:
        return f"{where} is there, but I can't log in: {error}."
    if "no credential" in error:
        return f"I have no login saved for {where}, so I can't check it. An admin can add one."
    if error.startswith("refused"):
        return f"I did not log in to {where}. {error[:1].upper()}{error[1:]}"
    return f"No, I can't reach {where}. Check that it is switched on and on the house network. ({error or 'no answer'})"
