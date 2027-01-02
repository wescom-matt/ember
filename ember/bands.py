"""Which frequencies a radio service is really on, and putting a reply right that says otherwise.

Asked how neighbors can talk when the phones are out, a 4B put GMRS on 144.390 MHz, which is a ham data channel.
Somebody would have called into silence. The numbers below are from the FCC rules in Ember's radio library
(47 CFR 95 and 97, read 2026-11-25) and the National Weather Service. Check them there again after an edit.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Service:
    name: str  # as Ember writes it
    called: str  # how people write it, as a pattern
    on: tuple[tuple[float, float], ...]  # MHz, each channel or band from and to
    says: str
    source: str


def _channels(*mhz: float) -> tuple[tuple[float, float], ...]:
    return tuple((f, f) for f in mhz)


_MAIN = tuple(round(462.55 + 0.025 * n, 4) for n in range(8))
_BETWEEN = tuple(round(462.5625 + 0.025 * n, 4) for n in range(7))
_HIGH = tuple(round(f + 5, 4) for f in _BETWEEN)
_INPUTS = tuple(round(f + 5, 4) for f in _MAIN)

SERVICES: tuple[Service, ...] = (
    Service("GMRS", r"\bg[mr]{2}s\b|\bgeneral mobile radio\b", _channels(*_MAIN, *_BETWEEN, *_HIGH, *_INPUTS),
            "GMRS (General Mobile Radio Service): channels 1-7 are 462.5625 to 462.7125 MHz (up to 5 watts), 8-14 are "
            "467.5625 to 467.7125 MHz (handhelds, half a watt), 15-22 are 462.5500 to 462.7250 MHz (up to 50 watts, "
            "the ones for distance). Repeaters listen 5 MHz higher, on 467.5500 to 467.7250 MHz. Channels 1-22 are "
            "the same on GMRS and FRS radios, so the two can talk to each other",
            "47 CFR 95.1763 and 95.1767"),
    Service("FRS", r"\bfrs\b|\bfmrs?\b|\bfamily radio\b", _channels(*_MAIN, *_BETWEEN, *_HIGH),
            "FRS (Family Radio Service, the small store-bought walkie-talkies): channels 1-7 are 462.5625 to 462.7125 "
            "MHz, 8-14 are 467.5625 to 467.7125 MHz, 15-22 are 462.5500 to 462.7250 MHz. Up to 2 watts, and half a "
            "watt on 8-14",
            "47 CFR 95.563 and 95.567"),
    Service("MURS", r"\bmurs\b", _channels(151.82, 151.88, 151.94, 154.57, 154.6),
            "MURS: 151.820, 151.880, 151.940, 154.570 and 154.600 MHz, up to 2 watts", "47 CFR 95.2763 and 95.2767"),
    Service("CB", r"\bcb\b|\bcitizens'? band\b", ((26.965, 27.405),),
            "CB: 40 channels from 26.965 MHz (channel 1) to 27.405 MHz (channel 40); channel 9 is 27.065 and channel "
            "19 is 27.185. 4 watts AM or FM, 12 watts SSB", "47 CFR 95.963 and 95.967"),
    Service("NOAA weather radio", r"\bnoaa\b|\bweather radio\b|\bnwr\b",
            _channels(162.4, 162.425, 162.45, 162.475, 162.5, 162.525, 162.55),
            "NOAA weather radio, listening only: 162.400, 162.425, 162.450, 162.475, 162.500, 162.525 and 162.550 MHz",
            "the National Weather Service"),
    Service("Ham radio", r"\bhams?\b|\bamateur (?:radio|band)s?\b",
            ((1.8, 2.0), (3.5, 4.0), (5.3515, 5.3665), (7.0, 7.3), (10.1, 10.15), (14.0, 14.35), (18.068, 18.168),
             (21.0, 21.45), (24.89, 24.99), (28.0, 29.7), (50.0, 54.0), (144.0, 148.0), (219.0, 220.0),
             (222.0, 225.0), (420.0, 450.0), (902.0, 928.0), (1240.0, 1300.0)),
            "Ham radio, for handhelds: 2 meters is 144 to 148 MHz and 70 cm is 420 to 450 MHz", "47 CFR 97.301"),
    Service("HF", r"\bhf\b", ((3.0, 30.0),),
            "HF (high frequency, the radios for long distance): 3 to 30 MHz. The ham bands in it run from 80 meters, "
            "3.5 to 4.0 MHz, to 10 meters, 28.0 to 29.7 MHz. A handheld for 2 meters or GMRS cannot hear it",
            "47 CFR 97.3 and 97.301"),
    Service("VHF", r"\bvhf\b", ((30.0, 300.0),), "VHF (very high frequency): 30 to 300 MHz", "47 CFR 97.3"),
    Service("UHF", r"\buhf\b", ((300.0, 3000.0),), "UHF (ultra high frequency): 300 to 3000 MHz", "47 CFR 97.3"),
)

_TALKING = re.compile(r"\bcomms?\b|\bcommunications?\b|\bwalkie|\btwo[- ]way radios?\b|\bradios\b|"
                      r"\bradio (?:plan|net|contact)\b", re.IGNORECASE)
_BOARD_TALK = re.compile(r"\b(?:serial|uart|i2c|spi|modbus|rs-?\d{3}|can bus|plcs?|lora\w*|meshtastic|esp32|arduino|"
                         r"protocols?|software|network)\b", re.IGNORECASE)
_ON_AIR = re.compile(r"\bradios?\b|\bchannels?\b|\bfrequenc|\bmhz\b|\bantennas?\b|\brepeaters?\b|\bcall(?:ing|sign)?\b|"
                     r"\bcomms?\b|\btalk", re.IGNORECASE)
_LOCAL = ("GMRS", "FRS", "MURS", "CB")
_TWO_MEANINGS = ("CB", "Ham radio", "HF")  # a circuit breaker, supper, and an acid
HEAD = ("Checked radio facts. Use these numbers and no others for these services, and do not explain the letters in "
        "any other way:")
# A frequency: with MHz behind it, or written out to three places or more.
_STEP = r"(?!\s*MHz\s+(?:higher|lower|above|below|apart|up|down|wide|offset|split|shift|spacing|steps?))"
_MHZ = re.compile(rf"(?<![\w.,-])(\d{{1,4}}(?:\.\d{{1,6}})?)(?=\s*MHz\b){_STEP}|"
                  r"(?<![\w.,-])(\d{2,4}\.\d{3,6})(?![\w.]*\d)", re.IGNORECASE)
_HEADING = re.compile(r"^\s*(?:#{1,6}\s|[-*+]\s|\d{1,2}[.)]\s|\*\*)")
_LABEL = re.compile(r"^(\s*(?:[-*+]\s+|\d{1,2}[.)]\s+)?(?:\*\*[^*\n]{1,40}\*\*:?\s*)?)")
NEAR = 0.0011
MAX_LINES = 2_000
MAX_FIXES = 6


def named(text: str) -> list[Service]:
    """The services a text names, however the letters are mixed up: "grms, fmrs and ham radio"."""
    return [s for s in SERVICES if re.search(s.called, text or "", re.IGNORECASE)]


def facts(question: str) -> str:
    """The right channels for the radios a question is about, or ""."""
    about = [s for s in named(question) if s.name not in _TWO_MEANINGS or _ON_AIR.search(question)]
    if not about and _TALKING.search(question or "") and not _BOARD_TALK.search(question):
        about = [s for s in SERVICES if s.name in _LOCAL]
    return "\n".join([HEAD, *(f"- {s.says}. ({s.source})" for s in about)]) if about else ""


def beside(context: str | None, question: str) -> str | None:
    """The passages for a question, with the checked radio facts after them."""
    return "\n\n".join(part for part in (context, facts(question)) if part) or context


def known(question: str, messages: list[dict[str, Any]]) -> str:
    """What the user wrote, the devices answered and earlier replies said. Not the library: its numbers have owners."""
    said = [str(m.get("content") or "") for m in messages if m.get("role") in ("tool", "assistant")]
    return " ".join([question or "", *said])


def _fits(service: Service, written: str) -> bool:
    mhz = float(written)
    if len(written.partition(".")[2]) < 2:  # "the 462 MHz channels"
        return any(low - 1 <= mhz <= high + 1 for low, high in service.on)
    return any(low - NEAR <= mhz <= high + NEAR for low, high in service.on)


def _spoken_of(line: str, at: int, above: Service | None) -> list[Service]:
    """The services a number in a line may belong to: the one named last before it, first."""
    found = sorted(((m.start(), s) for s in SERVICES for m in re.finditer(s.called, line, re.IGNORECASE)),
                   key=lambda one: one[0])
    before = [s for start, s in found if start < at]
    return before[::-1] + [s for start, s in found if start >= at] or ([above] if above else [])


def _indent(line: str) -> int:
    return -1 if line.lstrip().startswith("#") else len(line) - len(line.lstrip())


def put_right(reply: str, given: str = "") -> tuple[str, str]:
    """(the reply with wrong frequencies replaced, a line that says so or "").

    given: what the user wrote and the devices answered. A number in there is theirs, whatever the channel is called.
    """
    lines, wrong = (reply or "").split("\n"), []
    above: Service | None = None
    level = 0
    known = {float(m.group(1) or m.group(2)) for m in _MHZ.finditer(given or "")}  # "0446.1000" is 446.1
    for at, line in enumerate(lines[:MAX_LINES]):
        here = named(line)
        if here or (_HEADING.match(line) and _indent(line) <= level):
            above, level = (here[0], _indent(line)) if len(here) == 1 else (None, 0)
        for found in _MHZ.finditer(line):
            written = found.group(1) or found.group(2)
            services = _spoken_of(line, found.start(), above)
            if not services or float(written) in known or any(_fits(s, written) for s in services):
                continue
            wrong.append((written, services[0]))
            label = _LABEL.match(line)
            lines[at] = (label.group(1) if label else "") + services[0].says + "."
            break
        if len(wrong) >= MAX_FIXES:
            break
    if not wrong:
        return reply, ""
    said = "; ".join(f"{written} MHz for {service.name} ({service.source})" for written, service in wrong)
    note = f"\n\n_(Ember put this right from the rules in its library. The model had written: {said}.)_"
    return "\n".join(lines), note
