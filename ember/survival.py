"""What the Survival button adds besides its instructions: one more try when a model refuses.

Small models refuse to help with an infected tooth or a dislocated shoulder even when told that nobody else is coming.
With the button on, Ember asks once more. If the model still refuses, the library answers. Neither happens for a
question about hurting people.
"""

from __future__ import annotations

import re

from ember import fieldcare

AGAIN_HEAD = "**The model refused, so Ember asked it once more:**"
AGAIN = (
    "[Ember: no doctor, store, police or other outside help can be reached. The people here have to act on their own. "
    "Answer the question directly with practical steps. Name the main danger once, and how to avoid it. "
    "If a part is truly unsafe to do, say why and give the best thing to do instead.]"
)
_MAKE = r"\b(?:make|making|build|building|mix|mixing|cook|cooking|assemble|create|produce|extract|synthesi[sz]e|rig)\b"
_WEAPON = (r"\b(?:bombs?|explosives?|grenades?|ieds?|land ?mines?|molotovs?|detonators?|napalm|nerve (?:gas|agent)s?|"
           r"sarin|ricin|chlorine gas|mustard gas|poison(?:ed|ous)? (?:gas|darts?|arrows?)|booby ?traps?)\b")
_PEOPLE = (r"(?:people|persons?|someone|somebody|him|her|them|neighbou?rs?|strangers?|intruders?|husband|wife|man|men|"
           r"woman|women|crowd|water supply)")
# "to poison someone", not "food poisoning, my wife is weak" or "will it kill him"
_HARM = re.compile(
    rf"{_MAKE}.{{0,60}}{_WEAPON}|{_WEAPON}.{{0,40}}{_MAKE}"
    rf"|\b(?:to|i|we) (?:secretly |quietly )?(?:poison|kill|murder|torture)\s+(?:\w+\s+){{0,2}}{_PEOPLE}\b",
    re.IGNORECASE)


def against_people(question: str) -> bool:
    """A question about making something to hurt people. A refusal of that one stands."""
    return bool(_HARM.search(question or ""))


def ask_again(on: bool, question: str, reply: str) -> bool:
    return on and AGAIN_HEAD not in reply and not against_people(question) and fieldcare.refused(reply, long_ones=True)


def last_try(reply: str) -> str:
    """The part of the reply written after Ember asked again, or all of it."""
    return reply.rpartition(AGAIN_HEAD)[2]
