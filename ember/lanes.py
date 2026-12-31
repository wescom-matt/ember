"""The home screen's six lanes, and whether a message sounds urgent.

A lane gives its own books a head start in the search. It hides nothing: not a checked card, and not a good page in
some other book. Without a picked lane, Ember works out which one the question looks like, from what it means
(lane_meaning.json, learned by scripts/train_lanes.py) or else from a few words, and gives that one a smaller start.
"""

from __future__ import annotations

import json
import math
import re
import threading
from collections import OrderedDict
from functools import lru_cache
from pathlib import Path

from ember import alarm, fieldcare
from ember.alarm import Meaning

LANES: dict[str, str] = {
    "food": "Food and water", "health": "Health", "shelter": "Shelter and power",
    "repair": "Repair and tools", "coding": "Coding and tech", "lookup": "Look it up",
}

LEARNED = (*LANES, "none")  # "none" is small talk, pets, sums, letters: nothing a lane is about

# Which books are a lane's own, by the file name of the book (or the web address of one outside the index).
_BOOKS: dict[str, str] = {
    "food": r"cooking|usda|food[-_]prep|food_prep|canning|forag|hunting|trapping|garden|water|seed|compost|edible"
            r"|recipe|shrimp|chili",
    "health": r"medicine|medline|medical|borden|medcoe|cdc\.gov|nhs\.uk|librepathology|where.?there.?is.?no"
              r"|atp_4-02|tc_4-02|midwi|first.?aid|wound|hesperian|myocarditis|_med_|drug",
    "shelter": r"diy\.|energypedia|lowtech|solar|appropedia|ready\.gov|victron|morningstar|fsec|survival|fm_3-05\.70"
               r"|atp_3-50|post-disaster|foxfire|bushcraft|knots|cd3wd|outdoors|batter",
    "repair": r"mechanics|diy\.|ifixit|woodworking|engineering|electronics|cd3wd|appropedia|knots|manual",
    "coding": r"arduino|electronics|devdocs|ham\.|100r\.co|ic-7300|anytone|kenwood|manual_en|radio|chirp",
    "lookup": r"wikipedia|gutenberg|gotquestions|appropedia",
}

# Which lane each everyday card belongs to, the likeliest first. A card not listed here is for an emergency.
_CARD_LANES: dict[str, tuple[str, ...]] = {
    "dehydration from diarrhea or vomiting": ("health", "food"),
    "infected wound": ("health",), "tooth abscess": ("health",), "broken bone": ("health",),
    "dislocated shoulder": ("health",), "cleaning a fresh wound": ("health",),
    "making water safe": ("food", "health", "shelter"),
    "canning tomatoes": ("food",), "canning green beans": ("food",), "canning peaches": ("food",),
    "canning safely": ("food",), "ammunition for game": ("food",), "building a water filter": ("food", "shelter"),
    "taking out a tick": ("health",), "fever": ("health",), "storing dry and canned food": ("food",),
    "keeping vegetables and fruit over winter": ("food",),
    "water pump on the Nissan 3.5 V6 (VQ35DE)": ("repair",),
    "finding a shorted capacitor": ("repair", "coding"), "dead switching power supply": ("repair", "coding", "shelter"),
    "removing a through-hole chip": ("repair", "coding"), "soldering": ("repair", "coding"),
}

# How much better a passage from another book must be to come before one from the lane's own books.
PICKED, GUESSED = 0.03, 0.02

_GUESS: dict[str, str] = {
    "food": r"\b(water|cook\w*|food|canning|preserv\w*|garden\w*|plant\w*|seeds?|hunt\w*|deer|elk|venison"
            r"|ammo|fish\w*|forag\w*"
            r"|recipe|bread|meat|vegetables?|ferment\w*|dehydrat\w*)\b",
    "health": r"\b(pain|fever|medic\w*|dose|doctor|hurt|sick|infect\w*|wound|cut|burn\w*|broken (arm|leg|bone)"
              r"|tooth|cough|diarrh\w*|vomit\w*|rash|pregnan\w*|bleed\w*|first aid)\b",
    "shelter": r"\b(shelter|tent|roof|insulat\w*|heat(ing)?|stove|firewood|fire|solar|battery|batteries|generator"
               r"|inverter|power|electricity|blackout|cold weather)\b",
    "repair": r"\b(repair|fix|replace|broken|leak\w*|engine|car|truck|brakes?|pump|weld\w*|solder\w*|tools?|saw|drill"
              r"|wrench|plumbing|torque|sharpen\w*)\b",
    "coding": r"\b(code|coding|python|script|arduino|esp32|compile\w*|linux|server|docker|git|network|wi-?fi|router"
              r"|lora|radio|antenna|frequency|javascript|sql|bash)\b",
    "lookup": r"^\s*(who (is|was|were)|what (is|was|are|were) (a|an|the)\b|when (did|was)|where (is|was)|history of)",
}


def clean(lane: str) -> str:
    """The lane's key, or "" for anything else."""
    return lane if lane in LANES else ""


def book_allowed(lane: str, name: str) -> bool:
    pattern = _BOOKS.get(lane)
    return pattern is None or bool(re.search(pattern, name or "", re.IGNORECASE))


def card_urgent(title: str) -> bool:
    return title not in _CARD_LANES


def urgent(text: str) -> bool:
    """Whether a message sounds like someone is hurt or in danger right now. Better once too often than not at all."""
    if alarm.heard(text) is not None:
        return True
    card = fieldcare.find(text)
    return card is not None and card_urgent(card.title) and not alarm.only_asking(text)


SURE = 0.6
MAX_KEPT = 512
_LOOKS: OrderedDict[str, str] = OrderedDict()  # message -> the lane it means, "" for none or unsure
_LOOKS_LOCK = threading.Lock()


@lru_cache(maxsize=1)
def _learned() -> dict[str, Meaning]:
    found = json.loads((Path(__file__).resolve().parent / "lane_meaning.json").read_text(encoding="utf-8"))
    return {lane: Meaning(tuple(float(v) for v in found[lane]["weights"]), float(found[lane]["bias"]))
            for lane in LEARNED}


def chances(scores: dict[str, float]) -> dict[str, float]:
    """How likely each lane is, all together 1."""
    most = max(scores.values())
    parts = {lane: math.exp(score - most) for lane, score in scores.items()}
    total = sum(parts.values())
    return {lane: part / total for lane, part in parts.items()}


def closest(vector: list[float], model: dict[str, Meaning]) -> str:
    """The lane a message means, or "" when it is about none of them or it is not clear which."""
    odds = chances({lane: alarm.meaning_score(vector, part) for lane, part in model.items()})
    best = max(odds, key=lambda lane: odds[lane])
    return clean(best) if odds[best] >= SURE else ""


def note_meaning(text: str, vector: list[float]) -> None:
    """Keep which lane a message means, for guess()."""
    lane = closest(vector, _learned())
    with _LOOKS_LOCK:
        _LOOKS[alarm.flat(text)] = lane
        while len(_LOOKS) > MAX_KEPT:
            _LOOKS.popitem(last=False)


def guess(text: str) -> str:
    """The lane a typed question looks like, or "" when unsure."""
    flat = " ".join((text or "").split())[:2_000]
    card = fieldcare.find(flat)
    if card is not None:
        return "" if card.title in _NO_LANE else _CARD_LANES.get(card.title, ("health",))[0]
    with _LOOKS_LOCK:
        looks = _LOOKS.get(alarm.flat(text))
    if looks is not None:
        return looks
    scores = {lane: len(re.findall(pattern, flat, re.IGNORECASE)) for lane, pattern in _GUESS.items()}
    best = max(scores, key=lambda lane: scores[lane])
    tied = sum(1 for score in scores.values() if score == scores[best])
    return best if scores[best] and tied == 1 else ""


_NO_LANE = frozenset((alarm.ARMED, alarm.SUPPORT, alarm.FIRE, alarm.GAS))
