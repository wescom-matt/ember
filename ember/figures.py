"""Checks the amounts in a reply against what the model was given to read.

Small models give a torque, a dose or a mix that looks exact and comes from nowhere. A wrong one can crack an engine
or poison someone, so any such amount that is in none of the pages, notes and messages of this turn is named under
the reply. This says where a number came from, not whether it is right.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from typing import Any

MAX_TEXT = 60_000
MAX_NAMED = 6
_NUMBER = r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+\s+\d/\d{1,2}|\d+/\d{1,2}|\d*\.?\d+"
# unit pattern -> (kind, size in the base unit); torque in N·m, pressure in kPa, mass in mg, volume in ml
_UNITS: tuple[tuple[str, str, float], ...] = (
    (r"(?:ft|foot)[\s.·⋅-]*(?:lbs?|pounds?)\b|(?:lbs?|pounds?)[\s.·⋅-]*(?:ft|feet|foot)\b", "torque", 1.356),
    (r"in(?:ch)?[\s.·⋅-]*(?:lbs?|pounds?)\b|(?:lbs?|pounds?)[\s.·⋅-]*in(?:ch)?\b", "torque", 0.113),
    (r"(?:n[\s.·⋅*-]?m|newton[\s-]?met(?:er|re)s?)\b", "torque", 1.0),
    (r"psi\b", "pressure", 6.895),
    (r"(?:mcg|µg|micrograms?)\b", "mass", 0.001),
    (r"(?:mg|milligrams?)\b", "mass", 1.0),
    (r"(?:ml|cc|millilit(?:er|re)s?)\b", "volume", 1.0),
    (r"drops?\b", "volume", 0.05),
    (r"(?:tsps?|teaspoon(?:ful)?s?)\b", "volume", 4.93),
    (r"(?:tbsps?|tablespoon(?:ful)?s?)\b", "volume", 14.79),
)
_WITHIN = {"torque": 0.07, "pressure": 0.07, "mass": 0.02, "volume": 0.25}
_ACROSS = 0.08  # between two different units
_FILLER = r"(?:\s*(?:level|scant|heaping|rounded|flat|fluid)\b)?[\s-]*"
_ANY_UNIT = "|".join(f"(?P<u{i}>{pattern})" for i, (pattern, _, _) in enumerate(_UNITS))
_AMOUNT = re.compile(rf"(?<![\w./])(?P<a>{_NUMBER})(?:\s*(?:-|–|to|or)\s*(?P<b>{_NUMBER}))?{_FILLER}(?:{_ANY_UNIT})",
                     re.IGNORECASE)
_WORDS = {"half a": "1/2", "a half": "1/2", "one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6",
          "eight": "8", "ten": "10", "a quarter": "1/4"}
_SPELLED = re.compile(rf"\b({'|'.join(_WORDS)})(?=\s+(?:level |scant |of a )?(?:tea|table|drops?|tsp|tbsp|mg|ml))",
                      re.IGNORECASE)
# Spoons and drops matter for medicine and chemicals. In a stew they do not.
_MATTERS = re.compile(r"\b(bleach\w*|chlor\w+|iodine|peroxide|permanganate|lye|acid|salts?|dos(?:e|es|age)|medicin\w*|"
                      r"antibiotic\w*|tablets?|syrup|rehydrat\w*|fertili[sz]er|epsom|pesticide\w*|insecticide\w*|"
                      r"herbicide\w*|boil(?:ed)? water|disinfect\w*|epinephrine|by mouth|inject\w*)\b", re.IGNORECASE)

_SERIOUS = re.compile(r"\b(rehydrat\w*|dehydrat\w*|diarrh\w*|bleach\w*|antibiotic\w*|overdose|infection)\b",
                      re.IGNORECASE)


def _value(text: str) -> float:
    total = 0.0
    for part in text.replace(",", "").split():
        top, slash, bottom = part.partition("/")
        if slash and float(bottom) == 0:
            return 0.0
        total += float(top) / float(bottom) if slash else float(top)
    return total


def amounts(text: str) -> Iterator[tuple[str, int, tuple[float, ...]]]:
    """(as written, which unit, values in the base unit) for each amount in a text."""
    text = _SPELLED.sub(lambda m: _WORDS[m.group(1).lower()], text[:MAX_TEXT].replace("½", "1/2").replace("¼", "1/4"))
    for found in _AMOUNT.finditer(text):
        unit = next(i for i in range(len(_UNITS)) if found.group(f"u{i}"))
        values = tuple(_value(found.group(g)) * _UNITS[unit][2] for g in ("a", "b") if found.group(g))
        yield " ".join(found.group(0).split()), unit, values


def _same(unit: int, value: float, other: int, known: float) -> bool:
    """The same amount. Written in another unit it must match closely: 100 ml of water is not 7 spoons of sugar."""
    kind = _UNITS[unit][1]
    within = _WITHIN[kind] if unit == other else min(_WITHIN[kind], _ACROSS)
    return kind == _UNITS[other][1] and abs(value - known) <= within * max(value, known)


def unsupported(reply: str, given: Iterable[str]) -> list[str]:
    """Amounts in the reply that are in none of the texts the model was given."""
    reply = reply[:MAX_TEXT]
    known = [(unit, v) for text in given for _, unit, values in amounts(text) for v in values]
    out: list[str] = []
    serious = bool(_SERIOUS.search(reply))
    for line in reply.split("\n"):
        if not serious and not _MATTERS.search(line):
            here = [a for a in amounts(line) if _UNITS[a[1]][1] != "volume"]
        else:
            here = list(amounts(line))
        backed = [any(_same(unit, v, u, k) for u, k in known for v in values) for _, unit, values in here]
        for n, (shown, unit, values) in enumerate(here):
            if all(any(_same(unit, v, u, k) for u, k in known) for v in values) or shown in out:
                continue
            # "18 lb-ft (25 Nm)": one of the pair being known is enough
            twins = (m for m, (_, u, vs) in enumerate(here)
                     if m != n and backed[m] and all(any(_same(unit, v, u, w) for w in vs) for v in values))
            if next(twins, None) is None:
                out.append(shown)
    return out[:MAX_NAMED]


def note(reply: str, messages: Iterable[dict[str, Any]]) -> str:
    """Text to add under a reply, or nothing. The model's own earlier answers do not count as a source."""
    found = unsupported(reply, [str(m.get("content") or "") for m in messages if m.get("role") != "assistant"])
    if not found:
        return ""
    these, them = ("this amount", "it") if len(found) == 1 else ("these amounts", "them")
    return (f"\n\n**Check before you use:** {', '.join(found)}. Ember did not find {these} in the pages it gave the "
            f"model, so the model may have made {them} up.")
