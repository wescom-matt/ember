"""The emergency screen: yes or no questions that lead to a checked card.

Nothing here holds a number or a medical instruction of its own. The steps are the card's, word for word, and each
timer repeats a time written in the step it sits on (the tests hold that to be true). Where there is no checked
card, the screen says so instead of making one up.
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI

from ember import fieldcare
from ember.deps import User

CALL = "Call 911 now if any phone or radio can reach help."

_BLEED = "severe bleeding"
_CPR = "not breathing or no pulse"
_ARMED = "armed or threatening people at your place"
_BIRTH = "delivering a baby"

# key: (question, where yes goes, where no goes)
QUESTIONS: dict[str, tuple[str, str, str]] = {
    "hurt": ("Is someone hurt, ill, or about to give birth?", "awake", "people"),
    "people": ("Is someone threatening you, or coming at your place?", _ARMED, "none"),
    "awake": ("Are they awake and able to answer you?", "bleeding", "breathing"),
    "breathing": ("Are they breathing normally? Gasping does not count.", "bleeding_out", _CPR),
    "bleeding_out": ("Is blood spurting, soaking through, or not stopping?", _BLEED, "allergy_out"),
    "allergy_out": ("Did this start after a sting, food or medicine, with a swollen face or noisy breathing?",
                    "severe allergic reaction", "heat_out"),
    "heat_out": ("Did they collapse in the heat?", "heat stroke", "cold_out"),
    "cold_out": ("Are they badly chilled, or were they out in cold or water?", "hypothermia", "no_card_out"),
    "bleeding": ("Is blood spurting, soaking through, or not stopping?", _BLEED, "choking"),
    "choking": ("Are they choking: cannot speak, cough or get air in?", "no_card_choking", "allergy"),
    "allergy": ("After a sting, food or medicine: is the throat or face swelling, or is it hard to breathe?",
                "severe allergic reaction", "birth"),
    "birth": ("Is someone having a baby?", _BIRTH, "snake"),
    "snake": ("Were they bitten by a snake?", "snakebite", "burn"),
    "burn": ("Are they burned or scalded?", "burns", "heat"),
    "heat": ("Are they very hot, or confused after being in the heat?", "heat stroke", "cold"),
    "cold": ("Are they very cold: shivering hard, stumbling or slurring?", "hypothermia", "bone"),
    "bone": ("Does a bone look or feel broken?", "broken bone", "none"),
}
START = "hurt"

# Ends with no checked card.
ENDS: dict[str, str] = {
    "no_card_choking": "Ember has no checked card for choking yet.",
    "no_card_out": "Ember has no checked card for someone who is breathing but will not wake. Stay with them and keep "
                   "checking their breathing. If it stops, go back and answer No.",
    "none": "No checked card matches. Close this and type what is happening.",
}

# card title: {step number from 0: (button label, seconds, "down" to count down or "up" to count up)}
TIMERS: dict[str, dict[int, tuple[tuple[str, int, str], ...]]] = {
    _CPR: {3: (("Swap pushers: 2 minutes", 120, "down"),)},
    _BLEED: {0: (("Press for 10 minutes", 600, "down"),), 1: (("Tourniquet on since", 7_200, "up"),)},
    "burns": {0: (("Cool for 20 minutes", 1_200, "down"),)},
    "snakebite": {2: (("Mark again in 15 minutes", 900, "down"),)},
    "heat stroke": {2: (("Cooling: check at 10 minutes", 600, "down"),)},
    "severe allergic reaction": {1: (("Second shot: check at 5 minutes", 300, "down"),)},
    "hypothermia": {4: (("Watch for breathing: 1 minute", 60, "down"),)},
    "broken bone": {4: (("Cool for 20 minutes", 1_200, "down"),)},
    _BIRTH: {4: (("Since the birth: cord at 3 minutes", 180, "up"),)},
}

# card title: (button, which of the card's checked follow-up answers it opens)
BRANCHES: dict[str, tuple[tuple[str, int], ...]] = {
    _BIRTH: (("Heavy bleeding after the birth", 0), ("Baby is not breathing", 1)),
}


def _card(card: fieldcare.Card) -> dict[str, Any]:
    timers = {str(step): [{"label": label, "seconds": secs, "kind": kind} for label, secs, kind in found]
              for step, found in TIMERS.get(card.title, {}).items()}
    branches = [{"label": label, "text": card.more[index][1]} for label, index in BRANCHES.get(card.title, ())]
    return {"title": card.title, "steps": list(card.steps), "source": card.source, "note": card.note,
            "timers": timers, "branches": branches}


def flow() -> dict[str, Any]:
    """Everything the screen needs, in one go, so that it keeps working if the connection drops."""
    cards = {card.title: card for card in fieldcare._every_card()}
    nodes: dict[str, Any] = {key: {"ask": ask, "yes": yes, "no": no} for key, (ask, yes, no) in QUESTIONS.items()}
    nodes.update({key: {"end": text} for key, text in ENDS.items()})
    wanted = {target for _, yes, no in QUESTIONS.values() for target in (yes, no) if target not in nodes}
    nodes.update({title: {"card": _card(cards[title])} for title in sorted(wanted)})
    return {"call": CALL, "start": START, "nodes": nodes}


def register_emergency_routes(app: FastAPI) -> None:
    @app.get("/api/emergency")
    def emergency(user: User) -> dict[str, Any]:
        return flow()
