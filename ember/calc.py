"""Sums done by code, because small models get them wrong.

Recognises a few everyday questions (battery runtime, solar recharge, inverter current,
plain arithmetic), works them out from the message and the saved records, and states
every assumption so the figure can be checked.
"""

from __future__ import annotations

import ast
import math
import operator
import re
from typing import Any

INVERTER_EFFICIENCY = 0.85
USABLE_LEAD = 0.5  # gel, AGM and flooded lead: going lower shortens their life
USABLE_LITHIUM = 0.8
SUN_HOURS = 4.0
SOLAR_EFFICIENCY = 0.75
MAX_RESULTS = 4
MAX_QUESTION = 4_000  # characters read for a sum
MAX_DEPTH = 60  # nested brackets and signs

# Every repeat has a limit and a number is tried once, from its first digit: a message made of
# thousands of digits must not hold up the server.
_NUM = r"(?<!\d)(\d{1,12}(?:,\d{3}){0,6}(?:\.\d{1,9})?)"
_WATTS = re.compile(_NUM + r"[\s-]*(kw|kilowatts?|w|watts?)\b", re.IGNORECASE)
_GEAR = re.compile(_NUM + r"[\s-]*(?:kw|kilowatts?|w|watts?)[\s-]+(?:inverter|solar|panels?|generator|charger)\b",
                   re.IGNORECASE)  # a rating of the equipment, not the load on it
_AMP_HOURS = re.compile(_NUM + r"[\s-]*(?:ah|amp[\s-]*hours?)\b", re.IGNORECASE)
_VOLTS = re.compile(_NUM + r"[\s-]*(?:v|volts?|vdc)\b", re.IGNORECASE)
_COUNT = re.compile(r"\b(\d{1,3}|one|two|three|four|five|six|eight)\s+(?:x\s+)?(?=\d)", re.IGNORECASE)
_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "eight": 8}
_ASK = re.compile(r"^\s*(?:what(?:'s| is)|calculate|compute|how much is|solve)?\s*(.+?)\s*[?=.]*\s*$", re.IGNORECASE)
_PERCENT_OF = re.compile(r"^" + _NUM + r"\s*(?:%|percent)\s+of\s+" + _NUM + r"$", re.IGNORECASE)
_EXPR = re.compile(r"^[\d\s.,+\-*/()x×÷^]+$")
_OPS: dict[type, Any] = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
    ast.Pow: operator.pow, ast.USub: operator.neg, ast.UAdd: operator.pos,
}


def _number(text: str) -> float:
    return float(text.replace(",", ""))


def _show(value: float) -> str:
    if value == int(value) and abs(value) < 1e15:
        return f"{int(value):,}"
    return f"{value:,.0f}" if abs(value) >= 1000 else f"{value:.4g}"


def _walk(node: ast.AST, depth: int = 0) -> float:
    """Recursion is bounded: at most MAX_DEPTH levels, on an expression of at most 120 characters."""
    if depth > MAX_DEPTH:
        raise ValueError("too deeply nested")
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return float(node.value)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
        return float(_OPS[type(node.op)](_walk(node.operand, depth + 1)))
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        left, right = _walk(node.left, depth + 1), _walk(node.right, depth + 1)
        if isinstance(node.op, ast.Pow) and (abs(right) > 12 or abs(left) > 1e6):
            raise ValueError("too large")
        return float(_OPS[type(node.op)](left, right))
    raise ValueError("not arithmetic")


def arithmetic(question: str) -> str:
    """Only a message that is nothing but a sum: dates, part numbers and prose are left alone."""
    question = (question or "").strip()
    if len(question) > 200:  # the sum itself may be 120 at most
        return ""
    match = _ASK.match(question)
    if not match or len(match.group(1)) > 120:
        return ""
    body = match.group(1)
    percent = _PERCENT_OF.match(body)
    if percent:
        a, b = _number(percent.group(1)), _number(percent.group(2))
        return f"{_show(a)}% of {_show(b)} = {_show(a / 100 * b)}"
    asked = body != (question or "").strip().rstrip("?=. ")
    if not _EXPR.match(body) or not re.search(r"\d\s*[)\s]*[+\-*/x×÷^]\s*[(\s]*-?\d", body):
        return ""
    if not asked and not re.search(r"[+*x×÷^=]|\s[-/]\s", question):
        return ""  # "24/7" or "555-1234" on its own is not a sum
    expr = body.replace(",", "").replace("×", "*").replace("x", "*").replace("÷", "/").replace("^", "**")
    try:
        value = _walk(ast.parse(expr, mode="eval").body)
    except (SyntaxError, ValueError, ZeroDivisionError, OverflowError, TypeError, RecursionError):
        return ""
    return f"{body} = {_show(value)}" if math.isfinite(value) else ""


def _watts(text: str) -> list[float]:
    return [_number(n) * (1000 if unit.lower().startswith("k") else 1) for n, unit in _WATTS.findall(text or "")]


def _qty(record: dict[str, Any]) -> int:
    found = re.match(r"\s*(\d{1,4})", str(record.get("qty") or ""))
    return int(found.group(1)) if found else 1


def _about(records: list[dict[str, Any]], word: str) -> list[dict[str, Any]]:
    return [r for r in records if word in f"{r['name']} {r['aliases']}".lower()]


def _batteries(question: str, records: list[dict[str, Any]]) -> list[tuple[str, int, float, float, bool]]:
    """(label, how many, amp hours, volts, lithium), from the message first, else from the records."""
    ah, volts = _AMP_HOURS.search(question), _VOLTS.search(question)
    if ah:
        count = _COUNT.search(question)
        many = (_WORDS.get(count.group(1).lower()) or int(count.group(1))) if count else 1
        lithium = bool(re.search(r"lithium|lifepo", question, re.IGNORECASE))
        return [("the battery you described", many, _number(ah.group(1)), _number(volts.group(1)) if volts else 12.0,
                 lithium)]
    out = []
    for r in _about(records, "batter"):
        text = f"{r['name']} {r['aliases']} {r['details']}"
        ah, volts = _AMP_HOURS.search(text), _VOLTS.search(text)
        if ah and volts:
            out.append((r["name"], _qty(r), _number(ah.group(1)), _number(volts.group(1)),
                        bool(re.search(r"lithium|lifepo", text, re.IGNORECASE))))
    return out


def _runtime(question: str, previous: str, records: list[dict[str, Any]]) -> list[str]:
    topic = question
    loads = _watts(_GEAR.sub(" ", question))
    if re.search(r"charg", question, re.IGNORECASE):
        return []
    if loads and len(question.split()) <= 7:  # "what about 300 watts?"
        topic = f"{previous} {question}"
    about_batteries = re.search(r"batter|amp[\s-]*hour|\bah\b", topic, re.IGNORECASE)
    running = re.search(r"\b(run|runs|running|last|power)\b", topic, re.IGNORECASE)
    asks_how_long = re.search(r"how long", topic, re.IGNORECASE) and not re.search(r"generator|genny|gen set", topic,
                                                                                    re.IGNORECASE)
    if not loads or not running or not (about_batteries or asks_how_long):
        return []
    load = loads[0]
    if load <= 0:
        return []
    direct = bool(re.search(r"\bdc\b|without (?:the |an )?inverter|12\s*v(?:olt)? (?:load|light|fridge)", topic,
                            re.IGNORECASE))
    efficiency = 1.0 if direct else INVERTER_EFFICIENCY
    out = []
    for label, many, ah, volts, lithium in _batteries(topic, records)[:2]:
        stored = many * ah * volts
        usable = _usable(lithium)
        hours = stored * usable * efficiency / load
        losses = "" if direct else f", {1 - efficiency:.0%} lost in the inverter"
        state = "batteries in parallel or series, healthy and fully charged" if many > 1 else "healthy and full"
        out.append(
            f"{label}: {many} × {_show(ah)} Ah × {_show(volts)} V = {_show(stored)} Wh stored. "
            f"At a {_show(load)} W load it runs about {_show(round(hours, 1))} hours "
            f"(using {usable:.0%} of the charge{losses}; {state})."
        )
    banks = _batteries(topic, records)
    if len(banks) > 1:
        usable_wh = sum(many * ah * volts * _usable(lithium) for _, many, ah, volts, lithium in banks)
        hours = usable_wh * efficiency / load
        out.append(f"All {len(banks)} battery records together: about {_show(round(hours, 1))} hours. "
                   "Do not wire different sizes, ages or types into one bank; use them one after the other.")
    best = _biggest_inverter(records)
    if out and best and not direct and load > best[1]:
        out.append(f"WARNING: {_show(load)} W is more than the {_show(best[1])} W rating of {best[0]}.")
    return out


def _usable(lithium: bool) -> float:
    return USABLE_LITHIUM if lithium else USABLE_LEAD


def _biggest_inverter(records: list[dict[str, Any]]) -> tuple[str, float] | None:
    """(name, watts) of the saved inverter with the highest rating."""
    rated = [(r["name"], max(w)) for r in _about(records, "inverter") if (w := _watts(f"{r['name']} {r['details']}"))]
    return max(rated, key=lambda r: r[1]) if rated else None


def _inverter(question: str, records: list[dict[str, Any]]) -> list[str]:
    """Can the saved inverter carry this load?"""
    loads = _watts(_GEAR.sub(" ", question))
    if not loads or not re.search(r"\binverter\b", question, re.IGNORECASE):
        return []
    if not re.search(r"\b(run|power|handle|start|use|plug)\b", question, re.IGNORECASE):
        return []
    best = _biggest_inverter(records)
    if best is None:
        return []
    if loads[0] > best[1]:
        return [f"NO: {_show(loads[0])} W is more than the {_show(best[1])} W rating of {best[0]}."]
    return [f"{_show(loads[0])} W is within the {_show(best[1])} W rating of {best[0]}. Motors and "
            "compressors can need several times their running watts to start: check the surge rating."]


def _recharge(question: str, records: list[dict[str, Any]]) -> list[str]:
    if not re.search(r"re-?charg|charg\w* .*(batter|bank)|how long .*charg", question, re.IGNORECASE):
        return []
    if not re.search(r"solar|panel|sun", question, re.IGNORECASE):
        return []
    panels = [(r["name"], _qty(r), _watts(r["details"])[0]) for r in _about(records, "panel") if _watts(r["details"])]
    batteries = _batteries(question, records)
    if not panels or not batteries:
        return []
    watts = sum(many * each for _, many, each in panels)
    need = sum(many * ah * volts * _usable(lithium) for _, many, ah, volts, lithium in batteries)
    label = " + ".join(b[0] for b in batteries)
    daily = watts * SUN_HOURS * SOLAR_EFFICIENCY
    listed = " + ".join(f"{count} × {_show(each)} W" for _, count, each in panels)
    return [
        f"Solar recharge: panels {listed} = {_show(watts)} W, about {_show(daily)} Wh on a day with {_show(SUN_HOURS)} "
        f"full-sun hours ({SOLAR_EFFICIENCY:.0%} real-world yield). Refilling {_show(need)} Wh of {label} takes about "
        f"{_show(round(need / daily, 1))} such days, with all panels connected and a charger able to take them."
    ]


def _current(question: str) -> list[str]:
    if not re.search(r"\bamps?\b|\bcurrent\b|\bdraw", question, re.IGNORECASE) or _AMP_HOURS.search(question):
        return []
    loads, volts = _watts(question), _VOLTS.search(question)
    if not loads or not volts or _number(volts.group(1)) <= 0:
        return []
    load, v = loads[0], _number(volts.group(1))
    plain = f"{_show(load)} W at {_show(v)} V is {_show(round(load / v, 1))} A"
    if v <= 48:
        worst = load / v / INVERTER_EFFICIENCY
        plain += f"; through an inverter allow about {_show(round(worst, 1))} A from the battery"
    return [plain + "."]


def work(question: str, previous: str, records: list[dict[str, Any]]) -> list[str]:
    """Results for this message, or nothing when it asks for no sum Ember knows."""
    question, previous = question[:MAX_QUESTION], previous[:MAX_QUESTION]
    found = _recharge(question, records) or _runtime(question, previous, records)
    found = found or _inverter(question, records) or _current(question)
    if not found:
        simple = arithmetic(question)
        found = [simple] if simple else []
    return found[:MAX_RESULTS]


_HEAD = "Calculated by Ember in code."
_KEYS = (re.compile(r"\b(?:about|at least) (\d[\d.,/]*\d|\d)"), re.compile(r"= (\d[\d.,]*\d|\d)[^=]*$"))


def left_out(reply: str, messages: list[dict[str, Any]]) -> str:
    """Ember's own result, when the reply gives another figure or none."""
    given = next((str(m.get("content")) for m in reversed(messages) if _HEAD in str(m.get("content") or "")), "")
    if not reply.strip() or not given:
        return ""
    missing = []
    for line in given.partition(_HEAD)[2].split("\n")[1:]:
        if not line.startswith("- "):
            break
        found = next((m for m in (key.search(line) for key in _KEYS) if m), None)
        key = found.group(1) if found else ""
        if key and not re.search(rf"(?<![\d.,]){re.escape(key)}(?![\d]|[.,]\d)", reply):
            missing.append(line[2:])
    return f"\n\n**Ember worked this out itself, so go by this:** {' '.join(missing)}" if missing else ""


def block(results: list[str]) -> str:
    if not results:
        return ""
    return (f"{_HEAD} These figures are correct for the stated assumptions: quote them as they "
            "are and do not redo the sums.\n" + "\n".join(f"- {r}" for r in results))
