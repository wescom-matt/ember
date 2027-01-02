"""A chat that is talking to a device goes on talking to it.

"Can you see what it's doing right now?" was answered with the values from two minutes earlier, and "turn the volume
up to 5" brought a question about which device was meant, one message after reading the scanner.
"""

from __future__ import annotations

import logging
import re
import shlex
import sqlite3
import subprocess  # nosec B404  # only its error type
from dataclasses import dataclass

from ember import devmanual
from ember.config import Settings, load_settings
from ember.devmanual import Command, Manual

LOG = logging.getLogger("ember.devchat")
SHEET = "talk-to-device.md"
TURNS = 3  # the device counts as the subject for this many messages after the last talk
MAX_FITS = 3
MAX_ASKED = 300
_TALKED = re.compile(r"^\s*ember\s+device\s+(?:find|ask|send)\b")
_NOW = re.compile(
    r"\b(?:now|currently|at the moment|at this moment|still|again|live|any ?(?:one|body|thing))\b", re.IGNORECASE)
_IT = re.compile(r"\b(?:it|its|it's|scanner|radio|receiver|meter|counter|device|channel|frequency|station|tuned|"
                 r"talking|transmitting|hear\w*|receiv\w*)\b", re.IGNORECASE)
# "What channel is it on" asks for this moment too, without the word "now".
_ASKS = re.compile(
    r"^\W*(?:(?:ok|okay|and|so|now|hey|then|please)\W+)*(?:what|which|who|where|is|are|does|tell me|check|read|show|"
    r"can you (?:see|tell|check|hear))\b", re.IGNORECASE)
_STATE = re.compile(
    r"\b(?:doing|tuned|talking|transmitting|hearing|receiving|reading|showing|channel|frequency|station)\b",
    re.IGNORECASE)
# Words in so many of a manual's lines that they point at nothing.
_COMMON = frozenset({
    "about", "channel", "clear", "close", "command", "create", "current", "delete", "enter", "exit", "from",
    "global", "have", "index", "info", "information", "into", "jump", "list", "mode", "more", "name", "number",
    "open", "read", "send", "setting", "settings", "system", "that", "them", "then", "there", "this", "turn",
    "what", "when", "which", "will", "with", "work", "your",
})


@dataclass(frozen=True)
class Link:
    """The device a chat is talking to."""
    device: str
    on: str
    asks: tuple[str, ...] = ()  # what was asked and answered, as it was run, newest first


@dataclass(frozen=True)
class Carry:
    """What the next turn gets: a note for the model, and a command to run first."""
    note: str = ""
    again: str = ""


def _parts(command: str) -> tuple[str, str]:
    """(device, computer) of an `ember device` line, or empty."""
    try:
        words = shlex.split(command)
    except ValueError:
        return "", ""
    on = next((words[i + 1] for i, word in enumerate(words[:-1]) if word == "--on"), "")
    return (words[3] if len(words) > 3 and not words[3].startswith("-") else ""), on


def link(conn: sqlite3.Connection, conv_id: int) -> Link | None:
    """The device that answered in the last few turns of this chat, or None."""
    rows = conn.execute(
        "SELECT command FROM actions WHERE conversation_id = ? AND status = 'ran' AND exit_code = 0 "
        "AND command LIKE '%ember device %' AND after_message_id >= COALESCE((SELECT id FROM messages WHERE "
        "conversation_id = ? AND role = 'user' ORDER BY id DESC LIMIT 1 OFFSET ?), 0) ORDER BY id DESC LIMIT 20",
        (conv_id, conv_id, TURNS)).fetchall()
    lines = [str(row[0]) for row in rows if _TALKED.match(str(row[0]))]
    device, on = _parts(lines[0]) if lines else ("", "")
    if not device:
        return None
    asks = [line for line in lines if re.match(r"\s*ember\s+device\s+ask\b", line) and _parts(line) == (device, on)]
    return Link(device, on, tuple(asks))


def _fits(manual: Manual, question: str) -> list[Command]:
    """The manual's commands that are about a word in the question. "Volume" finds "Get/Set Volume Level Settings"."""
    words = {w for w in re.findall(r"[a-z]{4,}", question.lower()) if w not in _COMMON}
    scored = [(len(words & set(re.findall(r"[a-z]{4,}", c.says.lower()))), c) for c in manual.commands.values()]
    best = max((score for score, _c in scored), default=0)
    return [c for score, c in scored if score == best][:MAX_FITS] if best else []


def _live(manual: Manual, asks: tuple[str, ...]) -> str:
    """The newest question that was about what the device is doing, or "". Its version does not change by the minute."""
    for line in asks:
        codes = [word for word in shlex.split(line)[4:] if manual.named(word)]
        if any(devmanual.CHANGING.search(found.says) for code in codes if (found := manual.named(code))):
            return line
    return ""


def _how(manual: Manual, command: Command) -> str:
    """One command, with the forms the manual gives for it and what goes in them."""
    forms = devmanual.forms(manual, command)
    told = f"{command.text.strip('<>')} = {command.says}, with ember device {'ask' if command.reads else 'send'}"
    return f"{told}. {' '.join(forms)}" if forms else told


def carry(conn: sqlite3.Connection, settings: Settings, conv_id: int, question: str) -> Carry | None:
    """What the newest message means for the device this chat is talking to, or None when it is about something else."""
    held = link(conn, conv_id)
    if held is None or len(question) > MAX_ASKED:
        return None
    try:
        manual = devmanual.load(settings, held.device)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        LOG.warning("the manual for a device in this chat could not be read: %s", exc)
        return None
    fits = _fits(manual, question)
    asks = bool(_ASKS.search(question))
    present = bool(_IT.search(question) and (_NOW.search(question) or asks and _STATE.search(question)))
    if not fits and not _IT.search(question):
        return None
    note = (f"\nThis chat is talking to the {held.device} on {held.on or 'this computer'}. The message is about that "
            "device. What was read from it before may have changed since, so ask it again for anything it shows now.")
    if fits:
        note += " In its manual for this question: " + " | ".join(_how(manual, c) for c in fits) + "."
    again = ""
    if present and (asks or all(c.reads for c in fits)):  # finding it shows what it is doing, too
        again = _live(manual, held.asks) or f'ember device find "{held.device}" --on "{held.on or "local"}"'
    if len(fits) == 1 and fits[0].reads and not present:  # "what firmware version" got REV, and its "NG" as the answer
        again = f'ember device ask "{held.device}" "{fits[0].text.strip("<>")}" --on "{held.on or "local"}"'
    return Carry(note, again)


def at_its_computer(conn: sqlite3.Connection, conv_id: int, command: str, question: str) -> str:
    """The command for the computer on which the device answered in this chat.

    Asked to turn up a scanner that had just answered on Los Gatos, a 9B looked for it on the P1 and said it was not
    plugged in. A computer that the user names in the question stays.
    """
    held = link(conn, conv_id) if _TALKED.match(command) else None
    device, on = _parts(command) if held else ("", "")
    same = held and devmanual.model_of(device).replace("-", "") == devmanual.model_of(held.device).replace("-", "")
    if not held or not same or not held.on or on.casefold() in ("", held.on.casefold()):
        return command
    if on.casefold() in question.casefold():
        return command
    place = f'"{held.on}"'
    return re.sub(r"(\s--on(?:\s+|=))(?:\"[^\"]*\"|'[^']*'|\S+)", lambda m: m.group(1) + place, command, count=1)


_WILL_SEND = re.compile(
    r"\b(?:i will|i'll|i am going to|i'm going to|let me|now)\b[^.\n`]{0,60}\b(?:send|sending|set|setting|use|run)\b"
    r"[^.\n`]{0,60}`([A-Z]{2,4}(?:,[\w.,+ -]{1,60})?)`", re.IGNORECASE)


def promised(conn: sqlite3.Connection, conv_id: int, text: str) -> str:
    """The `ember device` command that a reply says it will run, when it only names the device's own code, or "".

    "I will send the command `VOL,5`. It needs your Approve" was all a 4B wrote, so there was nothing to approve.
    """
    said = _WILL_SEND.search(text)
    held = link(conn, conv_id) if said else None
    if not said or held is None or said.group(1) != said.group(1).upper():
        return ""
    try:
        known = devmanual.load(load_settings(), held.device).named(said.group(1).split(",")[0])
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        LOG.warning("a promised device command could not be looked up: %s", exc)
        return ""
    if known is None:
        return ""
    way = "ask" if known.reads and "," not in said.group(1) else "send"
    return f'ember device {way} "{held.device}" "{said.group(1)}" --on "{held.on or "local"}"'


# ---------- a reply about a device, held against what the device said ----------

_NUMBER = re.compile(r"(?<![\w.,-])\d{1,6}(?:\.\d{1,6})?(?![\w-]|\.\d)")
_CODE = re.compile(r"`([A-Z]{2,4})(?:,[^`\n]{0,60})?`")
MAX_STRANGE = 4


def _values(text: str) -> set[float]:
    return {float(n) for n in _NUMBER.findall(text)}


def made_up(reply: str, given: str, ran: list[str]) -> str:
    """A line under a reply that names a value or a command which came from nowhere, or "".

    given: everything the model was given this turn. ran: the commands of this turn.
    """
    device = next((_parts(line)[0] for line in reversed(ran) if _TALKED.match(line)), "")
    if not device:
        return ""
    real = _values(re.sub(r"[,;:/=<>()\[\]]", " ", given))
    strange = [n for n in dict.fromkeys(_NUMBER.findall(reply)) if (len(n) > 2) and float(n) not in real][:MAX_STRANGE]
    out = f"{', '.join(strange)} did not come from the {device}; do not rely on it. " if strange else ""
    codes = list(dict.fromkeys(_CODE.findall(reply)))
    if codes:
        try:
            known = devmanual.load(load_settings(), device)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            LOG.warning("commands in a reply could not be checked: %s", exc)
            return f"\n\n_(Ember: {out.strip()})_" if out else ""
        wrong = [code for code in codes if known.named(code) is None and code not in given][:MAX_STRANGE]
        out += f"{', '.join(wrong)} is not a command in the manual of the {device}." if wrong else ""
    return f"\n\n_(Ember: {out.strip()})_" if out else ""
