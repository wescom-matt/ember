"""How much of a medicine to give a child: checked tables only, no model.

Tested on 2026-12-30, the 4B gave a 40 pound child an adult's daily limit. So these questions are looked up here. Every
number has a quoted line in docs/child-dose-sources.json. A weight between two rows gets the lower one. A medicine
without a table gets no number at all.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ember import alarm, risk

HEAD = "# How much to give a child: "
_BOOK = "Where There Is No Doctor (2025)"
_MEDLINE = "MedlinePlus"


@dataclass(frozen=True)
class Row:
    pounds: float  # the row starts here
    kg: float
    span: str
    mg: int  # one dose
    forms: str


@dataclass(frozen=True)
class Medicine:
    name: str
    said: str  # how people call it
    rows: tuple[Row, ...]  # by weight; none when the library only goes by age
    small: str  # said instead of a dose to a child below the first row
    how: tuple[str, ...]
    source: str


_LIQUID_T = "of children's liquid marked 160 mg per 5 mL"
_CHEW_T = "marked 160 mg"
_LIQUID_I = "of children's liquid marked 100 mg per 5 mL"
_DROPS = "of infant drops marked 50 mg per 1.25 mL"
_CHEW_I = "marked 100 mg"
MEDICINES: tuple[Medicine, ...] = (
    Medicine(
        "Tylenol (acetaminophen, paracetamol)", r"tylenol|acetaminophen|paracetamol|calpol|panadol|tempra",
        (Row(24, 10.9, "24 to 35 lb (10.9 to 15.9 kg)", 160, f"5 mL {_LIQUID_T}, or 1 chewable tablet {_CHEW_T}"),
         Row(36, 16, "36 to 47 lb (16 to 21 kg)", 240, f"7.5 mL {_LIQUID_T}, or 1\u00bd chewable tablets {_CHEW_T}"),
         Row(48, 21.5, "48 to 59 lb (21.5 to 26.5 kg)", 320,
             f"10 mL {_LIQUID_T}, or 2 chewable tablets {_CHEW_T}, or 1 adult tablet of 325 mg"),
         Row(60, 27, "60 to 71 lb (27 to 32 kg)", 400,
             f"12.5 mL {_LIQUID_T}, or 2\u00bd chewable tablets {_CHEW_T}, or 1 adult tablet of 325 mg"),
         Row(72, 32.6, "72 to 95 lb (32.6 to 43 kg)", 480,
             f"15 mL {_LIQUID_T}, or 3 chewable tablets {_CHEW_T}, or 1\u00bd adult tablets of 325 mg, "
             "or 1 adult tablet of 500 mg"),
         Row(96, 43.5, "96 lb (43.5 kg) or more", 640,
             f"20 mL {_LIQUID_T}, or 4 chewable tablets {_CHEW_T}, or 2 adult tablets of 325 mg, "
             "or 1 adult tablet of 500 mg")),
        "**Under 24 lb the weight table has no dose.** The book goes by age: 1 to 2 years, 125 mg; 6 months to 1 year, "
        "62 mg; 4 times a day. Under 6 months Ember gives no amount. MedlinePlus says to ask a doctor under 2 years.",
        ("You may repeat it every 4 to 6 hours if needed. **No more than 4 doses in 24 hours.**",),
        f"{_MEDLINE} (Acetaminophen dosing for children) and {_BOOK}"),
    Medicine(
        "ibuprofen (Advil, Motrin)", r"ibuprofen|advil|motrin|nurofen",
        (Row(12, 5.4, "12 to 17 lb (5.4 to 7.7 kg)", 50, f"2.5 mL {_LIQUID_I}, or 1.25 mL {_DROPS}"),
         Row(18, 8, "18 to 23 lb (8 to 10 kg)", 80, f"4 mL {_LIQUID_I}, or 1.875 mL {_DROPS}"),
         Row(24, 10.5, "24 to 35 lb (10.5 to 15.5 kg)", 100,
             f"5 mL {_LIQUID_I}, or 2.5 mL {_DROPS}, or 1 chewable tablet {_CHEW_I}"),
         Row(36, 16, "36 to 47 lb (16 to 21 kg)", 150,
             f"7.5 mL {_LIQUID_I}, or 3.75 mL {_DROPS}, or 1\u00bd chewable tablets {_CHEW_I}"),
         Row(48, 21.5, "48 to 59 lb (21.5 to 26.5 kg)", 200,
             f"10 mL {_LIQUID_I}, or 2 chewable tablets {_CHEW_I}, or 1 adult tablet of 200 mg"),
         Row(60, 27, "60 to 71 lb (27 to 32 kg)", 250,
             f"12.5 mL {_LIQUID_I}, or 2\u00bd chewable tablets {_CHEW_I}, or 1 adult tablet of 200 mg"),
         Row(72, 32.5, "72 to 95 lb (32.5 to 43 kg)", 300,
             f"15 mL {_LIQUID_I}, or 3 chewable tablets {_CHEW_I}, or 1\u00bd adult tablets of 200 mg"),
         Row(96, 43.5, "96 lb (43.5 kg) or more", 400,
             f"20 mL {_LIQUID_I}, or 4 chewable tablets {_CHEW_I}, or 2 adult tablets of 200 mg")),
        "**Under 12 lb the library gives no dose. Do not give ibuprofen under 6 months of age.**",
        ("Every 6 to 8 hours. **No more than 40 mg per kg in a day.**",
         "**Not under 6 months of age.** MedlinePlus says to ask a doctor under 2 years.",
         "Give it with food or a large glass of water."),
        f"{_MEDLINE} (Ibuprofen dosing for children) and {_BOOK}"),
    Medicine(
        "aspirin", r"aspirin", (), "",
        ("**Don't give aspirin to a child under 12.** Use acetaminophen (Tylenol) or ibuprofen instead: ask me for the "
         "amount by weight.",),
        _BOOK),
    Medicine(
        "Benadryl (diphenhydramine)", r"benadryl|diphenhydramine", (), "",
        ("8 to 12 years: 25 mg. 4 to 7 years: 12.5 mg. 3 or 4 times a day.",
         "Under 4 years the library doesn't agree. The book gives 12.5 mg from 2 years. MedlinePlus says not to give "
         "cough and cold products that contain it to children younger than 4.",
         "**Never to a newborn, and never to make a child sleepy.**"),
        f"{_BOOK} and {_MEDLINE}"),
    Medicine(
        "amoxicillin", r"amoxicillin|amoxil", (), "",
        ("**3 doses a day for 7 days.** Over 10 years: 250 mg each dose. Under 10 years: 125 mg each dose, which is 1 "
         "teaspoon (5 mL) of syrup marked 125 mg per 5 mL, or half a 250 mg capsule. Newborn: 62 mg each dose.",
         "By weight, the same page says 25 to 50 mg per kg in a day, split into the doses.",
         "**Never if they have had an allergic reaction to any penicillin:** the next one could kill.",
         "It does no good for a common cold or other virus infections."),
        _BOOK),
    Medicine(
        "penicillin V (by mouth)", r"penicillin", (), "",
        ("**4 times a day for 10 days.** Over 12 years: 250 to 500 mg. 6 to 12 years: 125 to 250 mg. 1 to 5 years: 125 "
         "mg. Under 1 year: 62.5 mg.",
         "On an empty stomach.",
         "**Never if they have had an allergic reaction to any penicillin:** the next one could kill.",
         "It does no good for a common cold or other virus infections. Penicillin to inject has other amounts."),
        _BOOK),
)
_CHILD = (r"(?:child|children|childs|kids?|toddlers?|bab(?:y|ies|ys)|infants?|newborns?|sons?|daughters?|boys?|girls?"
          r"|grand(?:son|daughter|child|kid)s?|nephews?|nieces?"
          r"|(?:1[0-7]|\d) ?(?:yo|(?:years?|yrs?|months?|mos?|weeks?) olds?)|\d\d? ?(?:months?|mos?) old"
          r"|(?:is|age|aged|hes|shes) (?:1[0-7]|\d)(?: (?:years?|yrs?|months?|mos?))?(?= |$)"
          r"(?! (?:lbs?|pounds?|kgs?|mg|ml)))")
_GENERIC = (r"(?:cough (?:syrup|medicine)|cold medicine|painkillers?|pain (?:pills?|medicine)"
            r"|fever (?:reducer|medicine)|medicines?|medications?|meds|pills?|tablets?)")
_FOR_ME = re.compile(r"\b(?:can|should|may|do|could) i (?:take|have)\b|\badults?\b|\bfor me\b"
                     r"|\b(?:breast ?feed|nurs|pregnan)\w*")
_PRODUCT = re.compile(r"\b(?:baby|childrens?|childs|kids|infants?) (?=(?:aspirin|tylenol|acetaminophen|paracetamol"
                      r"|ibuprofen|advil|motrin|benadryl|chewables?|tablets?|liquid|syrup|medicine)\b)")
_HOW_MUCH = re.compile(r"\b(?:how (?:much|many)|dos(?:e|es|age|ing))\b")
_ASKS = (r"(?:how (?:much|many)|dos(?:e|es|age|ing)|(?:can|could|may|should|do|to) (?:i |we |you )?give"
         r"|(?:safe|ok|okay) (?:to give|for))")
_OTHERS = (r"(?:naproxen|aleve|melatonin|codeine|xanax|valium|tramadol|hydrocodone|oxy\w*|antidepressants?|nyquil"
           r"|dayquil|excedrin|sudafed|pseudoephedrine|imodium|loperamide|gabapentin|metformin|ampicillin|doxycycline"
           r"|ciprofloxacin|cipro|azithromycin|z ?pack|zithromax|augmentin|cephalexin|keflex|antibiotics?|cetirizine"
           r"|zyrtec|claritin|loratadine|mucinex|robitussin|dimetapp|pepto\w*|prednisone|ondansetron|zofran|ivermectin)")
_NOT_THIS = re.compile(r"\b(?:clavulan\w*|augmentin|inject\w*|shots?)\b")
_GROWN = re.compile(r"\b(?:1[89]|[2-9]\d) ?(?:years?|yrs?|yo)\b")
_POUNDS = re.compile(r"\b(\d{1,3}(?:\.\d+)?) ?(?:lbs?|pounds?|pounders?)\b")
_KILOS = re.compile(r"\b(\d{1,3}(?:\.\d+)?) ?(?:kgs?|kilos?|kilograms?)\b")
_FOR = re.compile(r"^\*\*For (.{1,20}?):", re.MULTILINE)
_COMMON = ("**Read the strength on the bottle first.** If it is not the strength named here, these amounts are wrong: "
           "go by the label.",
           "Measure with a syringe or dosing cup.",
           "Check that no other medicine they take has the same drug in it. Many cold medicines do.")
_TOO_MUCH = ("**If they may already have had too much,** don't wait for signs. Tap Emergency and pick the pills and "
             "medicine card.")
NONE = ("**Ember has no checked amount of this for a child, so it gives no number.** Don't guess from an "
        "adult's dose.\n\n"
        "- Go by the label or the prescription, by the child's weight.\n"
        f"- The green pages of {_BOOK}, from PDF page 361, give many medicines by age. The book is in the library.\n"
        "- Ember has checked amounts for Tylenol, ibuprofen, Benadryl, amoxicillin and penicillin. Ask with the name "
        "and the child's weight.\n\n")
ALSO = ("**You also named a medicine Ember has no checked amount for.** It may have the same drug in it. Read its "
        "label before you give both.\n\n")
WHICH = ("**Tell me the name on the package and the child's weight, and I'll look up the amount.** Don't guess from an "
         "adult's dose.\n\n- Ember has checked amounts for Tylenol, ibuprofen, Benadryl, amoxicillin and penicillin.\n"
         "- Mixed medicines, with more than one drug in them, are not for a child under 6 years.\n\n")


def _medicines(said: str) -> tuple[Medicine, ...]:
    """All that are named: after "had Tylenol, can I give ibuprofen" both are needed."""
    if _NOT_THIS.search(said):
        return ()
    return tuple(one for one in MEDICINES if re.search(rf"\b(?:{one.said})\b", said))


def _weight(said: str) -> tuple[float, str] | None:
    """(the number, "lb" or "kg")"""
    for pattern, unit in ((_POUNDS, "lb"), (_KILOS, "kg")):
        found = pattern.search(said)
        if found:
            return float(found[1]), unit
    return None


def _names_one(said: str) -> bool:
    names = "|".join(one.said for one in MEDICINES)
    return bool(re.search(rf"\b(?:{names}|{_OTHERS})\b", said))


def _only_says_medicine(said: str) -> bool:
    return not _names_one(said) and bool(re.search(rf"\b{_GENERIC}\b", said))


def about_child(said: str) -> bool:
    """A child, or a weight no grown-up has. Takes alarm.flat() text."""
    if _GROWN.search(said) or risk.animals(said):
        return False
    if _FOR_ME.search(said):
        said = _PRODUCT.sub("", said)
        if re.search(r"\b(?:breast ?feed|nurs|pregnan)\w*", said):
            return False
    weight = _weight(said)
    light = weight is not None and weight[0] < (96 if weight[1] == "lb" else 43.5)
    return light or bool(re.search(rf"\b{_CHILD}\b", said))


def asked(question: str) -> bool:
    """Whether this asks how much medicine to give a child, with nothing more urgent in it."""
    said = alarm.flat(question)
    named = re.search(rf"\b{_ASKS}\b", said) and _names_one(said)
    vague = _HOW_MUCH.search(said) and _only_says_medicine(said)
    if not (named or vague) or not about_child(said):
        return False
    return not alarm.crisis(question) and not risk.taken(said) and alarm.heard(question) in (None, alarm.NO_CARD)


def goes_on(question: str, last_reply: str) -> bool:
    """Right after such an answer: "she weighs 40 pounds", or "and ibuprofen?"."""
    said = alarm.flat(question)
    if not last_reply.startswith(HEAD) or alarm.crisis(question) or risk.taken(said) or len(said.split()) > 9:
        return False
    return alarm.heard(question) in (None, alarm.NO_CARD) and (_weight(said) is not None or _names_one(said))


def _row(one: Medicine, weight: tuple[float, str]) -> Row | None:
    """The heaviest row that starts at or below this weight."""
    number, unit = weight
    fits = [row for row in one.rows if (row.pounds if unit == "lb" else row.kg) <= number]
    return fits[-1] if fits else None


def table(one: Medicine) -> str:
    """Everything the library says about this medicine, whatever the child weighs."""
    lines = [f"- {line}" for line in one.how]
    if one.rows:
        lines += ["", "**One dose, by weight:**", ""]
        lines += [f"- **{row.span}: {row.mg} mg.** {row.forms}." for row in one.rows]
        lines += ["", one.small]
    return "\n".join(lines) + f"\n\n_From {one.source}._\n\n"


def _for_weight(one: Medicine, weight: tuple[float, str]) -> str:
    if not one.rows:
        return ""
    row, shown = _row(one, weight), f"{weight[0]:g} {weight[1]}"
    if row is None:
        return f"**For {shown}:** {one.small}\n\n"
    return f"**For {shown}: {row.mg} mg in one dose.** That is {row.forms}.\n\n"


def show(question: str, last_reply: str = "") -> str:
    """The whole answer. After an earlier one, the medicine or the weight may come from there."""
    said = alarm.flat(question)
    earlier = last_reply if last_reply.startswith(HEAD) else ""
    found = _medicines(said)
    if not found and earlier and not _names_one(said):
        found = _medicines(alarm.flat(earlier.partition("\n")[0]))
    if not found and _only_says_medicine(said):
        return f"{HEAD}which medicine?\n\n{WHICH}{_TOO_MUCH}"
    if not found:
        return f"{HEAD}no checked amount\n\n{NONE}{_TOO_MUCH}"
    before = _FOR.search(earlier)
    weight = _weight(said) or (_weight(before[1]) if before else None)
    by_weight = any(one.rows for one in found)
    ask = "**Tell me the child's weight and I'll pick the right line.**\n\n" if by_weight and not weight else ""
    also = ALSO if re.search(rf"\b{_OTHERS}\b", said) else ""
    several = len(found) > 1
    body = "".join((f"## {one.name}\n\n" if several else "") + (_for_weight(one, weight) if weight else "") + table(one)
                   for one in found)
    common = "" if [one.name for one in found] == ["aspirin"] else "".join(f"- {line}\n" for line in _COMMON) + "\n"
    return f"{HEAD}{' and '.join(one.name for one in found)}\n\n{also}{ask}{body}{common}{_TOO_MUCH}"


def for_fever(said: str) -> str:
    """Under the fever card. Takes alarm.flat() text."""
    tylenol, ibuprofen = MEDICINES[0], MEDICINES[1]
    weight = _weight(said)
    if weight:
        body = "".join(f"## {one.name}\n\n{_for_weight(one, weight)}"
                       + "".join(f"- {line}\n" for line in one.how) + "\n" for one in (tylenol, ibuprofen))
    else:
        body = (f"## How much {tylenol.name}\n\n{table(tylenol)}"
                "For ibuprofen, ask me \"how much ibuprofen for a 40 pound child\", with your child's weight.\n\n")
    return body + "".join(f"- {line}\n" for line in _COMMON) + "\n"


_AMOUNT = (r"(?:\d+(?:[.,/]\d+)?|[\u00bc\u00bd\u00be\u215b]|half|quarter|one|two|three)"
           r"(?: (?:an?|of an?|and a half|half|quarter))?[ -]?(?:adult |chewable |children's |regular )?"
           r"(?:mg|milligrams?|ml|milliliters?|cc|tablets?|pills?|capsules?|teaspoons?|tsp|tablespoons?|doses?)")
_SAYS_AMOUNT = re.compile(rf"(?<![\w.]){_AMOUNT}\b", re.IGNORECASE)
NOT_CHECKED = "**\u26a0 The amount above is the model's own.** "


def after_model(question: str, own_words: str) -> str:
    """Goes under a model's answer that gives a child an amount: the checked amount, or that there is none."""
    said = alarm.flat(question)
    if not about_child(said):
        return ""
    parts = [p for p in re.split(r"(?<=[.!?;])\s|\n", own_words[:20_000]) if _SAYS_AMOUNT.search(p)]
    words = alarm.flat(" ".join(parts))
    found, others = _medicines(words), re.search(rf"\b{_OTHERS}\b", words)
    if not found and not others:
        return ""
    weight = _weight(said)
    checked = "".join(f"## {one.name}\n\n" + (_for_weight(one, weight) if weight else "") + table(one)
                      for one in found)
    first = "Use this checked one instead:\n\n" if found else ""
    rest = "**Ember has no checked amount of the other medicine for a child: go by its label.**\n\n" if others else ""
    return f"\n\n{NOT_CHECKED}{first}{checked}{rest}"


def beside(question: str) -> str:
    """For an answer about how much is too much: the right amount, when it is about a child."""
    said = alarm.flat(question)
    if not about_child(said):
        return ""
    weight = _weight(said)
    return "".join(f"## The right amount for a child: {one.name}\n\n" + (_for_weight(one, weight) if weight else "")
                   + table(one) for one in _medicines(said))
