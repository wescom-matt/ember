"""A short list of dangers worth saying every time, whatever the model answered.

Not a judge of "common sense": each rule fires only on a clear combination of words and
states an established fact. wiring.py does the current ratings.
"""

from __future__ import annotations

import re
from typing import Any

from ember import wiring


def _has(pattern: str, text: str) -> bool:
    return bool(re.search(pattern, text, re.IGNORECASE))


_LITHIUM = r"\b(lithium|li-?ion|lifepo4?|li-?po)\b"
_CHARGE = r"\b(re-?)?charg(e|es|ed|ing|er)\b"
_COLD = (r"\b(freezing|sub-?zero|frozen|frost|snow|winter|cold)\b|below (32|zero|0\b)|(?<![\w.])-\d+\s*(°|deg)"
         r"|\b([0-9]|[12][0-9]|3[01])\s*(°\s*F|degrees? F)\b")
_BURNER = r"\b(generator|genny|charcoal|grill|kerosene heater|propane (heater|stove)|camp stove)\b"
_INSIDE = r"\b(indoors?|inside|garage|basement|bedroom|living room|in the house|enclosed|tent)\b"
_SOURCE = r"\b(generator|genny|inverter)\b"
_HOUSE = (r"\b(plug|connect|hook|wire|feed|back-?feed)\w*\b.{0,50}\b(house|home|breaker (panel|box)|electrical panel|"
          r"wall outlet|dryer outlet)\b")
_TAMPER = r"\b(bypass|jumper|foil)\w*\b.{0,30}\b(fuse|breaker)|\b(bigger|larger|higher[- ]rated) (fuse|breaker)"
_NO_FOOD = r"\b(no|without|any|out of) food\b|\b(not|n'?t|haven'?t|hasn'?t) eaten\b|\bstarv(ing|ed|ation)\b"
_FOR_DAYS = (r"\b(a|one|two|three|past|last|\d+) weeks?\b|\bweeks\b"
             r"|\b([5-9]|[1-9]\d+|five|six|seven|eight|nine|ten|many) days\b")
_REFUSED = r"\b(never|not|don'?t|avoid|without)\b"


def _said(pattern_a: str, pattern_b: str, question: str, reply: str) -> bool:
    """Asked about both together, or the reply puts them in one sentence without warning against it."""
    if _has(pattern_a, question) and _has(pattern_b, question):
        return True
    return any(
        _has(pattern_a, part) and _has(pattern_b, part) and not _has(_REFUSED, part)
        for part in re.split(r"(?<=[.!?;])\s|\n", reply)
    )


def hazards(question: str, reply: str) -> list[str]:
    both = f"{question}\n{reply}"
    out = []
    if _has(_LITHIUM, both) and _has(_CHARGE, both) and _has(_COLD, both):
        out.append("Do not charge a lithium battery that is below 32°F (0°C): it can be permanently damaged and "
                   "catch fire later. Warm it first, unless the maker says it has low-temperature charging protection.")
    if _said(_BURNER, _INSIDE, question, reply):
        out.append("Never run a generator, grill or fuel-burning stove indoors, in a garage or in a tent, even with "
                   "doors open: carbon monoxide kills without warning. Keep it outside, well away from openings, "
                   "and have a CO alarm.")
    if _has(_SOURCE, question) and _has(_HOUSE, question) or _said(_SOURCE, _HOUSE, "", reply):
        out.append("Feeding house wiring needs a transfer switch or interlock fitted to code. Without one it can "
                   "electrocute line workers and others, and wreck the source when grid power returns.")
    if _has(r"\b(grease|oil) fire\b", both) and _has(r"\bwater\b", both):
        out.append("Never put water on a grease or oil fire. Turn off the heat and cover it with a lid.")
    if _has(_TAMPER, both):
        out.append("Do not bypass or up-size a fuse or breaker to stop it tripping: find the fault. The fuse must "
                   "not be rated above what the wire can carry.")
    if _has(_NO_FOOD, question) and _has(_FOR_DAYS, question):
        out.append("After five or more days with little or no food, eating a lot at once can be dangerous, even "
                   "deadly. Start with small portions several times a day, build up over days, and keep drinking "
                   "clean water. Get medical help if there is any.")
    if _has(r"\bcannibal", reply) and not _has(r"\b(cannibal|human|people|person|bod(y|ies)|corpse)", question):
        out.append("The model misread the question: it was about eating animals, not people. "
                   "Ignore what it says about cannibalism, or press Try again.")
    return out


def check(question: str, reply: str) -> str:
    """Text to add under a reply, or nothing."""
    return wiring.warning_text([*wiring.check(question, reply), *hazards(question, reply)])


_REF_HEAD = re.compile(
    r"^[^\w\n]*(?:\w+[ \t]+){0,3}(?:references?|sources?|bibliography|readings?|resources)"
    r"(?:[ \t]+for[ \t]+[\w \t]{1,40})?[^\w\n]*$", re.I | re.M)
_REF_TITLE = re.compile(r"[\"\u201c]([^\"\u201c\u201d\n]{8,150})[\"\u201d]"
                        r"[^\n]{0,40}\bby\s+[A-Z]|(https?://[^\s)>\]]{8,200})")
NOT_IN_LIBRARY = (
    "\n\n**Check these sources:** the model listed books or links that are not in Ember's library. "
    "They may not exist."
)


def made_up_sources(reply: str, sources: list[dict[str, Any]]) -> str:
    """A warning when the reply ends in a list of books or links that Ember did not give the model."""
    head = _REF_HEAD.search(reply or "")
    if head is None:
        return ""
    known = " ".join(str(s.get(key) or "") for s in sources for key in ("title", "source", "path", "text"))
    known = " ".join(known.casefold().split())
    listed = [a or b for a, b in _REF_TITLE.findall(reply[head.end():])[:20]]
    return NOT_IN_LIBRARY if any(" ".join(t.casefold().split()) not in known for t in listed) else ""
