"""Spots household facts in an ordinary message and turns them into record changes to offer.

No model is involved: a small model invents details, and an extra request would push the
chat out of Ollama's memory and slow the next reply. This only suggests. Nothing is saved
until the user agrees (see ember.offers), so when a sentence is unclear it stays quiet.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date, timedelta
from typing import Any

from ember.records import FIELDS, KINDS, SHARED_BY_DEFAULT, _words

MAX_FACTS = 3
MAX_AUTO_CHARS = 600  # longer messages are usually pasted text
MAX_EXPLICIT_CHARS = 1_500

_NUMBERS = {
    "a": 1,
    "an": 1,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "dozen": 12,
    "couple": 2,
    "pair": 2,
    "both": 2,
}
_COUNT = r"\d{1,5}|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve"
_WHO = (
    r"(?:(?:i|we)(?:['’]ve|\s+have)?\s+)?"
    r"(?:(?:just|also|finally|recently|already|now|today|yesterday|this morning|last night)\s+)*"
)
_THE = r"(?:the|my|our|this|that|these|those)"
_PLACE_WORD = r"(?:in|at|on|into|onto|to|under|behind|inside|beside|by|next to|out in|over in|down in|up in|over at)"
_WHEN = re.compile(
    r"[\s,]*\b(?:(?:earlier\s+)?today|yesterday|tonight|this (?:morning|afternoon|evening|week|month)|"
    r"last (?:night|week|"
    r"month|weekend|year)|just now|right now|now|recently|as well|too|(?:(?:on|last)\s+)?(?:mon|tues|wednes|thurs|"
    r"fri|satur|sun)day|(?:\w+|\d+)\s+(?:days?|weeks?|months?|years?)\s+ago)\s*$",
    re.IGNORECASE,
)
_LONG_AGO = re.compile(
    r"\b(?:years?|months?) ago\b|\blast year\b|\b(?:in|since) (?:19|20)\d\d\b|\bused to\b", re.IGNORECASE
)

# A sentence with any of these is a question, a wish or a "what if", not a fact.
_NOT_FACT = re.compile(
    r"\?\s*$|^\s*(?:what|how|why|when|where|which|who|whose|is|are|was|were|do|does|did|can|could|should|would|"
    r"will|has|"
    r"have (?:i|we|you)|if|suppose|say|imagine|let['’]?s|tell|show|explain|write|give|help|calculate)\b|"
    r"\b(?:if|would|could|should|might|maybe|perhaps|want|wants|wanted|wish|hoping|hope to|plan|planning|"
    r"going to|gonna|"
    r"need to|thinking (?:of|about)|considering|will|i['’]ll|we['’]ll|didn['’]?t|haven['’]?t|hasn['’]?t|don['’]?t|"
    r"almost|nearly|never|tried to|supposed to|in case|pretend|example|story)\b",
    re.IGNORECASE,
)

_UNIT = (
    r"(?:kilowatt[\s-]*hours?|kwh|watt[\s-]*hours?|wh|kilowatts?|kw|watts?|w|amp[\s-]*hours?|ah|volts?|vdc|vac|"
    r"v|amps?|a|"
    r"gallons?|gal|quarts?|liters?|litres?|pounds?|lbs?|feet|foot|ft|inch(?:es)?|gauge|awg|btu|hp|horsepower|gb|tb|psi|"
    r"gpm|cfm|cc)\b"
)
_SPEC = re.compile(r"(?<![\w.])(\d{1,12}(?:,\d{3}){0,6}(?:\.\d{1,9})?)[\s-]*(" + _UNIT + ")", re.IGNORECASE)
_UNITS = (
    (r"kilowatt[\s-]*h|kwh", "kWh"),
    (r"watt[\s-]*h|wh", "Wh"),
    (r"amp[\s-]*h|ah", "Ah"),
    (r"kilowatt|kw", "kW"),
    (r"w", "W"),
    (r"v", "V"),
    (r"awg|gauge", "AWG"),
    (r"a", "A"),
    (r"gal", "gallon"),
    (r"q", "quart"),
    (r"lit", "liter"),
    (r"pound|lb", "lb"),
    (r"f", "ft"),
    (r"inch", "inch"),
    (r"btu", "BTU"),
    (r"hp|horse", "HP"),
    (r"gb", "GB"),
    (r"tb", "TB"),
    (r"psi", "PSI"),
    (r"gpm", "GPM"),
    (r"cfm", "CFM"),
    (r"cc", "cc"),
)
_CONTAINER = (
    r"(?:cans?|jars?|box(?:es)?|bags?|gallons?|pounds?|lbs?|rolls?|cases?|bottles?|tanks?|jugs?|packs?|buckets?|"
    r"quarts?|liters?|litres?|feet|foot|cords?|bundles?|sheets?|tubes?|boxes|cartons?|crates?)"
)


def _set(words: str) -> frozenset[str]:
    return frozenset(words.split())


_EQUIPMENT = _set("""
    battery panel inverter generator charger pump heater freezer fridge refrigerator stove furnace fan radio antenna
    saw chainsaw drill grinder welder compressor router switch server laptop computer printer camera sensor truck
    car van trailer tractor mower boat motor engine controller transformer breaker lantern light lamp tank ladder
    splitter tiller dehumidifier conditioner detector monitor meter multimeter ups tablet phone telescope scale safe
""")
_ITEMS = _set("""
    filter plug fuse belt hose tire cable wire cord rope tarp bulb candle match can jar propane fuel gas gasoline
    diesel kerosene oil water food rice bean flour salt soap medicine bandage blanket screw nail bolt nut tape glue
    paint seed wood firewood lumber pipe valve gasket bearing fitting connector adapter flashlight jug bucket bag
""")
# Things people "have", "got" or "added" that are not household goods.
_ABSTRACT = _set("""
    question problem issue idea error bug thought cold flu headache fever cough job time chance feeling plan trouble
    people person kid child son daughter friend guy brother sister user account email message call text answer reply
    function method class variable column row table line file folder script test feature comment commit branch
    package library module driver update version app program software model setting option field button page link
    password day week month year hour minute second lot bit few way reason step point sense dog cat meeting
    appointment sleep rest lunch dinner breakfast coffee look habit luck fun
""")
_NOT_PLACES = _set("""
    way use process middle meantime fire sale time shape condition trouble mode load idle moment same limit fritz
    blink future past minute hour best worst end start edge verge list market schedule calendar mail
""")
# Talk about software, where "added", "moved" and "installed" mean something else.
_DIGITAL = re.compile(
    r"\b(?:web\s?(?:page|site)s?|pages?|dashboard|python|java(?:script)?|code|apps?|scripts?|functions?|files?|"
    r"folders?|"
    r"director(?:y|ies)|database|api|css|html|docker|containers?|repo(?:sitory)?|git|game|software|firmware|"
    r"parser|forms?|"
    r"spreadsheet|document|slides?|desktop|browser|linux|ubuntu|windows \d+|kubernetes|cluster|backend|frontend)\b",
    re.IGNORECASE,
)
_EXPLICIT = re.compile(
    r"^\s*(?:(?:please|hey|ok|okay|ember|also|and)[,\s]+)*(?:(?:can|could|would|will)\s+you\s+(?:please\s+)?)?"
    r"(?:(?:remember|record|log|note|write\s+down|keep\s+in\s+mind|don['’]?t\s+forget)\s*(?:that\b|this\b|"
    r"down\b|:)\s*(?:down\b)?|"
    r"(?:remember|don['’]?t\s+forget|keep\s+in\s+mind)\s+(?=(?:my|our|the|i|we|to)\b)|"
    r"make\s+a\s+(?:note|record)\s*(?:that\b|of\b|:)|"
    r"save\s*(?:that|this|it)?\s*(?:to|in)\s+(?:my|the|our)\s+(?:records?|inventory|notes?|database)\s*(?:that\b|:)?|"
    r"(?:save|store)\s+(?:this|that)\b(?=\s*(?::|,|$|[.!]))|"
    r"(?:add|put)\s+(?:this\s+|that\s+)?(?:to|in)\s+(?:my|the|our)\s+(?:records?|inventory|notes?|"
    r"database)\s*(?:that\b|:)?)"
    r"\s*[:,\-]?\s*(?P<rest>.*?)\s*$",
    re.IGNORECASE | re.DOTALL,
)
_ADD_TO = re.compile(
    r"^\s*(?:please\s+|can you\s+|could you\s+)*(?:add|put|save|record)\s+(?P<rest>.+?)\s+(?:to|in|"
    r"into)\s+(?:my|the|our)\s+"
    r"(?:records?|inventory|notes?|database)[\s.!?]*$",
    re.IGNORECASE | re.DOTALL,
)
_SECRET = re.compile(
    r"\b(?:pass\s?words?|pass\s?phrases?|passcodes?|api[ _-]?keys?|private keys?|secret keys?|pin (?:code|number))\b",
    re.IGNORECASE,
)

Fact = dict[str, Any]


class SecretError(ValueError):
    """Asked to remember a password or key."""


# ---------- small helpers ----------


def _unit(text: str) -> str:
    low = text.lower()
    return next(name for pattern, name in _UNITS if re.match(pattern, low))


def specs(text: str) -> dict[str, str]:
    """{unit: figure} for each rating in the text, kilowatts counted as watts."""
    out: dict[str, str] = {}
    for number, raw in _SPEC.findall(text or ""):
        unit, value = _unit(raw), float(number.replace(",", ""))
        if unit == "kW":
            unit, value = "W", value * 1000
        out.setdefault(unit, f"{value:g}")
    return out


def _spec_text(text: str) -> str:
    return ", ".join(f"{n} {_unit(u)}" for n, u in _SPEC.findall(text or ""))


def _cap(text: str) -> str:
    return text[:1].upper() + text[1:]


def _bare(text: str) -> str:
    """Without leading articles, ratings and trailing punctuation."""
    text = re.sub(
        rf"^(?:{_THE}|a|an|some|new|old|used|spare|brand[\s-]new)\s+", "", text.strip(" .,!;:"), flags=re.IGNORECASE
    )
    return " ".join(text.split())


def _core(text: str) -> list[str]:
    """The words that say what a thing is: no ratings, counts or filler."""
    words = _words(_SPEC.sub(" ", _bare(text)))
    skip = {
        "new",
        "old",
        "used",
        "spare",
        "extra",
        "more",
        "big",
        "small",
        "large",
        "brand",
        "the",
        "my",
        "our",
        "of",
        "a",
        "good",
        "other",
        "same",
        "whole",
        "entire",
        "little",
        "nice",
        "each",
    }
    return [w for w in words if w not in skip and not w.isdigit()]


def _amount(text: str) -> tuple[int, str] | None:
    """Leading number of a record's quantity and whatever follows it ("6 cans")."""
    found = re.match(r"\s*(\d{1,6})(?![\d.])\s*(.*)$", text or "")
    return (int(found.group(1)), found.group(2).strip()) if found else None


def _when(text: str, today: date) -> date:
    low = text.lower()
    if re.search(r"\byesterday\b|\blast night\b", low):
        return today - timedelta(days=1)
    ago = re.search(r"\b(\w+)\s+(day|week)s?\s+ago\b", low)
    if ago:
        many = _NUMBERS.get(ago.group(1)) or (int(ago.group(1)) if ago.group(1).isdigit() else 0)
        return today - timedelta(days=min(many, 3650) * (7 if ago.group(2) == "week" else 1))
    named = re.search(r"\b(mon|tues|wednes|thurs|fri|satur|sun)day\b", low)
    if named:
        index = ("mon", "tues", "wednes", "thurs", "fri", "satur", "sun").index(named.group(1))
        return today - timedelta(days=(today.weekday() - index) % 7 or 7)
    return today


def _dated(text: str) -> bool:
    """The sentence gives a date this code does not work out, so today's date would be wrong."""
    return bool(
        re.search(
            r"\blast (?:week|month|year|weekend|spring|summer|fall|winter)\b|\b(?:months?|years?) ago\b|"
            r"\b(?:in|on|since) (?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)|\b(?:19|20)\d\d\b|"
            r"\b\d{1,2}/\d{1,2}\b",
            text,
            re.IGNORECASE,
        )
    )


# ---------- finding the record a phrase is about ----------


def _score(core: list[str], record: Fact) -> int:
    phrase = " ".join(core)
    best = 0
    for raw in (record["name"], *str(record["aliases"]).split(",")):
        words = _core(raw)
        if not words:
            continue
        if phrase == " ".join(words):
            return 3
        if core[-1] == words[-1] and set(core) <= set(words):
            best = max(best, 2 if len(core) > 1 else 1)
    return best


def find(items: list[Fact], phrase: str, kinds: tuple[str, ...] = ("equipment", "item")) -> list[Fact]:
    """Best matching records, more than one when they match equally well."""
    core = _core(phrase)
    if not core:
        return []
    scored = [(_score(core, r), r) for r in items if r["kind"] in kinds]
    best = max((s for s, _ in scored), default=0)
    found = [r for s, r in scored if s == best] if best else []
    if len(found) > 1 and specs(phrase):
        same = [r for r in found if _same_rating(phrase, r) is True]
        return same or found
    return found


def _same_rating(phrase: str, record: Fact) -> bool | None:
    """True or False when both give a figure in the same unit, None when they can't be compared."""
    told, known = specs(phrase), specs(f"{record['name']} {record['details']}")
    shared = set(told) & set(known)
    return all(told[u] == known[u] for u in shared) if shared else None


# ---------- taking a phrase apart ----------


def _place(text: str, items: list[Fact]) -> str:
    """The text as a location, or nothing when it is not one ("on fire", "in good shape")."""
    text = _WHEN.sub("", text).strip(" .,!;:")
    had_article = re.match(rf"^(?:{_THE}|a|an|\d+)\s+", text, re.IGNORECASE)
    clean = re.sub(rf"^(?:{_THE}|a|an)\s+", "", text, flags=re.IGNORECASE)
    words = _words(clean)
    if not words or len(words) > 6 or words[-1] in _NOT_PLACES or _SPEC.search(clean):
        return ""
    for known in items:
        name = known["name"] if known["kind"] == "place" else known["location"]
        aliases = str(known["aliases"]).split(",") if known["kind"] == "place" else []
        if any(_words(n) == words for n in (name, *aliases) if n):
            return str(name)
    if find(items, clean, ("equipment",)):
        return ""  # "the battery in the generator" is a part, not a place
    return (
        clean[: FIELDS["location"]]
        if had_article or clean[:1].isupper() or len(words) == 1 and words[0] in ("storage", "home", "town", "work")
        else ""
    )


def _split_place(text: str, items: list[Fact]) -> tuple[str, str]:
    """("six cans of fuel", "shed") from "six cans of fuel in the shed"."""
    text = _WHEN.sub("", text.strip(" .,!;:"))
    for found in reversed(list(re.finditer(rf"\s+{_PLACE_WORD}\s+", text, re.IGNORECASE))):
        rest = text[found.end() :]
        if re.search(r"\b(?:set\s?up|system|bank|collection|stash|supplies|kit)$", rest, re.IGNORECASE):
            return text[: found.start()], ""  # "to my power setup"
        where = _place(rest, items)
        if where:
            return text[: found.start()], where
    return text, ""


class Thing:
    """A counted thing: "two more 100 Ah batteries"."""

    def __init__(self, text: str) -> None:
        text = self.text = text.strip(" .,!;:")
        self.count, self.unit, self.more, self.definite, self.counted = 1, "", False, False, False
        head = re.match(
            rf"^(?P<all>all\s+(?:of\s+)?|both\s+(?:of\s+)?)?(?P<of>(?:{_COUNT})\s+of\s+)?(?P<the>{_THE}\s+)?"
            r"(?P<more>(?:another|a\s+(?:second|third|fourth|fifth|spare)|second|third|an?\s+(?:extra|additional))\s+)?"
            rf"(?:(?:a\s+)?(?P<word>couple|pair|dozen)\s+(?:of\s+)?|(?P<n>{_COUNT}|"
            rf"an?)\s+(?:(?={_CONTAINER}\s+of\b)|(?!{_UNIT})))?"
            r"(?P<more2>(?:more|extra|additional|new)\s+)?(?:x\s+)?",
            text,
            re.IGNORECASE,
        )
        if head is None:  # cannot happen: every part is optional
            raise ValueError("unreadable phrase")
        rest = text[head.end() :]
        number = (head["of"] or "").split()[:1] or [head["n"] or head["word"] or ""]
        word = number[0].lower()
        if word:
            self.count = int(word) if word.isdigit() else _NUMBERS[word]
            self.counted = word not in ("a", "an")
        self.definite = bool(head["the"]) and not head["of"]
        self.everything = bool(head["all"])
        self.more = bool(head["more"]) or (head["more2"] or "").strip().lower() in ("more", "extra", "additional")
        amount = re.match(rf"^(?P<unit>{_CONTAINER})\s+of\s+", rest, re.IGNORECASE)
        if amount:
            self.unit, rest = amount["unit"].lower(), rest[amount.end() :]
        rest, self.extra = _cut(rest)
        self.name = _bare(rest)
        self.core = _core(self.name)

    @property
    def qty(self) -> str:
        return f"{self.count} {self.unit}".strip()

    @property
    def head(self) -> str:
        return self.core[-1] if self.core else ""

    @property
    def tangible(self) -> bool:
        return self.head in _EQUIPMENT or self.head in _ITEMS or bool(specs(self.name)) or bool(self.unit)

    @property
    def plausible(self) -> bool:
        return bool(self.core) and len(self.name.split()) <= 8 and self.head not in _ABSTRACT


def _cut(text: str) -> tuple[str, str]:
    """Split off "from Costco", "for the generator", "with a pull start"."""
    found = re.search(
        r"\s+(from|for|with|because|since|so|which|that|and|but|online|in|on|at|to|into|onto|out)\b|[,;(–—]", text
    )
    if not found:
        return text, ""
    extra = (
        "" if (found.group(1) or "").lower() in ("and", "but", "so", "that") else text[found.start() :].strip(" ,;()–—")
    )
    return text[: found.start()], extra


# ---------- building offers ----------


def _new(kind: str, name: str, **fields: Any) -> Fact:
    if kind not in KINDS:
        raise ValueError("unknown kind of record")
    links = fields.pop("links", [])
    hint = fields.pop("hint", "")
    record = {
        "kind": kind,
        "name": _cap(name)[: FIELDS["name"]],
        "shared": kind in SHARED_BY_DEFAULT,
        **{f: str(fields.get(f) or "")[: FIELDS[f]] for f in ("aliases", "qty", "location", "details")},
    }
    return {"action": "add", "record_id": 0, "record": record, "links": links, "hint": hint}


def _change(old: Fact, **fields: str) -> Fact | None:
    fresh = {k: v[: FIELDS[k]] for k, v in fields.items() if v[: FIELDS[k]] != old[k]}
    if not fresh:
        return None
    record = {"kind": old["kind"], "shared": bool(old["shared"]), **{f: old[f] for f in FIELDS}, **fresh}
    return {"action": "change", "record_id": old["id"], "record": record, "links": None, "hint": ""}


def _append(old: Fact, text: str) -> Fact | None:
    text = _cap(text.strip(" .")) + "."
    if text.lower().strip(".") in old["details"].lower():
        return None
    joined = f"{old['details'].rstrip('. ')}. {text}" if old["details"] else text
    return _change(old, details=joined) if len(joined) <= FIELDS["details"] else None


def _add_thing(thing: Thing, where: str, items: list[Fact]) -> Fact:
    relatives = [r for r in items if r["kind"] == "equipment" and thing.head and thing.head in _core(r["name"])[-1:]]
    if not where and relatives and specs(thing.name) and len({r["location"] for r in relatives}) == 1:
        where = relatives[0]["location"]  # the rest of the set is there
    small = thing.head == "battery" and not specs(thing.name)  # AA cells
    kind = "equipment" if thing.head in _EQUIPMENT and not thing.unit and not small else "item"
    if (
        kind == "item"
        and thing.head not in _ITEMS
        and not thing.unit
        and {"W", "V", "Ah", "A", "BTU", "HP"} & set(specs(thing.name))
    ):
        kind = "equipment"
    facts = [_spec_text(thing.name) + (" each" if thing.count > 1 and specs(thing.name) else ""), _cap(thing.extra)]
    hint = ""
    told = specs(thing.text)
    if thing.head == "battery" and "Ah" in told and "V" not in told:
        hint = "Volts were not given. Press Change to add them, so battery sums can use this."
    linked = find(items, re.sub(r"^for\s+", "", thing.extra), ("equipment",)) if thing.extra.startswith("for ") else []
    name = thing.name
    if told and not specs(name) and any(_words(r["name"]) == _words(name) for r in items):
        name = f"{name}, {_spec_text(thing.text)}"  # two records with one name can't be told apart
    return _new(
        kind,
        name,
        qty=thing.qty,
        location=where,
        details=". ".join(f for f in facts if f),
        links=[linked[0]["name"]] if len(linked) == 1 else [],
        hint=hint,
    )


# ---------- one function per kind of sentence ----------


def _gain(s: str, items: list[Fact], explicit: bool, today: date) -> Fact | None:
    m = re.match(
        _WHO + r"(?P<verb>added|bought|purchased|picked up|installed|built|acquired|received|got|put in)\s+(?P<t>.+)$",
        s,
        re.IGNORECASE,
    )
    if not m:
        return None
    body, where = _split_place(m["t"], items)
    thing = Thing(body)
    if not thing.plausible or thing.definite:
        return None
    matched = find(items, thing.name)
    if len(matched) == 1 and _same_rating(thing.text, matched[0]) is not False:
        old = matched[0]
        have = _amount(old["qty"]) or ((1, "") if not old["qty"] else None)
        if (
            have is None
            or _LONG_AGO.search(s)
            or (thing.unit and have[1] and thing.unit.rstrip("s") != have[1].rstrip("s"))
        ):
            return None
        if where and _words(where) != _words(old["location"]) and old["location"]:
            return _add_thing(thing, where, items)  # a separate stock somewhere else
        return _change(old, qty=f"{have[0] + thing.count} {have[1] or thing.unit}".strip())
    sure = m["verb"].lower() in ("bought", "purchased", "picked up")
    loose = (
        m["verb"].lower() in ("added", "put in")
        and thing.head in _ITEMS
        and not (thing.counted or thing.unit or specs(thing.name))
    )
    if (
        explicit
        or (thing.tangible and not loose)
        or (sure and not re.search(r"\b(?:groceries|house|ticket|stock|share)s?\b", body))
    ):
        if m["verb"].lower() == "got" and not (
            explicit or specs(thing.name) or thing.counted or thing.unit or thing.head in _EQUIPMENT
        ):
            return None
        return _add_thing(thing, where, items)
    return None


def _have(s: str, items: list[Fact], explicit: bool, today: date) -> Fact | None:
    m = re.match(
        r"(?:(?:i|we)(?:\s+(?:now|only|still|also|currently))*\s+(?:have|own|keep)|(?:i|we)['’]ve\s+(?:now\s+)?got|"
        r"there\s+(?:is|are)|there['’]s|(?:i['’]m|we['’]re|i am|we are)\s+down\s+to|(?:now\s+)?down\s+to)\s+"
        r"(?:(?:now|only|still|just|about|got)\s+)*(?P<t>.+)$",
        s,
        re.IGNORECASE,
    )
    if not m:
        return None
    text = re.sub(
        r"\s+(?:left|remaining|on hand|in stock)\b", "", _WHEN.sub("", m["t"].strip(" .!")), flags=re.IGNORECASE
    )
    body, where = _split_place(text, items)
    thing = Thing(body)
    if not thing.plausible or thing.definite:
        return None
    matched = find(items, thing.name)
    if len(matched) == 1 and _same_rating(thing.text, matched[0]) is not False:
        old = matched[0]
        elsewhere = where and old["location"] and _words(where) != _words(old["location"])
        if thing.more or not thing.counted or elsewhere:
            return None
        have = _amount(old["qty"])
        return _change(old, qty=f"{thing.count} {thing.unit or (have[1] if have else '')}".strip())
    if matched and not explicit and not specs(thing.name):
        return None
    rated = bool(specs(thing.name)) and thing.tangible
    stocked = (thing.counted or thing.more) and bool(where) and thing.tangible
    return _add_thing(thing, where, items) if explicit or rated or stocked else None


def _move(s: str, items: list[Fact], explicit: bool, today: date) -> Fact | None:
    m = re.match(
        _WHO + rf"(?:moved|put|stored|relocated|stashed|parked|left|took|keep|store)\s+(?P<t>.+?)\s+(?:back\s+)?"
        rf"{_PLACE_WORD}\s+(?P<w>.+)$",
        s,
        re.IGNORECASE,
    )
    m = m or re.match(
        rf"(?P<t>(?:(?:all|both)\s+(?:of\s+)?)?{_THE}\s+.+?)\s+(?:is|are|lives?|stays?|sits?|has been moved|"
        rf"was moved|were moved)\s+"
        rf"(?:(?:now|currently|stored|kept|located|parked|moved|sitting)\s+)*{_PLACE_WORD}\s+(?P<w>.+)$",
        s,
        re.IGNORECASE,
    )
    if not m:
        return None
    # "put the generator in the shed by the house": try the longest place first
    where, thing = _place(m["w"], items), Thing(m["t"])
    if not where or not thing.core:
        return None
    matched = find(items, thing.name)
    if not matched and thing.counted and thing.plausible and (explicit or thing.tangible):
        return _add_thing(thing, where, items)
    if len(matched) != 1 or _same_rating(thing.text, matched[0]) is False:
        return None
    old = matched[0]
    have = _amount(old["qty"])
    if thing.counted and not thing.everything and have and thing.count != have[0]:
        return None  # only some of them moved
    return _change(old, location=where)


def _lose(s: str, items: list[Fact], explicit: bool, today: date) -> Fact | None:
    m = re.match(
        _WHO + r"(?P<verb>used(?:\s+up)?|sold|gave away|threw (?:out|away)|got rid of|donated|scrapped|tossed|junked|"
        r"lost)\s+(?P<t>.+)$",
        s,
        re.IGNORECASE,
    )
    if not m:
        return None
    body = re.split(r"\s+(?:to|on|at|for|in|because|and|yesterday|today)\s+", _WHEN.sub("", m["t"].strip(" .!")))[0]
    thing = Thing(body)
    matched = find(items, thing.name)
    if len(matched) != 1 or _same_rating(thing.text, matched[0]) is False:
        return None
    old, used = matched[0], m["verb"].lower().startswith("used")
    have = _amount(old["qty"])
    whole = thing.everything or (thing.definite and not thing.counted)
    if used and not (thing.counted and old["kind"] == "item") and not (whole and "up" in m["verb"].lower()):
        return None  # "I used the generator today"
    if used and whole:
        return _change(old, qty=f"0 {have[1]}".strip() if have else "0")
    if whole or (have and have[0] <= thing.count and not used) or (not have and not used):
        return {
            "action": "delete",
            "record_id": old["id"],
            "links": None,
            "hint": "",
            "record": {"kind": old["kind"], "shared": bool(old["shared"]), **{f: old[f] for f in FIELDS}},
        }
    if not have or have[0] < thing.count:
        return None
    return _change(old, qty=f"{have[0] - thing.count} {have[1]}".strip())


_SERVICE_VERBS = (
    r"changed|replaced|serviced|cleaned|rebuilt|repaired|fixed|tuned up|tested|inspected|flushed|greased|"
    r"topped (?:up|off)|"
    r"refilled|filled(?: up)?(?!\s+out)|winterized|drained|oiled|sharpened|lubed|swapped(?: out)?|checked|adjusted"
)


def _service(s: str, items: list[Fact], explicit: bool, today: date) -> Fact | None:
    m = re.match(_WHO + rf"(?P<verb>{_SERVICE_VERBS})\s+(?P<t>.+)$", s, re.IGNORECASE)
    if not m:
        return None
    body = _WHEN.sub("", m["t"].strip(" .!"))
    trailing = re.match(rf"(?P<part>.+?)\s+(?:in|on|for|of|from)\s+(?P<t>{_THE}\s+.+)$", body, re.IGNORECASE)
    target = trailing["t"] if trailing else body
    target = re.split(r"['’]s\s+|\s+(?:with|at|and|because|using|but)\s+|[,;]", target)[0]
    matched = find(items, target, ("equipment",))
    if not matched and not trailing:  # "the generator oil"
        core = _core(target)
        matched = next(
            (f for i in range(len(core) - 1, 0, -1) if (f := find(items, " ".join(core[:i]), ("equipment",)))), []
        )
    if len(matched) != 1:
        return None
    old = matched[0]
    if m["verb"].lower() == "checked" and not explicit and not trailing:
        return None
    did = _cap(f"{m['verb']} {_cut(trailing['part'] if trailing else body)[0]}")
    told = _cap(re.sub(r"^" + _WHO, "", s, flags=re.IGNORECASE).strip(" ."))
    stamp = "" if _dated(s) else _when(s, today).isoformat()
    name = f"{old['name']}: {did[0].lower()}{did[1:]}"[: FIELDS["name"] - 12]
    return _new(
        "service",
        f"{name}, {stamp}" if stamp else name,
        links=[old["name"]],
        details=f"{told}." + (f" Date: {stamp}." if stamp else ""),
        hint="" if stamp else "No exact date was given. Press Change to add one.",
    )


def _correct(s: str, items: list[Fact], explicit: bool, today: date) -> Fact | None:
    m = re.match(
        rf"(?:actually[,\s]+|correction[:,\s]+|no[,\s]+)?(?P<t>{_THE}\s+.+?)\s+(?:is|are)\s+(?P<v>.+)$",
        s,
        re.IGNORECASE,
    )
    if not m:
        return None
    matched = find(items, m["t"])
    if len(matched) != 1:
        return None
    old = matched[0]
    cue = explicit or re.search(r"\b(?:actually|really|correction|rated|wrong|not \d)", s, re.IGNORECASE)
    fresh = re.split(r",?\s*\bnot\b", m["v"], flags=re.IGNORECASE)[0]
    told = specs(fresh)
    if (
        told
        and cue
        and not re.search(r"\b(?:at|reading|showing|putting|producing|running|down|low)\b", fresh, re.IGNORECASE)
    ):
        name, details = _swap(old["name"], told, fresh), _swap(old["details"], told, fresh)
        known = specs(f"{old['name']} {old['details']}")
        extra = ", ".join(
            _spec_text(x.group(0)) for x in _SPEC.finditer(fresh) if not set(specs(x.group(0))) & set(known)
        )
        if extra:
            details = f"{details.rstrip('. ')}, {extra}" if details else extra
        return _change(old, name=name, details=details)
    model = re.match(
        r"(?:actually\s+|really\s+)?an?\s+(?P<m>(?=.*(?:[A-Z][a-z]|[A-Z]{2}|\d)).{3,80})$", fresh.strip(" .")
    )
    return _append(old, m["t"].split(None, 1)[1] + " is a " + model["m"]) if model else None


def _swap(text: str, told: dict[str, str], fresh: str) -> str:
    """Put each new figure where the old one in the same unit stood."""
    shown = {next(iter(specs(x.group(0)))): _spec_text(x.group(0)) for x in _SPEC.finditer(fresh)}

    def put(found: re.Match[str]) -> str:
        unit, value = next(iter(specs(found.group(0)).items()))
        return shown[unit] if unit in told and told[unit] != value else found.group(0)

    return _SPEC.sub(put, text)


_READERS: tuple[Callable[[str, list[Fact], bool, date], Fact | None], ...] = (
    _service,
    _move,
    _lose,
    _gain,
    _have,
    _correct,
)


_DID = (
    r"(?:added|bought|purchased|installed|moved|put|stored|sold|got rid of|gave away|donated|used|"
    + _SERVICE_VERBS
    + ")"
)


def _sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+(?=\S)|\n+|;\s+", text.strip())
    out: list[str] = []
    for part in parts:
        out.extend(
            re.split(
                r",?\s+(?:and|then|and then|but)\s+"
                rf"(?=(?:(?:i|we|the|my|our)|{_DID})\b(?!\s+(?:other|it|them|that)\b))",
                part,
                flags=re.IGNORECASE,
            )
            if not part.rstrip().endswith("?")
            else [part]
        )
    return [p.strip(" ,") for p in out if p.strip(" .,!")]


def _read(sentence: str, items: list[Fact], explicit: bool, today: date) -> Fact | None:
    if not explicit and (_NOT_FACT.search(sentence) or _DIGITAL.search(sentence)):
        return None
    began = re.match(
        r"(?:(?:so|well|also|and|ok|okay)[,\s]+)?((?:on\s+|last\s+)?(?:mon|tues|wednes|thurs|fri|satur|sun)day|"
        r"yesterday|"
        r"today|this morning|last (?:night|week|weekend|month))[,\s]+(?=(?:i|we)\b)",
        sentence,
        re.IGNORECASE,
    )
    if began:  # "Yesterday I changed ..." reads the same as "I changed ... yesterday"
        sentence = f"{sentence[began.end() :].rstrip(' .!')} {began.group(1).lower()}"
    text = re.sub(
        r"^(?:(?:hey|hi|ok|okay|so|well|also|and|oh|fyi|btw|by the way|ember|actually)[,:\s]+)+",
        lambda found: "actually " if "actually" in found.group(0).lower() else "",
        sentence,
        flags=re.IGNORECASE,
    )
    return next((fact for reader in _READERS if (fact := reader(text, items, explicit, today))), None)


def _plain_note(rest: str, items: list[Fact]) -> Fact | None:
    """Asked to remember something no pattern covers: keep the user's own words."""
    rest = _cap(re.sub(r"^to\s+", "", " ".join(rest.split()).strip(" .")))
    about = re.match(
        rf"{_THE}\s+(.+?)(?:['’]s\s|\s+(?:is|are|has|have|needs?|takes?|uses?|runs?|came|was|were)\b)",
        rest,
        re.IGNORECASE,
    )
    matched = find(items, about.group(1)) if about else []
    if len(matched) == 1 and (fact := _append(matched[0], rest)):
        return fact
    words = rest.split()
    if len(words) < 2:
        return None
    return _new("note", " ".join(words[:8]) + ("…" if len(words) > 8 else ""), details=rest)


def read(text: str, items: list[Fact], previous: str = "", today: date | None = None, auto: bool = True) -> list[Fact]:
    """Record changes this message suggests, at most MAX_FACTS. auto=False: only when asked to remember."""
    if len(text) > MAX_EXPLICIT_CHARS:
        return []
    text = re.sub(r"[^\S\n]+", " ", text).strip()  # runs of spaces make the patterns below slow
    today = today or date.today()
    asked = _ADD_TO.match(text) or _EXPLICIT.match(text)
    if asked:
        rest = asked["rest"].strip(" .!?")
        if rest.lower() in ("", "it", "that", "this", "please"):
            rest = previous if len(previous) <= MAX_AUTO_CHARS and not previous.rstrip().endswith("?") else ""
        if not rest:
            return []
        if _SECRET.search(rest):
            raise SecretError
        adding = _ADD_TO.match(text) is not None and rest != previous
        found = [
            f
            for s in _sentences(rest)
            if (f := _read(f"added {s}" if adding and not re.match(_WHO + r"\w+ed\b", s) else s, items, True, today))
        ]
        if found:
            return found[:MAX_FACTS]
        note = _plain_note(rest, items)
        return [note] if note else []
    if not auto or len(text) > MAX_AUTO_CHARS or "```" in text or _SECRET.search(text):
        return []
    found, touched, subject = [], set(), ""
    for sentence in _sentences(text):
        if subject:  # "I moved the generator to the shed and changed its oil"
            sentence = re.sub(r"\bits\b", f"the {subject}'s", sentence, flags=re.IGNORECASE)
        fact = _read(sentence, items, False, today)
        if fact and fact["record_id"]:
            subject = next(r["name"] for r in items if r["id"] == fact["record_id"]).lower()
        if fact and (not fact["record_id"] or fact["record_id"] not in touched):  # two edits of one record would clash
            touched.add(fact["record_id"])
            found.append(fact)
    return found[:MAX_FACTS]
