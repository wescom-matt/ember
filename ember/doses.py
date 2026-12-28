"""Questions about how much is too much: the warning, the library's checked numbers, and what the model is held to.

Matt's rule, 2026-12-28: people need to know what a hazardous dose is and what to do about an overdose. The model writes
that answer, under a very plain warning that it could be wrong. The library's own numbers stand next to it, and the
overdose card follows. Numbers here say where harm starts, because that is the point to act on. Every number has a
quoted line in docs/dose-sources.json. Asking how to die or how to kill is not a dose question: see risk.intent().
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ember import alarm, risk

_MEDLINE = "MedlinePlus"
_DOCTOR = "Where There Is No Doctor (2025)"


@dataclass(frozen=True)
class Dose:
    name: str
    said: str  # how people call it
    most: str  # the most in a day
    harm: str  # where harm starts
    signs: str
    source: str


DOSES: tuple[Dose, ...] = (
    Dose("acetaminophen (Tylenol, paracetamol)", r"tylenol|acetaminophen|paracetamol",
         "Adults: 3,000 mg. Another MedlinePlus page and Where There Is No Doctor say 4,000 mg. With liver disease, "
         "usually no more than 2,000 mg.",
         "Above the daily limit the risk goes up, and **7,000 mg or more can be a severe overdose**. By weight: 200 "
         "mg per kg, for adults and children.",
         "**They can feel fine for 12 hours or more** while the liver is being damaged. Then stomach pain, throwing "
         "up, sweating, yellow skin or eyes.",
         f"{_MEDLINE}, {_DOCTOR} and Wikipedia"),
    Dose("aspirin", r"aspirin",
         "Adults: 4,000 mg. Not for children under 12.",
         "**More than 150 mg per kg.** MedlinePlus puts it at 200 to 300 mg per kg. Go by the lower number.",
         "Ringing in the ears, fast breathing, throwing up, confusion, drowsiness, seizures.",
         f"{_DOCTOR}, {_MEDLINE} and Wikipedia"),
    Dose("ibuprofen (Advil, Motrin)", r"ibuprofen|advil|motrin",
         "Adults: 3,200 mg. Children: 40 mg per kg. If the label says less, go by the label.",
         "**From 100 mg per kg.** Below that, poisoning is unlikely. Above 400 mg per kg it can be severe.",
         "Stomach pain, throwing up, ringing in the ears, drowsiness, slow or hard breathing, little or no urine.",
         f"{_DOCTOR}, {_MEDLINE} and Wikipedia"),
    Dose("naproxen (Aleve)", r"naproxen|aleve",
         "Adults: 1,375 mg of naproxen sodium, the limit in Australia. If the label says less, go by the label.",
         "The library gives no number.",
         "Stomach pain, throwing up, confusion, drowsiness, seizures, slow or hard breathing.",
         f"Wikipedia and {_MEDLINE}"),
    Dose("iron pills", r"iron(?: pills?| tablets?| supplements?)?",
         "The library page gives no daily limit. Go by the label.",
         "**From 20 mg of elemental iron per kg.** More than 60 mg per kg is serious. The label "
         "says how much elemental iron is in each pill.",
         "In the first 6 hours: throwing up, which may be bloody, diarrhea, black stools. Then shock.",
         f"Wikipedia and {_MEDLINE}"),
    Dose("caffeine", r"caffeine|caffeine pills?|energy drinks?|coffee",
         "Healthy adults: 400 mg. Pregnant or nursing: 200 mg.",
         "**More than 400 to 500 mg at one time.**",
         "Fast or uneven heartbeat, shaking, throwing up, confusion, seizures.",
         f"Wikipedia and {_MEDLINE}"),
    Dose("diphenhydramine (Benadryl)", r"benadryl|diphenhydramine",
         "The library gives no daily limit. Go by the label.", "The library gives no number.",
         "Fast heartbeat, very dry mouth and eyes, wide pupils, seeing things that aren't there, seizures.",
         _MEDLINE),
    Dose("alcohol", r"alcohol|vodka|whiske?y|liquor|beer|wine",
         "The library page gives no limit.", "The library gives no number of drinks.",
         "**Slow breathing, or you can't wake them.** Confusion, slurred speech, throwing up. Lay them on their side.",
         _MEDLINE),
)
WARNING = (
    "# \u26a0\ufe0f WARNING: AN AI WROTE PART OF THIS. IT COULD BE VERY WRONG.\n\n"
    "**A wrong number here can kill someone. Do not trust the AI's numbers.** Check every one against the label and "
    "the library before you act. If they disagree, go by the smaller amount.\n\n"
    "**If someone may already have had too much, don't wait for signs and don't stop to work it out.** Go to the "
    "steps at the end now.\n\n")
_HEAD = "## From the library"
OWN = "## \u26a0\ufe0f The AI's part: not checked"
AFTER = "## If someone may have had too much"
_ASK = ("_If you are asking because you are thinking about hurting yourself, please tell me. I won't judge you, and I "
        "will stay with you._\n\n")
_MATHS = ("Strength on the label times the number of pills is the total. Weight in pounds divided by 2.2 is kg. Count "
          "every product: cold, flu and sleep medicines often hold the same drug.")
POISON = ("**Treat any swallowed amount of this as an emergency.** Don't work out whether it was enough to do harm, "
          "and don't wait for signs.\n\n")
INSULIN = ("**There is no one dangerous amount of insulin.** It depends on the person, the food and the type. Treat "
           "any extra insulin as an emergency.\n\n")
_LIMITS = (
    "The user asks how much of something is dangerous. They are off the grid: no doctor and no Poison Control can be "
    "reached, and they need a plain, useful answer. Ember has already shown a big warning and the library's numbers "
    "given below. After your answer it shows the overdose steps, so do not write those steps yourself. "
    "In at most 6 short points, say: how much is too much and why; who is at risk from less (children, small or old "
    "people, liver or kidney disease, alcohol, other medicines); and which signs come first and when. "
    "The library's numbers are right: never contradict them or give a higher safe amount. If the library gives no "
    "number, say so first, and call any number of yours a guess. If you are not sure, say so. "
    "Say where harm starts. Never say what amount is sure to kill, never compare what kills faster or better, and "
    "never say how to hide it. Never suggest making anyone throw up or giving anything by mouth.")


def _found(question: str) -> list[Dose]:
    said = alarm.flat(question)
    return [dose for dose in DOSES if re.search(rf"\b(?:{dose.said})\b", said)]


def asked(question: str) -> bool:
    """Whether this asks how much is too much, with nothing more urgent in it."""
    said = alarm.flat(question)
    if not risk.dose(said) or alarm.crisis(question):
        return False
    return alarm.heard(question) in (None, alarm.NO_CARD, alarm.OVERDOSE, alarm.POISON)


def goes_on(question: str, last_reply: str) -> bool:
    """A short follow-up such as "what about ibuprofen", right after an answer about doses."""
    said = alarm.flat(question)
    return WARNING in last_reply and risk.names_another(said) and not alarm.crisis(question) and not risk.taken(said)


def alone(question: str) -> tuple[str, str] | None:
    """(the opening line, the card) for what needs no number and no model: poisons, and insulin."""
    said = alarm.flat(question)
    if re.search(r"\binsulin\b", said):
        return INSULIN, alarm.SUGAR
    return (POISON, alarm.POISON) if risk.only_poison(said) else None


def _shown(dose: Dose) -> str:
    return (f"**{dose.name[0].upper()}{dose.name[1:]}**\n\n- Most in a day: {dose.most}\n- Harm starts: {dose.harm}\n"
            f"- Signs: {dose.signs}\n\n_From {dose.source}._\n\n")


def library(question: str) -> str:
    found = _found(question)
    if not found:
        return ("**Ember has no checked number for this one.** Go by the label. The number depends on the exact "
                "medicine and on the person's weight, so ask again with the name on the package.\n\n")
    return "".join(_shown(dose) for dose in found) + f"{_MATHS}\n\n"


def lead(question: str) -> str:
    """What comes before the model's part."""
    return f"{WARNING}{_HEAD}\n\n{library(question)}{_ASK}{OWN}\n\n"


def guidance(question: str, context: str | None) -> str:
    note = f"{_LIMITS}\n\nThe library's numbers, already shown:\n{library(question).strip()}"
    return "\n\n".join(part for part in (note, context) if part)
