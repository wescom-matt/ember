"""The home screen's six lanes, and whether a message sounds urgent.

A lane the user picks narrows which books are searched and which cards can come up. Without one, everything is
searched and Ember only says which lane the question looks like. Urgent cards come up in every lane.
"""

from __future__ import annotations

import re
from collections.abc import Callable

from ember import fieldcare

LANES: dict[str, str] = {
    "food": "Food and water", "health": "Health", "shelter": "Shelter and power",
    "repair": "Repair and tools", "coding": "Coding and tech", "lookup": "Look it up",
}

# Which books a lane searches, by the file name of the book (or the web address of one outside the index).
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

# Which lanes each card belongs to. A card not listed here is urgent and comes up in every lane.
_CARD_LANES: dict[str, tuple[str, ...]] = {
    "dehydration from diarrhea or vomiting": ("health", "food"),
    "infected wound": ("health",), "tooth abscess": ("health",), "broken bone": ("health",),
    "dislocated shoulder": ("health",), "cleaning a fresh wound": ("health",),
    "making water safe": ("food", "health", "shelter"),
    "canning tomatoes": ("food",), "canning green beans": ("food",), "canning peaches": ("food",),
    "canning safely": ("food",),
    "water pump on the Nissan 3.5 V6 (VQ35DE)": ("repair",),
    "finding a shorted capacitor": ("repair", "coding"), "dead switching power supply": ("repair", "coding", "shelter"),
    "removing a through-hole chip": ("repair", "coding"), "soldering": ("repair", "coding"),
}

# Emergencies, including ones Ember has no card for. It is better to show the button once too often.
_URGENT = re.compile(
    r"\b(bleeding (badly|heavily|a lot|won'?t stop)|(cut|stabbed|shot) (my|him|her)self|stabbed|been shot|got shot"
    r"|(not|isn'?t|stopped|trouble|hard time|can'?t) breath\w*|no pulse|cpr"
    r"|chok(es|ed|ing)(?! (lever|cable|plate|valve))"
    r"|unconscious|passed out|unresponsive|won'?t wake|knocked out|collaps(ed|ing)"
    r"|burn(ed|t) (my|his|her|their)|(is|are|am) on fire|electrocut\w*|drown\w*"
    r"|poison(ed|ing)(?! ivy| oak)|swallowed|overdos\w*|seizure|convulsi\w*|heart attack|chest pain|anaphyla\w*"
    r"|snake ?bit\w*|broke (my|his|her|their) (neck|back|leg|arm)|head injury|hit (my|his|her|their) head"
    r"|help me|emergency|call 911|intruder|breaking in)\b", re.IGNORECASE)
# The same words about engines, computers and crafts.
_NOT_URGENT = re.compile(
    r"\b(bleed\w*|chok\w*)\b.{0,30}\b(brakes?|radiator|carb\w*|engine|clutch|injectors?|coolant)\b"
    r"|\b(brakes?|radiator|carb\w*|engine|clutch|mower|chainsaw)\b.{0,30}\b(bleed\w*|chok\w*)\b"
    r"|\b(emergency (brake|fund|preparedness|kit|plan)|food poisoning (risk|prevent\w*)|burn(ed|t) (a )?(cd|dvd))\b",
    re.IGNORECASE)
_EVERY_LANE = frozenset(("lookup",))  # looking something up keeps every checked card: it beats the model's memory

_GUESS: dict[str, str] = {
    "food": r"\b(water|cook\w*|food|canning|preserv\w*|garden\w*|plant\w*|seeds?|hunt\w*|fish\w*|forag\w*|recipe"
            r"|bread|meat|vegetables?|ferment\w*|dehydrat\w*)\b",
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


def card_allowed(title: str, lane: str) -> bool:
    if not lane or lane in _EVERY_LANE:
        return True
    lanes = _CARD_LANES.get(title)
    return lanes is None or lane in lanes


def card_urgent(title: str) -> bool:
    return title not in _CARD_LANES


def urgent(text: str, find: Callable[[str], fieldcare.Card | None] = fieldcare.find) -> bool:
    """Whether a message sounds like someone is hurt or in danger right now."""
    flat = " ".join((text or "").replace("\u2019", "'").split())[:2_000]
    card = find(flat)
    if card is not None and card_urgent(card.title):
        return True
    return bool(_URGENT.search(_NOT_URGENT.sub(" ", flat)))


def guess(text: str) -> str:
    """The lane a typed question looks like, or "" when unsure."""
    flat = " ".join((text or "").split())[:2_000]
    card = fieldcare.find(flat)
    if card is not None:
        return _CARD_LANES.get(card.title, ("health",))[0] if card.title != _ARMED else ""
    scores = {lane: len(re.findall(pattern, flat, re.IGNORECASE)) for lane, pattern in _GUESS.items()}
    best = max(scores, key=lambda lane: scores[lane])
    tied = sum(1 for score in scores.values() if score == scores[best])
    return best if scores[best] and tied == 1 else ""


_ARMED = "armed or threatening people at your place"
