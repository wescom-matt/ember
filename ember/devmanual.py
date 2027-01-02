"""What the offline manuals say about talking to a device: its speeds, and which of its commands only read.

Nothing about any one radio is built in. The manuals on the shelf are read for it, so a device works when its command
list is there, with or without internet. A command counts as reading only when the manual itself says "Get" or
"Read" about it and nothing about setting, clearing or starting. Everything else needs the user.
"""

from __future__ import annotations

import re
import subprocess  # nosec B404  # fixed pdftotext command, no shell
from dataclasses import dataclass, field
from pathlib import Path

from ember import shelf
from ember.config import Settings
from ember.packs import PDFTOTEXT

READ_SEC = 30
MAX_MANUALS = 4
MAX_TEXT = 3_000_000
MAX_COMMANDS = 400
RATES = (9600, 115200, 57600, 38400, 19200, 4800)
_ALL_RATES = (1200, 2400, 4800, 9600, 14400, 19200, 28800, 38400, 57600, 115200, 230400, 460800, 921600)
_IS_ABOUT_TALKING = re.compile(r"protocol|command|remote|serial|\bcat\b|ci-v", re.IGNORECASE)
_RATE_LINE = re.compile(r"baud|\bbps\b|bit rate", re.IGNORECASE)
# "12. System Information    MDL    Get Model Info": a short code in capitals, and what it does.
_ROW = re.compile(r"(?:^|\s{2,}|\d\.\s+)([A-Z]{2,4})\s{2,}([A-Z][a-z]+(?:/[A-Z][a-z]+)?\b[^\n]{0,90})")
# "1. Get hardware model and version" and on the next line "Command:   <GETVER>>".
_ANGLE = re.compile(r"<[A-Z][A-Z0-9_]{2,24}>>")
_HEADING = re.compile(r"^\s*\d{1,3}\.\s*(\S[^\n]{4,110})$")
_READS = re.compile(r"^(?:get|gets|read|reads|request|query|report|reports)\b", re.IGNORECASE)
_CHANGES = re.compile(
    r"\b(?:set|sets|clear|delete|write|erase|reset|push|create|append|enter|exit|jump|go|change|lock|unlock|turn|"
    r"power (?:on|off)|reboot|factory|start|stop|update|upgrade|calibrat\w*|send|save|transmit|format|tune)\b",
    re.IGNORECASE)
_WHO = (re.compile(r"\bmodel\b", re.IGNORECASE), re.compile(r"\b(?:firmware|hardware|version)\b", re.IGNORECASE))


_SMALL = frozenset({"the", "get", "gets", "read", "reads", "and", "for", "what", "current", "its"})
MAX_SECTION = 60


# What a manual calls the things that are different a minute later.
CHANGING = re.compile(r"\b(?:current|status|reception|level|value|reading|data|temperature|voltage)\b", re.IGNORECASE)
_REFUSAL = re.compile(
    r"^\s*(?:\d{1,2}\)\s*)?([A-Z][^:\n]{4,70}?(?:error|invalid)[^:\n]{0,40}?)\s*:\s*([A-Z]{2,4})\[\\r\]", re.MULTILINE)
MAX_REFUSALS = 6


# "[FRQ], [BASEx] and [LIMIT_x] are frequency format. ... ex. 08510125 means 851.0125MHz"
_MEANS = re.compile(r"\b(\d{4,12})\s*(?:means|stands for|=)\s*(\d+(?:\.\d+)?)\s*([A-Za-z]{1,4})\b")
MAX_EXAMPLES = 8
MAX_PLACES = 9
LINES_BEFORE = 5  # the fields an example is about stand just above it


class ManualError(ValueError):
    """No manual that helps. The text says what to do about it."""


@dataclass(frozen=True)
class Command:
    """One command of a device, as its manual describes it."""
    text: str
    says: str
    reads: bool


@dataclass(frozen=True)
class Digits:
    """How a manual writes a value without its decimal point, from the manual's own example."""
    names: frozenset[str]
    width: int
    places: int
    unit: str

    def read(self, name: str, value: str) -> str:
        """"444.5250 MHz" for 04445250, or "" when this is not such a value."""
        if self.names.isdisjoint(name.split("/")) or len(value) != self.width or not value.isdigit():
            return ""
        whole, part = value[:self.width - self.places].lstrip("0") or "0", value[self.width - self.places:]
        return f"{whole}.{part} {self.unit}" if part else f"{whole} {self.unit}"


@dataclass
class Manual:
    """What the manuals of one device say about talking to it."""
    files: list[str] = field(default_factory=list)
    close: bool = True  # False: these are for a related model, not for this one
    rates: list[int] = field(default_factory=list)
    end: str = "\r"
    commands: dict[str, Command] = field(default_factory=dict)
    text: str = ""

    def live(self) -> list[Command]:
        """The reading commands about what the device is doing, not about what it is."""
        return [c for c in self.commands.values() if c.reads and CHANGING.search(c.says)]

    def refusals(self) -> dict[str, str]:
        """The answers that mean no, with the manual's reason: {"NG": "The command is invalid at the time"}."""
        return {code: " ".join(says.split()) for says, code in _REFUSAL.findall(self.text)[:MAX_REFUSALS]}

    def digits(self) -> list[Digits]:
        """The parts of answers that come without their decimal point.

        A scanner sent 04445250 for 444.5250 MHz, and a 4B told the user 44.4525 MHz.
        """
        out: list[Digits] = []
        for found in list(_MEANS.finditer(self.text))[:MAX_EXAMPLES]:
            sent, value, unit = found.groups()
            places = next((n for n in range(min(MAX_PLACES, len(sent) - 1) + 1)
                           if abs(int(sent) / 10 ** n - float(value)) < 1e-9), None)
            above = "\n".join(self.text[:found.start()].splitlines()[-LINES_BEFORE:])
            names = frozenset(_FIELD.findall(above))
            if places is not None and names:
                out.append(Digits(names, len(sent), places, unit))
        return out

    def empty(self, command: Command, answer: str) -> str:
        """Why an answer has nothing in it, in the manual's words, or "" when it says something."""
        code = command.text.strip("<>")
        if answer.strip().strip(",") != code or "," not in answer:
            return ""
        says = " ".join(" ".join(self.section(command)).split())
        why = re.search(rf"returns {re.escape(code)},{{2,}}(?:\[\\r\])?\s*"
                        r"((?:until|when|while|if|unless)\b[^.]{3,120})", says)
        return (f"{code} ({command.says}) came back empty: nothing to report at this moment."
                + (f" Its manual: it stays empty {why.group(1).strip()}." if why else ""))

    def named(self, said: str) -> Command | None:
        """The command somebody means by its code, with or without the marks around it, or by what it does."""
        key = re.sub(r"[<>\s]", "", said).upper()
        for command in self.commands.values():
            if command.text.strip("<>") == key:
                return command
        words = [w for w in re.findall(r"[a-z]{3,}", said.lower()) if w not in _SMALL]
        fits = [c for c in self.commands.values() if c.reads and words and all(w in c.says.lower() for w in words)]
        return fits[0] if len(fits) == 1 else None

    def section(self, command: Command) -> list[str]:
        """The manual's own lines about one command."""
        lines = self.text.splitlines()
        code = re.escape(command.text)
        starts = [i for i, line in enumerate(lines) if re.search(rf"<COMMAND\s+{code}>", line)]
        if not starts and command.text.startswith("<"):
            at = next((i for i, line in enumerate(lines) if command.text in line), 0)
            starts = [i for i in range(max(0, at - 6), at) if _HEADING.match(lines[i])]
        if not starts:
            return []
        out = [lines[starts[-1]]]
        for line in lines[starts[-1] + 1:starts[-1] + MAX_SECTION]:
            if "<COMMAND " in line or (command.text.startswith("<") and _HEADING.match(line)):
                break
            out.append(line)
        return out

    def who(self) -> list[Command]:
        """The commands that ask a device what it is, the one that gives the model first."""
        out: list[Command] = []
        for words in _WHO:
            out += [c for c in self.commands.values() if c.reads and words.search(c.says) and c not in out]
        return out[:2]


def model_of(device: str) -> str:
    """"BCD996XT" of "the Bearcat BCD996XT": the word with letters and digits in it, or the whole name."""
    words = [w for w in re.findall(r"[A-Za-z0-9-]+", device or "") if re.search(r"\d", w) and re.search(r"[A-Za-z]", w)]
    return max(words, key=len) if words else " ".join((device or "").split())


def _files(settings: Settings, model: str) -> tuple[list[Path], bool]:
    """The manuals for a model, and whether they are for that very model and not for its family."""
    every = [p for p in shelf.files_in(settings.shelf_dir) if p.suffix.lower() == ".pdf"]
    own = [p for p in every if shelf.matches(model, p.name)]
    talks = [p for p in own if _IS_ABOUT_TALKING.search(p.name.replace("_", " "))]
    if talks:
        return talks[:MAX_MANUALS], True
    letters = re.match(r"[A-Za-z]{3,}", model)
    family = [p for p in every if letters and shelf.matches(letters.group(0), p.name)
              and _IS_ABOUT_TALKING.search(p.name.replace("_", " "))]
    return (family[:MAX_MANUALS], False) if family else (own[:MAX_MANUALS], True)


def _text(path: Path) -> str:
    done = subprocess.run([PDFTOTEXT, "-layout", str(path), "-"],  # noqa: S603  # nosec B603
                          capture_output=True, timeout=READ_SEC, check=False)
    return done.stdout.decode("utf-8", "replace")[:MAX_TEXT]


def _only_reads(says: str) -> bool:
    return bool(_READS.match(says)) and not _CHANGES.search(says)


def _add(found: dict[str, Command], text: str, says: str) -> None:
    """Two lines about one command have to agree before it counts as reading."""
    says = " ".join(re.sub(r"\s{3,}\S{1,3}\s*$", "", says).split())
    old = found.get(text)
    if old is None and len(found) < MAX_COMMANDS:
        found[text] = Command(text, says, _only_reads(says))
    elif old is not None and old.reads and not _only_reads(says):
        found[text] = Command(text, f"{old.says}; also: {says}", False)


def commands_in(text: str) -> dict[str, Command]:
    """Every command that a manual lists with a description."""
    found: dict[str, Command] = {}
    heading = ""
    for line in text.splitlines():
        for code in _ANGLE.findall(line):
            _add(found, code, heading)
        title = _HEADING.match(line)
        if title and not _ROW.search(line):
            heading = title.group(1).strip()
        for code, says in _ROW.findall(line):
            _add(found, code, says)
    return found


def rates_in(text: str) -> list[int]:
    """The speeds a manual names, the usual ones first."""
    lines = text.splitlines()
    near = " ".join(" ".join(lines[i:i + 2]) for i, line in enumerate(lines) if _RATE_LINE.search(line))
    named = {int(n) for n in re.findall(r"(?<![\d.])\d{4,6}(?![\d.])", near)} & set(_ALL_RATES)
    return [r for r in RATES if r in named] + sorted(named - set(RATES), reverse=True)


def _end_in(text: str, commands: dict[str, Command]) -> str:
    if commands and all(code.startswith("<") for code in commands):
        return ""  # "<GETVER>>" carries its own end
    if re.search(r"semicolon|terminator\s*\(?;", text, re.IGNORECASE) and "[\\r]" not in text:
        return ";"
    return "\r"


def load(settings: Settings, device: str) -> Manual:
    """Everything the shelf has on talking to a device."""
    model = model_of(device)
    if len(model) < 3:
        raise ManualError("Say which device it is, by its model, for example BCD996XT.")
    paths, close = _files(settings, model)
    out = Manual([p.name for p in paths], close)
    whole = "\n".join(_text(p) for p in paths)
    out.commands = commands_in(whole)
    out.rates = rates_in(whole) or list(RATES)
    out.end = _end_in(whole, out.commands)
    out.text = whole
    if not out.who() and not re.search(r"\d", model):
        raise ManualError(f"'{device}' does not say which model it is. Ask the user for the maker and the model; they "
                          "are printed on the front or on the label.")
    if not out.who():
        have = f" It has {', '.join(out.files)}, but Ember finds no list of commands in it." if out.files else ""
        raise ManualError(f"The offline library has no command list for {model}.{have} Look for its serial or remote "
                          f"command manual with: ember library find {model}")
    return out


# ---------- what an answer means ----------

_FIELD = re.compile(r"\[([^\]\n]{1,40})\]")
_MAX_LABELS = 40


def _template(section: list[str], code: str) -> list[str]:
    """The names of the parts of an answer: "GLG,[FRQ/TGID],[MOD],..." gives ["FRQ/TGID", "MOD", ...]."""
    for at, line in enumerate(section):
        found = re.search(rf"\b{re.escape(code)},(?=\[(?!\\r))", line)
        if not found:
            continue
        whole = line[found.end():].strip()
        for more in section[at + 1:at + 6]:
            if "[\\r]" in whole:
                break
            whole += more.strip()
        return [name for name in _FIELD.findall(whole.split("[\\r]")[0])][:_MAX_LABELS]
    return []


def _which(label: str, name: str, value: str, digits: list[Digits]) -> str:
    """"TGID" or "Frequency" for a part that may hold either, "[FRQ/TGID] : Frequency or TGID".

    A 4B told the user that the scanner was "tuned to frequency 46969", a talk group. A frequency has its point.
    """
    names, labels = name.split("/"), label.split(" or ")
    written = frozenset(n for how in digits for n in how.names)
    if len(names) != 2 or len(labels) != 2 or len(written & set(names)) != 1:
        return label
    at = 0 if names[0] in written else 1
    return labels[at if "." in value or " " in value else 1 - at].strip()


def _meaning(section: list[str], name: str, value: str, digits: list[Digits]) -> str:
    """"Squelch Status: 1 (OPEN)" for the part called SQL."""
    value = next((read for how in digits if (read := how.read(name, value))), value)
    line = next((text for text in section if re.match(rf"\s*\[{re.escape(name)}\]\s*:", text)), "")
    says = line.split(":", 1)[1].strip() if line else name
    label = _which(re.split(r"\s{2,}|\s*\(", says)[0] or name, name, value, digits)
    choice = re.search(rf"[(/]\s*{re.escape(value)}\s*:\s*([^/)]{{1,40}})", says) if value else None
    return f"{label}: {value}" + (f" ({choice.group(1).strip()})" if choice else "")


def forms(manual: Manual, command: Command) -> list[str]:
    """How a command is written, by the manual: "VOL,[LEVEL]" and "[LEVEL]: Volume Level ( 0 - 29 )"."""
    section = manual.section(command)
    answers = re.compile(r"radio\s*\S+\s*controller", re.IGNORECASE)
    back = next((i for i, line in enumerate(section) if answers.search(line)), 0)
    form = re.compile(rf"\b{re.escape(command.text)}(?:,\[[^\]\\]+\])*(?=\[\\r)")
    written = [found.group(0) for line in section[:back] for found in form.finditer(line)]
    names = {name for text in written for name in _FIELD.findall(text)}
    said = [" ".join(line.split()) for line in section
            if (found := re.match(r"\s*\[([^\]]+)\]\s*:", line)) and found.group(1) in names]
    return ([f"Written as: {' or '.join(dict.fromkeys(written))}."] if written else []) + said[:6]


def explain(manual: Manual, command: Command, answer: str) -> list[str]:
    """Each part of an answer with the manual's name for it, or [] when the two do not fit together."""
    section = manual.section(command)
    names = _template(section, command.text)
    parts = answer.strip().split(",")
    if not names or parts[0] != command.text or len(parts) - 1 != len(names):
        return []
    pairs = zip(names, parts[1:], strict=True)
    digits = manual.digits()
    return [_meaning(section, name, value.strip(), digits) for name, value in pairs if value.strip()]
