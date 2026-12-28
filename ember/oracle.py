"""Oracle mode: getting a hard question ready for the biggest model, which takes many minutes and gets one try.

The small model asks what is missing, picks what to look up, and says what a good answer needs. The person's own words
always go in as they wrote them. oracle_run.py does the waiting.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from ember import alarm, budget, config, doses, fieldcare, followup, lanes, meaning, ollama
from ember.chat import _retrieve
from ember.context import add_reference
from ember.kb import KnowledgeBase, format_context
from ember.prompts import system_prompt
from ember.textcheck import gist

LOG = logging.getLogger("ember.oracle")
MAX_QUESTION = 4_000
MAX_ANSWER = 1_000
MAX_PROMPT = 12_000
MAX_ASKED = 3
MAX_SEARCHES = 3
MAX_NEEDS = 5
MAX_OWN_NEEDS = 20
MAX_HITS = 8
MAX_LINE = 200
MAX_LINES = 200
MAX_PASSAGE = 2_500
HELPER_TOKENS = 400
HELPER_SILENT_SEC = 90  # then the fixed questions do; nobody should wait long for a helper
WINDOW = 16_384
THINK_TOKENS = 6_000
ANSWER_TOKENS = 2_500
SPARE_TOKENS = 300
LOAD_SEC = 60
READ_RATE, WRITE_RATE = 40.0, 3.0  # tokens a second on the P1, until a real run has been measured
WRITES = {False: (600, 1_400), True: (1_800, 4_500)}  # tokens in a usual answer, with thinking or without
CRISIS, DOSE, URGENT = "crisis", "dose", "urgent"

QUESTION_HEAD = "MY QUESTION:"
KNOWN_HEAD = "WHAT I KNOW:"
NEEDS_HEAD = "WHAT A GOOD ANSWER NEEDS:"
FIXED_QUESTIONS = (
    "What do you have on hand that could help?",
    "What have you tried so far, and what happened?",
    "Who and where is this for, and how long does it have to last?",
)
FIXED_NEEDS = (
    "The short answer first, then the steps in the order to do them.",
    "What to use when something is missing.",
    "What can go wrong, and how to notice it early.",
)
_ASKING = (
    "You prepare a hard question for a bigger, slower model that gets only one try. The user is on their own: no "
    "outside help can be reached. Ask up to 3 short questions whose answers would change the advice the most: what "
    "exactly is going on, what they have on hand, what they already tried, for whom and where. Never ask what the user "
    "has already said. Do not answer the question yourself."
)
_PLANNING = (
    "You prepare a hard question for a bigger, slower model that gets only one try. Do not answer it. Give two lists.\n"
    "searches: up to 3 short phrases to look up in an offline library of medical, farming, repair and survival books.\n"
    "needs: up to 5 short orders to the bigger model, saying what its answer must cover to be useful to this user. Use "
    "only what the user said. No amounts, doses or other numbers of your own."
)
ORACLE_NOTE = (
    "Oracle mode: the user chose to wait many minutes for this one answer and cannot be asked anything first. Be "
    "thorough, not long-winded. Start with the short answer. Then the steps in order, with what is at hand. Then what "
    "can go wrong and how to notice it. Where you had to guess at their situation, say what you assumed and what "
    "changes if it is different. Say plainly which parts you are unsure of. Assume nobody can come to help. Give exact "
    "amounts only when the passages or the user give them."
)
_CARD_NOTE = ("The user has just been shown this checked card. It is right: build on it, "
              "and never change its amounts or steps.")


@dataclass(frozen=True)
class Plan:
    searches: list[str]
    needs: list[str]
    helped: bool  # False: the small model did not answer, so these are the fixed ones


def screen(ollama_url: str, text: str) -> str:
    """What must not wait for a slow model: CRISIS, DOSE or URGENT. "" for the rest."""
    said = gist(text)
    meaning.listen(ollama_url, said)
    parts = [said, *_lines(said)]
    if any(alarm.crisis(part) for part in parts):
        return CRISIS
    if any(doses.asked(part) for part in parts):
        return DOSE
    return URGENT if lanes.urgent(said) else ""


def _lines(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines()[:MAX_LINES] if line.strip()]


def _schema(**limits: int) -> dict[str, Any]:
    lists = {key: {"type": "array", "items": {"type": "string"}, "maxItems": most} for key, most in limits.items()}
    return {"type": "object", "properties": lists, "required": list(limits)}


def _help(url: str, model: str, system: str, text: str, **limits: int) -> dict[str, list[str]] | None:
    """The small model's lists, tidied, or None when it did not answer in time or not with lists."""
    messages = [{"role": "system", "content": system}, {"role": "user", "content": text}]
    try:
        found = json.loads(ollama.complete(url, model, messages, HELPER_TOKENS, _schema(**limits), HELPER_SILENT_SEC))
    except (RuntimeError, ValueError) as exc:
        LOG.warning("the helper model did not answer: %s", exc)
        return None
    if not isinstance(found, dict):
        return None
    return {key: _tidy(found.get(key), most) for key, most in limits.items()}


def _tidy(raw: object, most: int) -> list[str]:
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for item in raw[:20]:
        line = " ".join(item.split()).lstrip("-*• ") if isinstance(item, str) else ""
        if line and len(line) <= MAX_LINE and line.lower() not in {seen.lower() for seen in out}:
            out.append(line)
    return out[:most]


def questions(url: str, model: str, question: str) -> tuple[list[str], bool]:
    """(up to three things to ask, whether the small model wrote them)."""
    found = _help(url, model, _ASKING, question, questions=MAX_ASKED)
    asked = [line for line in (found or {}).get("questions", []) if line.endswith("?")]
    return (asked, True) if asked else (list(FIXED_QUESTIONS), False)


def plan(url: str, model: str, text: str) -> Plan:
    """What to look up, and what a good answer needs. text: everything the user has said."""
    found = _help(url, model, _PLANNING, text, searches=MAX_SEARCHES, needs=MAX_NEEDS)
    needs = [line for line in (found or {}).get("needs", []) if _fits(line, text)]
    return Plan((found or {}).get("searches", []), needs or list(FIXED_NEEDS), bool(needs))


def _fits(line: str, said: str) -> bool:
    """No number the user did not give, and nothing that would read as a call for help or a question about doses."""
    known = set(re.findall(r"\d+(?:[.,]\d+)?", said))
    made_up = [n for n in re.findall(r"\d+(?:[.,]\d+)?", line) if n not in known]
    return not made_up and not alarm.crisis(line) and not doses.asked(line)


def search(kb: KnowledgeBase | None, question: str, phrases: Iterable[str]) -> list[dict[str, Any]]:
    """The best passages for the question and for each phrase, taking turns, each passage once."""
    if kb is None:
        return []
    asked = [question[:config.MAX_MESSAGE_CHARS], *phrases][:1 + MAX_SEARCHES]
    found = [_retrieve(kb, phrase, "", lanes.guess(phrase))[0] for phrase in asked]
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for turn in range(MAX_HITS):
        for hits in found:
            if turn < len(hits) and len(out) < MAX_HITS and key(hits[turn]) not in seen:
                seen.add(key(hits[turn]))
                out.append({**hits[turn], "text": str(hits[turn]["text"])[:MAX_PASSAGE]})
    return [{**hit, "rank": n} for n, hit in enumerate(out, 1)]


def key(hit: dict[str, Any]) -> str:
    return f"{hit.get('path')}|{str(hit.get('text'))[:120]}"


def picked(hits: list[dict[str, Any]], ranks: Iterable[int]) -> list[dict[str, Any]]:
    """The passages left ticked, numbered again from 1 so that [2] means the second one shown."""
    wanted = set(ranks)
    return [{**hit, "rank": n} for n, hit in enumerate((h for h in hits if h["rank"] in wanted), 1)]


def build(question: str, answers: list[tuple[str, str]], needs: Iterable[str]) -> str:
    known = [f"- {asked} {answer}" for asked, answer in answers if answer]
    parts = [f"{QUESTION_HEAD}\n{question}"]
    if known:
        parts.append(f"{KNOWN_HEAD}\n" + "\n".join(known))
    return "\n\n".join([*parts, _needs(needs)])


def _needs(lines: Iterable[str]) -> str:
    return f"{NEEDS_HEAD}\n" + "\n".join(f"- {line}" for line in lines)


def own_words(prompt: str) -> str:
    """What the user said, without the part that tells the model what to write."""
    return prompt.partition(f"\n{NEEDS_HEAD}")[0].strip()


def rebuild(edited: str, built: str, needs: Iterable[str]) -> str:
    """Everything the user typed stays. Only the lines the small model wrote are replaced."""
    before = {line.lstrip("- ") for line in _lines(built.partition(f"\n{NEEDS_HEAD}")[2])}
    now = [line.lstrip("- ") for line in _lines(edited.partition(f"\n{NEEDS_HEAD}")[2])]
    kept = [line for line in now if line not in before][:MAX_OWN_NEEDS]
    return f"{own_words(edited)}\n\n{_needs([*kept, *(line for line in needs if line not in kept)])}"


def typed(prompt: str, built: str) -> str:
    """The lines that were changed or added by hand after the prompt was built."""
    known = set(_lines(built))
    return "\n".join(line for line in _lines(prompt) if line not in known)


def card(question: str) -> str:
    """The checked card for this, which comes before the model's answer just as in a normal chat."""
    found = fieldcare.find(question)
    if found is None or found.gentle:
        return ""
    return fieldcare.card_text(found.title, question)


def messages(prompt: str, hits: list[dict[str, Any]], lead: str) -> list[dict[str, Any]]:
    said = own_words(prompt)
    bench = followup.may_need_bench(said, True)
    context = format_context(hits) if hits else None
    if lead and fieldcare.poisoning(lead):
        context = fieldcare.guidance(said, lead, context)
    else:
        context = fieldcare.guidance(said, "", context)
        context = "\n\n".join(part for part in (context, f"{_CARD_NOTE}\n{lead.strip()}" if lead else "") if part)
    out = [{"role": "system", "content": f"{system_prompt(True, bench)}\n\n{ORACLE_NOTE}"},
           {"role": "user", "content": prompt}]
    if context:
        add_reference(out, [context])
    return out


def reply_tokens(think: bool) -> int:
    return THINK_TOKENS if think else ANSWER_TOKENS


def tokens(sent: list[dict[str, Any]]) -> int:
    return sum(budget.estimate(str(m["content"])) for m in sent)


def room(think: bool) -> int:
    """Tokens left for the instructions, the prompt and the passages."""
    return WINDOW - reply_tokens(think) - SPARE_TOKENS


def minutes(reading: int, think: bool, rates: tuple[float, float]) -> tuple[int, int]:
    """(at least, at most) in whole minutes: loading, reading, then writing."""
    first = LOAD_SEC + reading / rates[0]
    low, high = (max(1, round((first + words / rates[1]) / 60)) for words in WRITES[think])
    return low, max(high, low + 1)
