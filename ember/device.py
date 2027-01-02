"""`ember device`: find a device on a serial port, ask it things, and send it commands.

It works for any device whose command list is in the offline library. Ember reads the manual, finds the port and the
speed, and lets the device say what it is before anything else. Asking is free, because only commands that the manual
says read something are let through. Everything else goes through `send`, which waits for the user's Approve button.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path

from ember import devmanual, devtalk, hostpick, ports, targets
from ember.config import Settings
from ember.db import connect
from ember.devmanual import Command, Manual
from ember.devtalk import TalkError
from ember.exec_cmd import run_plain
from ember.runner import RunResult, TargetSpec
from ember.vault import Vault

LOG = logging.getLogger("ember.device")
MAX_ASKS = 5
MAX_SHOWN = 30
MAX_EXCERPT = 24
MIN_STEM = 6  # "frequencies" and "frequency"
MAX_KNOWN = 50
MAX_LIVE = 5


@dataclass(frozen=True)
class Place:
    """Where a device was found."""
    port: str
    rate: int
    said: str


@dataclass(frozen=True)
class Box:
    """One computer, and how to run something on it."""
    spec: TargetSpec
    run: devtalk.Run


def box(settings: Settings, on: str) -> Box:
    """The computer with this name, over the login Ember has for it."""
    with connect(settings.db_path) as conn:
        target_id = hostpick.resolve_on(conn, on or "local", 0, {})
        if target_id <= 0:
            spec, secret = hostpick.implicit_local(), None
        else:
            spec, secret = targets.resolve(conn, Vault(settings.secret_key_file), target_id)

    def run(command: str, timeout_sec: int) -> RunResult:
        return run_plain(spec, secret, command, timeout_sec)

    return Box(spec, run)


_ITS_LINE = re.compile(r"\s*ember\s+device\s+(?:ports|find|ask|send)\b[^;&|<>`$\n]*$")
_ON = re.compile(r"\s--on(?:\s+|=)(\"[^\"]*\"|'[^']*'|\S+)")


def with_computer(command: str, wanted: int, known: list[dict[str, object]]) -> str:
    """The command with --on and a name that Ember knows, for the computer the call was meant for."""
    if not _ITS_LINE.match(command):
        return command
    names = {str(item["name"]).casefold() for item in known} | {str(item["id"]) for item in known}
    said = _ON.search(command)
    if said and said.group(1).strip("\"'").casefold() in names | {"local", "p1"}:
        return command
    name = next((str(item["name"]) for item in known if int(str(item["id"])) == wanted), "")
    if not name or wanted <= 0:
        return command
    bare = command[:said.start()] + command[said.end():] if said else command
    return f'{bare.rstrip()} --on "{name}"'


# ---------- where each device was last time ----------

def _book(settings: Settings) -> Path:
    return settings.data_dir / "devices.json"


def _known(settings: Settings) -> dict[str, dict[str, object]]:
    try:
        held = json.loads(_book(settings).read_text("utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        LOG.warning("the list of devices could not be read, so they are looked for again: %s", exc)
        return {}
    return held if isinstance(held, dict) else {}


def _remember(settings: Settings, key: str, place: Place) -> None:
    held = dict(list(_known(settings).items())[-MAX_KNOWN:])
    held[key] = {"port": place.port, "rate": place.rate}
    spare = _book(settings).with_suffix(".new")
    spare.write_text(json.dumps(held, indent=1), "utf-8")
    spare.replace(_book(settings))


# ---------- ports ----------

def _ports(here: Box) -> dict[str, str]:
    """Each port with a USB device on it, and the name that device gives itself, or ""."""
    found = ports.every(devtalk.listing(here.spec, here.run))
    return {port if port.startswith("COM") else f"/dev/{port}": name for port, name in found.items()}


def show_ports(here: Box) -> list[str]:
    found = _ports(here)
    if not found:
        return [f"{here.spec.name} has no USB device with a serial port. Is the cable plugged in there?"]
    return [f"{port}: its own ID names it {name}." if name else
            f"{port}: a USB-to-serial cable; its ID does not say what is connected to it."
            for port, name in found.items()]


def _which_ports(here: Box) -> str:
    """The ports that an unknown device can be on, apart from those that say they are something else."""
    found = _ports(here)
    nameless = [port for port, name in found.items() if not name]
    other = [f"{port} ({name})" for port, name in found.items() if name]
    return (f"On {here.spec.name} it can be on: {', '.join(nameless) or 'no port'}."
            + (f" These are other devices: {', '.join(other)}." if other else ""))


# ---------- finding it ----------

def _candidates(here: Box, device: str, port: str, any_port: bool, before: str) -> list[str]:
    """The ports worth trying. A port that names itself another device is never one of them.

    before: where the device was last time. It is asked there first, also when there are several cables.
    """
    found = _ports(here)
    if port:
        real = next((p for p in found if p.casefold() in (port.casefold(), f"/dev/{port}".casefold())), "")
        if not real:
            raise TalkError(f"{port} is not in the list. {' '.join(show_ports(here))}")
        if found[real] and not ports.same_model(found[real], device):
            raise TalkError(f"{real} is another device: its own ID names it {found[real]}. Nothing was sent to it.")
        return [real]
    own = [p for p, name in found.items() if name and ports.same_model(name, device)]
    nameless = [p for p, name in found.items() if not name]
    if before in (own or nameless) and not any_port:
        return [before]
    if own or len(nameless) == 1 or (nameless and any_port):
        return own or nameless
    if not nameless:
        raise TalkError(f"No port on {here.spec.name} can be the {device}. {' '.join(show_ports(here))}")
    raise TalkError(
        f"{here.spec.name} has {len(nameless)} cables that do not say what is connected: {', '.join(nameless)}. "
        "To try each of them with the question which model it is, run the same command with --any-port. "
        "That waits for the user's Approve button, because one of them may be another device.")


def _try(here: Box, manual: Manual, device: str, port: str, rates: list[int], more: list[Command | str],
         ) -> tuple[Place | None, list[devtalk.Answer]]:
    """Ask the device on a port what it is, and only when it is the wanted one, go on with the rest."""
    who = manual.who()[0]
    lead = [""] if manual.end else []  # ends whatever a wrong speed left half written
    texts = [*lead, who.text, *(c if isinstance(c, str) else c.text for c in more)]
    talk = devtalk.Talk(port, rates, [t + manual.end for t in texts], len(lead), devmanual.model_of(device))
    answers = devtalk.hold(here.spec, here.run, talk)
    told = [a for a in answers if a.at == len(lead)]
    last = told[-1] if told else None
    if last and devtalk.plain(talk.want) in devtalk.plain(last.text):
        rest = [a for a in answers if a.rate == last.rate and a.at > len(lead)]
        return Place(port, last.rate, devtalk.shown(last.text)), rest
    other = next((a for a in told if devtalk.readable(a.text) and "ERR" not in a.text), None)
    if other:
        raise TalkError(f"Something else answered on {port} at {other.rate} baud. Asked which model it is, it said: "
                        f"{devtalk.shown(other.text)[:120]}. That is not a {talk.want}, so nothing more was sent.")
    return None, answers


def _reach(settings: Settings, here: Box, manual: Manual, device: str, more: list[Command | str],
           port: str = "", any_port: bool = False) -> tuple[Place, list[devtalk.Answer]]:
    """The device and its answers, at its old place when it is still there."""
    key = f"{here.spec.name}|{devtalk.plain(devmanual.model_of(device))}"
    old = _known(settings).get(key, {})
    first = str(old.get("port", ""))
    rate = int(str(old.get("rate", 0)))
    worth = _candidates(here, device, port, any_port, first)
    rates = [rate, *(r for r in manual.rates if r != rate)] if rate else manual.rates
    heard = []
    for one in worth[:ports.MAX_PORTS]:
        place, answers = _try(here, manual, device, one, rates, more)
        if place:
            _remember(settings, key, place)
            return place, answers
        heard.append(f"{one} ({'only noise' if any(a.text.strip() for a in answers) else 'silence'})")
    who = manual.who()[0].text
    raise TalkError(
        f"The {device} did not answer. Tried: {', '.join(heard)}, with {who} at {', '.join(map(str, rates))} baud. The "
        "cable is connected to the computer, so check that the device is switched on, that the cable sits in its "
        "serial or remote port, and that the speed in its menu is one of these.")


def _about(manual: Manual, device: str) -> list[str]:
    if manual.close:
        return []
    return [f"Note: the library has no command manual for {device} itself. This one is for its family: "
            f"{', '.join(manual.files)}."]


def _found(here: Box, device: str, place: Place) -> str:
    return (f"The {device} is on {here.spec.name}, port {place.port}, {place.rate} baud. Asked which model it is, it "
            f"answered: {place.said}")


def _shows_now(manual: Manual, live: list[Command], answers: list[devtalk.Answer]) -> list[str]:
    """What the device is doing, from the answer that says the most about it.

    Told only that the scanner was found, a 4B answered "it is tuned to talk group 1680", a number from nowhere.
    """
    told = [(devmanual.explain(manual, command, devtalk.shown(answer.text)), command)
            for command, answer in zip(live, answers, strict=False)]
    empty = [line for command, answer in zip(live, answers, strict=False)
             if (line := manual.empty(command, devtalk.shown(answer.text)))]
    empty = [line for line in empty if "Its manual:" in line][:1] or empty[:1]  # the one that says why
    parts, command = max(told, key=lambda one: len(one[0]), default=([], None))
    if command is None or not parts:
        return empty or ["Nothing else was read from it yet, so its values are not known. Ask for them."]
    head = f"What it shows now ({command.text.strip('<>')}, {command.says}):"
    return [*empty, head, *(f"  {part}" for part in parts)]


def find(settings: Settings, device: str, on: str, port: str = "", any_port: bool = False) -> list[str]:
    """Where a device is, proven by its own answer."""
    here = box(settings, on)
    try:
        manual = devmanual.load(settings, device)
    except devmanual.ManualError as exc:
        raise TalkError(f"{exc} {_which_ports(here)}") from exc
    live = manual.live()[:MAX_LIVE]
    place, answers = _reach(settings, here, manual, device, list(live), port, any_port)
    reads = [c for c in manual.commands.values() if c.reads and c not in manual.who()]
    return [_found(here, device, place), *_about(manual, device),
            *_shows_now(manual, live, answers),
            "Connected. It can be asked now with: "
            f'ember device ask "{device}" COMMAND --on "{here.spec.name}"',
            "Commands that only read: " + "; ".join(f"{c.text.strip('<>')} = {c.says}" for c in reads[:MAX_SHOWN])]


# ---------- asking and sending ----------

def _nearest(every: list[Command], words: list[str]) -> list[Command]:
    """The commands that say at least one of the words, those that change something first: the user wants to do it."""
    stems = [w[:MIN_STEM] if len(w) > MIN_STEM else w for w in words]
    scored = [(sum(stem in f"{c.text} {c.says}".lower() for stem in stems), c) for c in every]
    fits = sorted((one for one in scored if one[0]), key=lambda one: (-one[0], one[1].reads))
    return [c for _score, c in fits[:MAX_SHOWN]]


def commands(settings: Settings, device: str, about: str = "") -> list[str]:
    """The commands in the manual: what they do, and which of them only read."""
    manual = devmanual.load(settings, device)
    words = [w for w in re.findall(r"[a-z0-9]{3,}", about.lower()) if w not in ("the", "and", "for")]
    every = list(manual.commands.values())
    fits = [c for c in every if all(w in f"{c.text} {c.says} {' '.join(manual.section(c))}".lower() for w in words)]
    plainly = [c for c in fits if all(w in f"{c.text} {c.says}".lower() for w in words)]
    fits = sorted(plainly or fits, key=lambda c: not c.reads)
    nearest = [] if fits else _nearest(every, words)
    if nearest:  # "add frequency" is "Append Channel / Trunk Frequency" in the manual
        return [f"No command of the {device} says all of '{about}'. The nearest in {', '.join(manual.files)}:",
                *(f"{c.text.strip('<>')} = {c.says} [{'ask' if c.reads else 'send, needs Approve'}]" for c in nearest),
                "See how one is written by naming it after the device."]
    if not fits:
        return [f"No command of the {device} is about {about}. Leave those words out to see all {len(every)}."]
    out = [f"From {', '.join(manual.files)}:", *_about(manual, device)]
    out += [f"{c.text.strip('<>')} = {c.says} [{'ask' if c.reads else 'send, needs Approve'}]"
            for c in fits[:MAX_SHOWN]]
    if len(fits) > MAX_SHOWN:
        out.append(f"… and {len(fits) - MAX_SHOWN} more. Put a word after the device to narrow it down.")
    if len(fits) <= 2:
        for command in fits:
            out += [line.rstrip() for line in manual.section(command)[:MAX_EXCERPT] if line.strip()]
    return out


def _readers(manual: Manual, device: str, asked: list[str]) -> list[Command]:
    """The commands to ask with. One that the manual does not call reading stops here."""
    out = []
    for said in asked[:MAX_ASKS]:
        command = manual.named(said)
        if command is None:
            raise TalkError(f"'{said[:60]}' is not a command in the manual of the {device}. Nothing was sent. "
                            f'Look with: ember device commands "{device}" WORD')
        if not command.reads:
            raise TalkError(f"{command.text} is not only for reading: the manual says \"{command.says}\". Nothing was "
                            f'sent. If the user wants that: ember device send "{device}" "{command.text.strip("<>")}"')
        out.append(command)
    return out


def _told(manual: Manual, command: Command, answer: str) -> list[str]:
    """One answer, with the manual's words for its parts."""
    text = devtalk.shown(answer)
    if not text:
        return [f"{command.text.strip('<>')} ({command.says}): no answer."]
    no = manual.refusals().get(text.split(",")[-1].strip()) if text.count(",") <= 1 else None
    if no:
        return [f"{command.text.strip('<>')} ({command.says}) was refused by the device: {text}. In its manual that "
                f"means: {no}. This is not a value. Ask with another command."]
    empty = manual.empty(command, text)
    if empty:
        return [empty]
    parts = devmanual.explain(manual, command, text)
    if parts:  # the named parts only: a model reads 04445250 in the raw answer as 44.4525
        return [f"{command.text.strip('<>')} ({command.says}) answered:", *(f"  {part}" for part in parts)]
    out = [f"{command.text.strip('<>')} ({command.says}) answered: {text}"]
    lines = [line.rstrip() for line in manual.section(command) if line.strip()][:MAX_EXCERPT]
    return out + (["  What the manual says about it:", *(f"  {line.strip()}" for line in lines)] if lines else [])


def ask(settings: Settings, device: str, asked: list[str], on: str, port: str = "") -> list[str]:
    """Ask a device something. Only what the manual says is reading goes out."""
    manual = devmanual.load(settings, device)
    wanted = _readers(manual, device, asked)
    here = box(settings, on)
    place, answers = _reach(settings, here, manual, device, list(wanted), port)
    out = [_found(here, device, place), *_about(manual, device)]
    for command, answer in zip(wanted, answers, strict=False):
        out += _told(manual, command, answer.text)
    return out


def send(settings: Settings, device: str, texts: list[str], on: str, port: str = "") -> list[str]:
    """Send exactly these texts. The classifier has put them before the user first."""
    manual = devmanual.load(settings, device)
    exact: list[Command | str] = []
    for text in texts[:MAX_ASKS]:
        known = manual.named(text) if "," not in text else None
        exact.append(known.text if known and known.text.strip("<>") == text.strip("<>").upper() else text)
    here = box(settings, on)
    place, answers = _reach(settings, here, manual, device, exact, port)
    out = [_found(here, device, place), *_about(manual, device)]
    return out + [f"Sent {text}. It answered: {devtalk.shown(answer.text) or 'nothing'}"
                  for text, answer in zip(exact, answers, strict=False)]
