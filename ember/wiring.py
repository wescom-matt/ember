"""Wire and fuse safety: worked out in code, and used to check what a model says.

Ratings are deliberately conservative figures for insulated copper (the NEC 60 °C column
for 14 AWG and up). They do not cover aluminium, mm² sizes, high ambient heat or bundles.
"""

from __future__ import annotations

import re

from ember.calc import INVERTER_EFFICIENCY, _number, _show, _watts

# AWG: (amps it may carry, ohms per 1000 ft), thinnest first
WIRE: dict[str, tuple[float, float]] = {
    "22": (3, 16.1), "20": (5, 10.15), "18": (10, 6.39), "16": (13, 4.02), "14": (15, 2.53), "12": (20, 1.59),
    "10": (30, 0.999), "8": (40, 0.628), "6": (55, 0.395), "4": (70, 0.249), "2": (95, 0.156), "1": (110, 0.124),
    "1/0": (125, 0.0983), "2/0": (145, 0.0779), "3/0": (165, 0.0618), "4/0": (195, 0.049),
}
FUSES = (3, 5, 7.5, 10, 15, 20, 25, 30, 40, 50, 60, 70, 80, 90, 100, 110, 125, 150, 175, 200, 225, 250, 300)
CONTINUOUS = 1.25  # a load left on is sized at 125 %
MAX_DROP = 0.03

_AMPS = re.compile(r"(\d+(?:,\d{3})*(?:\.\d+)?)[\s-]*(?:(?-i:A)\b|amps?\b|amperes?\b)(?![\s-]*hours?)", re.IGNORECASE)
_SIZE = r"([1-4]/0|0000|000|00|\d{1,2})"
_GAUGE = re.compile(rf"(?<![\d./]){_SIZE}[\s-]*(?:awg|gauge|ga\b)|\bawg[\s-]*{_SIZE}(?![\d/])", re.IGNORECASE)
_WIRING = re.compile(r"\b(wire|wiring|cable|gauge|awg|fuse|breaker)\b", re.IGNORECASE)
_RATING = re.compile(r"\b(rated|ratings?|ampacity|capacity|derat\w*|good for|handles?)\b", re.IGNORECASE)
_LENGTH = re.compile(r"(\d+(?:\.\d+)?)[\s-]*(feet|foot|ft|meters?|metres?|m)\b", re.IGNORECASE)
_VOLTS = re.compile(r"(\d+(?:\.\d+)?)[\s-]*(?:v|volts?|vdc|vac)\b", re.IGNORECASE)


def _gauges(text: str) -> list[str]:
    out = []
    for a, b in _GAUGE.findall(text or ""):
        size = {"0000": "4/0", "000": "3/0", "00": "2/0"}.get(a or b, a or b)
        if size in WIRE:
            out.append(size)
    return out


def _load(text: str) -> tuple[float, float]:
    """(amps, volts) named in a message; watts are turned into amps when a voltage is given."""
    volts = _VOLTS.search(text or "")
    v = float(volts.group(1)) if volts else 0.0
    amps = [_number(n) for n in _AMPS.findall(text or "")]
    if amps:
        return max(amps), v
    watts = _watts(text)
    if watts and v > 0:
        return max(watts) / v / (INVERTER_EFFICIENCY if v <= 48 else 1.0), v
    return 0.0, v


def smallest_wire(amps: float, feet: float = 0.0, volts: float = 0.0) -> str:
    """Thinnest listed wire that carries the load (at 125 %) and, given a run, keeps the drop under 3 %."""
    for size, (limit, ohms) in WIRE.items():
        drop = 2 * feet * amps * ohms / 1000
        if limit >= amps * CONTINUOUS and (not feet or not volts or drop <= volts * MAX_DROP):
            return size
    return ""


def advise(question: str) -> list[str]:
    """Figures for a wiring question that states its load."""
    if not _WIRING.search(question or ""):
        return []
    amps, volts = _load(question)
    if amps <= 0:
        return []
    out = []
    for size in _gauges(question)[:2]:
        limit = WIRE[size][0]
        if amps * CONTINUOUS > limit:
            out.append(f"NOT SAFE: {size} AWG copper is good for about {_show(limit)} A, "
                       f"too small for {_show(round(amps, 1))} A.")
    length = _LENGTH.search(question)
    feet = 0.0
    if length:
        feet = float(length.group(1)) * (3.281 if length.group(2).lower().startswith("m") else 1.0)
    size = smallest_wire(amps, feet, volts)
    if not size:
        out.append(f"{_show(round(amps, 1))} A is more than one 4/0 copper wire should carry here: "
                   "get this designed by an electrician.")
        return out
    fuse = next((f for f in FUSES if amps * CONTINUOUS <= f <= WIRE[size][0]), None)
    run = f", including under 3% voltage drop over a {_show(round(feet))} ft one-way run" if feet and volts else ""
    note = "" if feet and volts else " A long run at low voltage needs thicker wire: give the length and voltage."
    out.append(
        f"Wire for {_show(round(amps, 1))} A: at least {size} AWG copper (125% margin{run})"
        + (f", with a fuse of about {_show(fuse)} A at the source" if fuse else ", fused no higher than its rating")
        + f".{note} Check local code."
    )
    return out


def check(question: str, reply: str) -> list[str]:
    """Warnings for any wire in a reply that is too small for the current it is mentioned with."""
    asked, _ = _load(question)
    worst: dict[str, float] = {}
    for part in re.split(r"(?<=[.!?;])\s|\n", reply or ""):
        sizes = _gauges(part)
        if not sizes:
            continue
        amps = max([_number(n) for n in _AMPS.findall(part)], default=asked)
        if asked and _RATING.search(part):
            amps = asked  # "1/0 is rated 110-150 A" states what the wire carries, not the load on it
        if amps <= 0 or any(WIRE[s][0] >= amps for s in sizes):
            continue  # no current to compare with, or an adequate wire is named beside it
        for size in sizes:
            worst[size] = max(amps, worst.get(size, 0.0))
    out = []
    for size, amps in list(worst.items())[:3]:
        need = smallest_wire(amps)
        advice = f"use at least {need} AWG copper" if need else "get this designed by an electrician"
        out.append(f"{size} AWG wire is mentioned with {_show(round(amps, 1))} A. It is only good for about "
                   f"{_show(WIRE[size][0])} A and can overheat or catch fire; {advice}.")
    return out


def warning_text(warnings: list[str]) -> str:
    return "\n\n**⚠ Ember safety check:** " + " ".join(warnings) if warnings else ""
