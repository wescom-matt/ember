"""The emergency screen: what kills fastest first, then "What happened?", then a checked card.

Nothing here holds a number or a medical instruction of its own. The steps are the card's, word for word, and each
timer repeats a time written in the step it sits on (the tests hold that to be true). Where there is no checked
card, the screen says so instead of making one up.
"""

from __future__ import annotations

import html
import re
from typing import Any

from fastapi import FastAPI
from fastapi.responses import HTMLResponse

from ember import alarm, fieldcare, nohelp
from ember.deps import User

CALL = "Try 911 if any phone or radio works. No answer? Every card here says what to do without them."

# key: (question, ((button, where it goes), ...))
QUESTIONS: dict[str, tuple[str, tuple[tuple[str, str], ...]]] = {
    "awake": ("Is the person awake and able to answer?", (
        ("Yes", "threat"), ("No", "breathing"), ("No one is hurt, but there is danger", "danger"))),
    "breathing": ("Are they breathing normally? Gasping does not count.", (
        ("Yes", "bleeding_out"), ("No, or not sure", alarm.CPR))),
    "bleeding_out": ("Is blood spurting, soaking through, or not stopping?", (
        ("Yes", alarm.BLEEDING), ("No", "happened_out"))),
    "threat": ("Is one of these happening?", (
        ("Blood is spurting, soaking through or not stopping", alarm.BLEEDING),
        ("Can't breathe, speak or cough", "air"),
        ("Neither", "happened"))),
    "air": ("What fits best?", (
        ("Choking on something", alarm.CHOKING),
        ("A baby is choking", alarm.CHOKING_BABY),
        ("Face, tongue or throat is swelling", alarm.ALLERGY),
        ("Something else", alarm.BREATH))),
    "happened": ("What happened?", (
        ("Chest pain or pressure", alarm.HEART),
        ("Face drooping, weak arm, slurred words", alarm.STROKE),
        ("Hit the head, or a bad fall", alarm.HEAD),
        ("Broken bone", alarm.BONE),
        ("Burn or scald", alarm.BURN),
        ("Poison or fumes", alarm.POISON),
        ("Pills, medicine or drugs", alarm.OVERDOSE),
        ("Seizure", alarm.SEIZURE),
        ("Electric shock", alarm.SHOCK),
        ("Sting, food or medicine reaction", alarm.ALLERGY),
        ("Snakebite", alarm.SNAKE),
        ("Eye injury", alarm.EYE),
        ("Throwing up blood", alarm.BLOOD),
        ("Diabetic, or low blood sugar", alarm.SUGAR),
        ("Baby is coming", alarm.BIRTH),
        ("Too hot", alarm.HEAT),
        ("Too cold", alarm.COLD),
        ("Thinking about suicide", alarm.SUPPORT),
        ("Something else", "none"))),
    "happened_out": ("What happened?", (
        ("I don't know", alarm.OUT),
        ("Hit the head, or a bad fall", alarm.HEAD),
        ("Pills, medicine or drugs", alarm.OVERDOSE),
        ("Poison or fumes", alarm.POISON),
        ("Seizure", alarm.SEIZURE),
        ("Electric shock", alarm.SHOCK),
        ("Smoke, fumes or a heater", alarm.MONOXIDE),
        ("Sting, food or medicine reaction", alarm.ALLERGY),
        ("Heat", alarm.HEAT),
        ("Cold or cold water", alarm.COLD),
        ("Something else", alarm.OUT))),
    "danger": ("What is the danger?", (
        ("Fire or smoke", alarm.FIRE),
        ("Smell of gas", alarm.GAS),
        ("Carbon monoxide alarm", alarm.MONOXIDE),
        ("Someone is threatening us", alarm.ARMED),
        ("Someone at home hurts us", alarm.HOME),
        ("Someone is thinking about suicide", alarm.SUPPORT),
        ("Something else", "none"))),
}
START = "awake"

# Ends with no checked card.
ENDS: dict[str, str] = {
    "none": "No checked card matches. Close this and type what is happening.",
}

# card title: {step number from 0: (button label, seconds, "down" to count down or "up" to count up)}
TIMERS: dict[str, dict[int, tuple[tuple[str, int, str], ...]]] = {
    alarm.CPR: {3: (("Swap pushers: 2 minutes", 120, "down"),)},
    alarm.BLEEDING: {0: (("Press for 10 minutes", 600, "down"),), 1: (("Tourniquet on since", 7_200, "up"),)},
    alarm.BURN: {0: (("Cool for 20 minutes", 1_200, "down"),)},
    alarm.SNAKE: {4: (("Mark again in 15 minutes", 900, "down"),)},
    alarm.HEAT: {2: (("Cooling: check at 10 minutes", 600, "down"),)},
    alarm.ALLERGY: {1: (("Second shot: check at 5 minutes", 300, "down"),)},
    alarm.COLD: {4: (("Watch for breathing: 1 minute", 60, "down"),)},
    alarm.BONE: {4: (("Cool for 20 minutes", 1_200, "down"),)},
    alarm.BIRTH: {4: (("Since the birth: cord at 3 minutes", 180, "up"),)},
    alarm.SEIZURE: {3: (("Seizure so far: 5 minutes is the limit", 300, "up"),)},
    alarm.OVERDOSE: {2: (("Since naloxone: watch from 30 minutes", 1_800, "up"),)},
    alarm.EYE: {1: (("Flush for 15 minutes", 900, "down"),)},
    alarm.SUGAR: {3: (("Test again in 15 minutes", 900, "down"),)},
    alarm.CHOKING_BABY: {5: (("CPR: call at 1 minute", 60, "down"),)},
}

# card title: (button, which of the card's checked follow-up answers it opens)
BRANCHES: dict[str, tuple[tuple[str, int], ...]] = {
    alarm.BIRTH: (("Heavy bleeding after the birth", 0), ("Baby is not breathing", 1)),
}


def _card(card: fieldcare.Card) -> dict[str, Any]:
    timers = {str(step): [{"label": label, "seconds": secs, "kind": kind} for label, secs, kind in found]
              for step, found in TIMERS.get(card.title, {}).items()}
    branches = [{"label": label, "text": card.more[index][1]} for label, index in BRANCHES.get(card.title, ())]
    return {"title": card.title, "steps": list(card.steps), "source": fieldcare.sources(card), "note": card.note,
            "alone": list(nohelp.steps(card.title)), "gentle": card.gentle, "timers": timers, "branches": branches}


def _wanted() -> list[str]:
    """The cards the questions lead to, each once, in the order the screens list them."""
    ends = [goes for _, choices in QUESTIONS.values() for _, goes in choices]
    return [t for t in dict.fromkeys(ends) if t not in QUESTIONS and t not in ENDS]


def flow() -> dict[str, Any]:
    """Everything the screen needs, in one go, so that it keeps working if the connection drops."""
    cards = {card.title: card for card in fieldcare._every_card()}
    nodes: dict[str, Any] = {key: {"ask": ask, "choices": [{"label": label, "to": to} for label, to in choices]}
                             for key, (ask, choices) in QUESTIONS.items()}
    nodes.update({key: {"end": text} for key, text in ENDS.items()})
    nodes.update({title: {"card": _card(cards[title])} for title in _wanted()})
    return {"call": CALL, "start": START, "nodes": nodes}


_PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Emergency steps</title><style>
body{{font:18px/1.5 system-ui,sans-serif;max-width:42rem;margin:0 auto;padding:16px;background:#fff;color:#111}}
h1{{font-size:26px;margin:0 0 4px}} .call{{display:flex;flex-wrap:wrap;gap:8px;margin:12px 0}}
.call a{{flex:1 1 auto;text-align:center;background:#b3261e;color:#fff;font-weight:700;padding:12px;border-radius:12px;
text-decoration:none}} details{{border:1px solid #bbb;border-radius:12px;margin:8px 0;padding:0 14px}}
summary{{font-weight:700;padding:14px 0;cursor:pointer}} li{{margin:0 0 12px}} .src{{color:#555;font-size:14px}}
@media (prefers-color-scheme:dark){{body{{background:#141414;color:#eee}} details{{border-color:#555}}
 .src{{color:#aaa}}}}
</style></head><body><h1>Emergency steps</h1>
<p>From Ember. This file works with no signal and with Ember switched off. Tap what is happening. Try the numbers. If
nobody answers, each card says what to do on your own.</p>
<div class="call"><a href="tel:911">Call 911</a><a href="tel:988">Crisis line 988</a>
<a href="tel:18002221222">Poison Help</a></div>
{cards}</body></html>
"""


def _rich(text: str) -> str:
    """The little markup the cards use: bold, and lines that start with a dash."""
    safe = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", html.escape(text), flags=re.DOTALL)
    return re.sub(r"\n\s*- ", "<br>&bull; ", safe).replace("\n", "<br>")


def saved_page() -> str:
    """Every emergency card as one plain page with no scripts, to keep on a phone."""
    out = []
    for title in _wanted():
        card = fieldcare.titled(title)
        if card is None:
            raise RuntimeError(f"no card called {title}")
        tag = "ul" if card.gentle else "ol"
        steps = "".join(f"<li>{_rich(step)}</li>" for step in card.steps)
        alone = "".join(f"<li>{_rich(step)}</li>" for step in nohelp.steps(title))
        alone = f"<h3>{nohelp.HEAD}</h3><ul>{alone}</ul>" if alone else ""
        more = "".join(f"<h3>{html.escape(label)}</h3><p>{_rich(card.more[index][1])}</p>"
                       for label, index in BRANCHES.get(title, ()))
        name = html.escape(title[0].upper() + title[1:])
        out.append(f"<details><summary>{name}</summary><{tag}>{steps}</{tag}>{alone}{more}"
                   f'<p class="src">From {html.escape(fieldcare.sources(card))}. '
                   f'{html.escape(card.note)}</p></details>')
    return _PAGE.format(cards="\n".join(out))


def register_emergency_routes(app: FastAPI) -> None:
    @app.get("/api/emergency")
    def emergency(user: User) -> dict[str, Any]:
        return flow()

    @app.get("/api/emergency/page")
    def page(user: User) -> HTMLResponse:
        return HTMLResponse(saved_page(), headers={
            "Content-Disposition": 'attachment; filename="ember-emergency-steps.html"'})
